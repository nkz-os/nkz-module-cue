#!/usr/bin/env python3
# =============================================================================
# CUE API — Cuaderno de Campo (SIEX Spain) — NGSI-LD CRUD + PostGIS Spatial
# =============================================================================
# Phase 1 backend-only. Orion-LD source of truth, PostGIS spatial cache.
# Flask + psycopg2 + Orion-LD client wrappers.

import functools
import os
import base64
import logging
import hmac
import json
import subprocess
import tempfile
from datetime import date
import psycopg2
import psycopg2.extras
from flask import Flask, Blueprint, jsonify, request, g, Response
from flask_cors import CORS

from .auth_middleware import require_auth, get_current_tenant
from .common.db import get_postgres_url
from .orion_client import (
    _entity_uri, _property, _relationship, _geo_property,
    create_entity, get_entity, query_entities, update_entity, delete_entity,
    ACTIVE_Q, OrionReadError, SourceReadError, query_all,
)
from .orion_sync import process_notification
from . import catalogo, siex_records
from .serializers.siex_serializer import (
    serialize_explotacion_to_xml,
    validate_against_xsd,
    _get_ngsi_value,
)
from .integration.iuws_client import (
    resolve_iuws_url,
    extract_province_from_regepa,
    download_rea,
    submit_cue,
    check_submission_status,
    translate_siex_error,
    set_ephemeral_cert,
    purge_ephemeral_cert,
)
from .integration.state_machine import (
    create_submission,
    transition_state,
    set_ticket,
    get_submission,
    list_submissions,
    TRANSITIONS,
)
from .integration.iuws_poller import run_polling_cycle

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(name)s] %(levelname)s: %(message)s',
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# CORS origins (never wildcard '*' with supports_credentials=True)
# ---------------------------------------------------------------------------
def _parse_cors_origins(raw: str) -> list[str]:
    raw = (raw or '').strip()
    if not raw or raw == '*':
        return []
    if raw.startswith('['):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(o).strip() for o in parsed if str(o).strip() and str(o).strip() != '*']
        except ValueError:
            pass
    return [o.strip() for o in raw.split(',') if o.strip() and o.strip() != '*']


CORS_ORIGINS = _parse_cors_origins(os.getenv('CORS_ORIGINS', ''))

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
app = Flask(__name__)
CORS(app, origins=CORS_ORIGINS, supports_credentials=True)


# ===========================================================================
# ROOT ROUTES (before Blueprint, no prefix)
# ===========================================================================

@app.route('/health', methods=['GET'])
def health():
    """Health check for K8s probes."""
    return jsonify({'status': 'healthy', 'service': 'cue-api'})


def _notify_unauthorized() -> bool:
    """Flag-gated auth for the Orion notification receiver (two-phase rollout)."""
    require = os.getenv("NOTIFY_REQUIRE_INTERNAL_SECRET", "").lower() in (
        "1", "true", "yes", "on"
    )
    if not require:
        return False
    secret = os.getenv("INTERNAL_SERVICE_SECRET", "")
    provided = request.headers.get("X-Internal-Service-Secret", "")
    return not (secret and hmac.compare_digest(provided, secret))


@app.route('/notify', methods=['POST'])
def notify():
    """
    Process Orion-LD subscription notification.
    Receives {id, subscriptionId, data: [entities]}.
    """
    if _notify_unauthorized():
        return jsonify({'status': 'error', 'message': 'Unauthorized'}), 401

    body = request.get_json(silent=True)
    if not body or 'data' not in body:
        return jsonify({'status': 'error', 'message': 'Cuerpo de notificación inválido'}), 400

    entities = body.get('data', [])
    summary = process_notification(body)

    return jsonify({
        'status': 'ok',
        'processed': summary.get('processed', len(entities)),
        'synced': summary.get('synced', 0),
        'errors': summary.get('errors', 0),
    })


# ===========================================================================
# Blueprint: /api/modules/cue
# ===========================================================================

cue_bp = Blueprint('cue', __name__, url_prefix='/api/modules/cue')


# ---- Helpers ---------------------------------------------------------------

def _tenant_filter():
    """Build NGSI-LD query filter string for current tenant."""
    tenant = get_current_tenant()
    # Tenant isolation is the NGSILD-Tenant header; this filter is defence in depth
    # for CUE-written entities and must keep core entities, which carry no tenantId.
    return f'(tenantId=="{tenant}"|!tenantId)'


def get_pg_conn():
    """Get a psycopg2 connection with RealDictCursor."""
    conn = psycopg2.connect(get_postgres_url())
    conn.cursor_factory = psycopg2.extras.RealDictCursor
    return conn


def _normalize_entity_id(raw_id: str) -> str:
    """Accept either a short entity ID or a full NGSI-LD URN and return the short ID."""
    if not raw_id:
        return ''
    s = str(raw_id).strip()
    if s.startswith('urn:ngsi-ld:'):
        parts = s.split(':')
        if len(parts) >= 4:
            return parts[-1]
    return s


def _resolve_parcel_uri(tenant: str, raw_id: str) -> str:
    """Resolve a short parcel ID or full 4/5-part AgriParcel URN to a safe URN."""
    if not raw_id:
        return ''
    s = str(raw_id).strip()
    if s.startswith('urn:ngsi-ld:AgriParcel:'):
        # Validate trailing ID segment for NGSI-LD query safety
        _entity_uri('AgriParcel', tenant, s.split(':')[-1])
        return s
    return _entity_uri('AgriParcel', tenant, s)


def _validate_polygon(geom):
    """Validate a GeoJSON Polygon. Returns (bool, error_message)."""
    if not isinstance(geom, dict):
        return False, 'la geometría debe ser un objeto GeoJSON'

    if geom.get('type') != 'Polygon':
        return False, 'el tipo de geometría debe ser Polygon'

    coords = geom.get('coordinates')
    if not isinstance(coords, list) or not coords:
        return False, 'las coordenadas deben ser un array no vacío'

    ring = coords[0]
    if not isinstance(ring, list) or len(ring) < 4:
        return False, 'el polígono debe tener al menos 4 puntos (anillo cerrado)'

    if ring[0] != ring[-1]:
        return False, 'el anillo exterior del polígono debe estar cerrado'

    for pt in ring:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return False, 'cada coordenada debe ser [lon, lat]'
        lon, lat = pt[0], pt[1]
        if not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
            return False, 'las coordenadas deben ser numéricas'
        if abs(lat) > 90:
            return False, f'latitud {lat} fuera de rango [-90, 90]'
        if abs(lon) > 180:
            return False, f'longitud {lon} fuera de rango [-180, 180]'

    return True, ''


def _generate_id():
    """Generate a short hex entity ID."""
    return os.urandom(8).hex()


def _get_iuws_endpoint(codigo_provincia):
    """Resolve IUWS endpoint URL for a given province code."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute(
            "SELECT iuws_base_url, sandbox_url, comunidad "
            "FROM cue_endpoints_autonomicos "
            "WHERE codigo_provincia = %s AND activo = true",
            (codigo_provincia,)
        )
        row = cur.fetchone()
        cur.close()
        conn.close()
        if row:
            return dict(row)
        return None
    except Exception as e:
        logger.error(f"Error resolving IUWS endpoint for provincia {codigo_provincia}: {e}")
        return None


# ===========================================================================
# AgriFarm routes
# ===========================================================================

@cue_bp.route('/explotaciones', methods=['GET'])
@require_auth
def list_explotaciones():
    """List AgriFarm entities for current tenant with optional filters."""
    tenant = get_current_tenant()
    incluir_inactivos = request.args.get('incluir_inactivos', 'false').lower() == 'true'
    q_parts = [_tenant_filter()]
    if not incluir_inactivos:
        q_parts.append(ACTIVE_Q)

    municipio = request.args.get('municipio')
    if municipio:
        q_parts.append(f'address.addressLocality=="{municipio}"')

    nombre = request.args.get('nombre')
    if nombre:
        q_parts.append(f'name~="{nombre}"')

    q = ';'.join(q_parts)
    status, data = query_entities('AgriFarm', tenant, {'q': q})
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


# ===========================================================================
# IUWS endpoint routing (infrastructure configuration)
# ===========================================================================


@cue_bp.route('/endpoints-autonomicos', methods=['GET'])
@require_auth
def list_endpoints_autonomicos():
    """List all configured IUWS endpoints."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute(
            "SELECT codigo_provincia, comunidad, iuws_base_url, sandbox_url, activo "
            "FROM cue_endpoints_autonomicos "
            "ORDER BY codigo_provincia"
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify([dict(r) for r in rows]), 200
    except Exception as e:
        logger.error(f"Error listing autonomic endpoints: {e}")
        return jsonify({'error': 'Error al consultar endpoints autonómicos'}), 500


@cue_bp.route('/endpoints-autonomicos/<codigo_provincia>', methods=['GET'])
@require_auth
def get_endpoint_autonomico(codigo_provincia):
    """Get IUWS endpoint for a specific province code."""
    result = _get_iuws_endpoint(codigo_provincia)
    if result:
        return jsonify(result), 200
    return jsonify({'error': f'No hay endpoint configurado para la provincia {codigo_provincia}'}), 404


@cue_bp.route('/explotaciones', methods=['POST'])
@require_auth
def create_explotacion():
    """Create AgriFarm entity in Orion-LD."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    farm_id = _generate_id()
    attributes = {
        'name': _property(body.get('nombre', '')),
        'description': _property(body.get('descripcion', '')),
        'contactPoint': _property(body.get('contacto', '')),
        'address': _property(body.get('direccion', '')),
        'version': _property(1),
        'isActive': _property(True),
    }

    if body.get('regepa'):
        attributes['regepa'] = _property(body['regepa'])
    if body.get('cif_entidad_habilitada'):
        attributes['cifEntidadHabilitada'] = _property(body['cif_entidad_habilitada'])

    attributes['tenantId'] = _property(tenant)

    municipio = body.get('municipio', '')
    provincia = body.get('provincia', '')
    if municipio or provincia:
        attributes['address'] = _property({
            'addressLocality': municipio,
            'addressRegion': provincia,
        })

    coordenadas = body.get('coordenadas')
    if coordenadas and len(coordenadas) == 2:
        attributes['location'] = _geo_property({
            'type': 'Point',
            'coordinates': [coordenadas[0], coordenadas[1]],
        })

    nif = body.get('nif')
    if nif:
        attributes['ownedBy'] = _relationship(
            _entity_uri('Person', tenant, nif)
        )

    status, resp = create_entity('AgriFarm', tenant, farm_id, attributes)
    if status not in (201, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriFarm', tenant, farm_id)
    return jsonify(entity), 201


@cue_bp.route('/explotaciones/<farm_id>', methods=['GET'])
@require_auth
def get_explotacion(farm_id):
    """Get single AgriFarm."""
    tenant = get_current_tenant()
    status, data = get_entity('AgriFarm', tenant, farm_id)
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


@cue_bp.route('/explotaciones/<farm_id>', methods=['PUT'])
@require_auth
def update_explotacion(farm_id):
    """Update AgriFarm fields."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    attributes = {}

    if 'nombre' in body:
        attributes['name'] = _property(body['nombre'])
    if 'descripcion' in body:
        attributes['description'] = _property(body['descripcion'])
    if 'contacto' in body:
        attributes['contactPoint'] = _property(body['contacto'])

    if 'regepa' in body:
        attributes['regepa'] = _property(body['regepa'])
    if 'cif_entidad_habilitada' in body:
        attributes['cifEntidadHabilitada'] = _property(body['cif_entidad_habilitada'])

    municipio = body.get('municipio')
    provincia = body.get('provincia')
    if municipio is not None or provincia is not None:
        addr_obj = {}
        if municipio is not None:
            addr_obj['addressLocality'] = municipio
        if provincia is not None:
            addr_obj['addressRegion'] = provincia
        attributes['address'] = _property(addr_obj)

    coordenadas = body.get('coordenadas')
    if coordenadas and len(coordenadas) == 2:
        attributes['location'] = _geo_property({
            'type': 'Point',
            'coordinates': [coordenadas[0], coordenadas[1]],
        })

    if 'nif' in body:
        nif = body['nif']
        if nif:
            attributes['ownedBy'] = _relationship(
                _entity_uri('Person', tenant, nif)
            )
        else:
            attributes['ownedBy'] = _relationship('')

    if not attributes:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    status, resp = update_entity('AgriFarm', tenant, farm_id, attributes)
    if status not in (200, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriFarm', tenant, farm_id)
    return jsonify(entity)


@cue_bp.route('/explotaciones/<farm_id>', methods=['DELETE'])
@require_auth
def delete_explotacion(farm_id):
    """Soft-delete AgriFarm (isActive=false)."""
    tenant = get_current_tenant()
    status, resp = delete_entity('AgriFarm', tenant, farm_id)
    if status not in (200, 204):
        return jsonify({'error': resp}), status
    return jsonify({'status': 'deleted', 'id': farm_id})


@cue_bp.route('/explotaciones/<farm_id>/restore', methods=['POST'])
@require_auth
def restore_explotacion(farm_id):
    """Restore a soft-deleted AgriFarm (set isActive=true)."""
    tenant = get_current_tenant()
    status, result = update_entity('AgriFarm', tenant, farm_id, {'isActive': _property(True)})
    if status == 204:
        return jsonify({'status': 'restored', 'id': farm_id}), 200
    return jsonify(result), status


# ===========================================================================
# AgriParcel routes
# ===========================================================================

@cue_bp.route('/explotaciones/<farm_id>/parcelas', methods=['GET'])
@require_auth
def list_parcelas_by_farm(farm_id):
    """Query AgriParcel by hasAgriFarm relationship + isActive."""
    tenant = get_current_tenant()
    farm_uri = _entity_uri('AgriFarm', tenant, farm_id)
    incluir_inactivos = request.args.get('incluir_inactivos', 'false').lower() == 'true'
    q_parts = [_tenant_filter(), f'hasAgriFarm=="{farm_uri}"']
    if not incluir_inactivos:
        q_parts.append(ACTIVE_Q)
    q = ';'.join(q_parts)
    status, data = query_entities('AgriParcel', tenant, {'q': q})
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


@cue_bp.route('/parcelas', methods=['POST'])
@require_auth
def create_parcela():
    """Create AgriParcel entity in Orion-LD."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    parcel_id = _generate_id()
    attributes = {
        'name': _property(body.get('nombre', '')),
        'tenantId': _property(tenant),
        'version': _property(1),
        'isActive': _property(True),
    }

    if 'area_ha' in body:
        attributes['area'] = _property(body['area_ha'])
    if 'cultivo' in body:
        attributes['cropType'] = _property(body['cultivo'])
    if 'estado' in body:
        attributes['state'] = _property(body['estado'])
    if 'riego' in body:
        attributes['irrigation'] = _property(body['riego'])

    explotacion_id = body.get('explotacion_id')
    if explotacion_id:
        attributes['hasAgriFarm'] = _relationship(
            _entity_uri('AgriFarm', tenant, explotacion_id)
        )

    status, resp = create_entity('AgriParcel', tenant, parcel_id, attributes)
    if status not in (201, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriParcel', tenant, parcel_id)
    return jsonify(entity), 201


@cue_bp.route('/parcelas/<parcel_id>', methods=['GET'])
@require_auth
def get_parcela(parcel_id):
    """Get single AgriParcel."""
    tenant = get_current_tenant()
    status, data = get_entity('AgriParcel', tenant, parcel_id)
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


@cue_bp.route('/parcelas/<parcel_id>', methods=['PUT'])
@require_auth
def update_parcela(parcel_id):
    """Update AgriParcel fields."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    attributes = {}

    field_map = {
        'nombre': 'name',
        'area_ha': 'area',
        'cultivo': 'cropType',
        'estado': 'state',
        'riego': 'irrigation',
    }

    for client_key, ld_key in field_map.items():
        if client_key in body:
            attributes[ld_key] = _property(body[client_key])

    if 'explotacion_id' in body:
        attributes['hasAgriFarm'] = _relationship(
            _entity_uri('AgriFarm', tenant, body['explotacion_id'])
        )

    if not attributes:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    status, resp = update_entity('AgriParcel', tenant, parcel_id, attributes)
    if status not in (200, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriParcel', tenant, parcel_id)
    return jsonify(entity)


@cue_bp.route('/parcelas/<parcel_id>', methods=['DELETE'])
@require_auth
def delete_parcela(parcel_id):
    """Soft-delete AgriParcel."""
    tenant = get_current_tenant()
    status, resp = delete_entity('AgriParcel', tenant, parcel_id)
    if status not in (200, 204):
        return jsonify({'error': resp}), status
    return jsonify({'status': 'deleted', 'id': parcel_id})


@cue_bp.route('/parcelas/<parcel_id>/restore', methods=['POST'])
@require_auth
def restore_parcela(parcel_id):
    """Restore a soft-deleted AgriParcel."""
    tenant = get_current_tenant()
    status, result = update_entity('AgriParcel', tenant, parcel_id, {'isActive': _property(True)})
    if status == 204:
        return jsonify({'status': 'restored', 'id': parcel_id}), 200
    return jsonify(result), status


# ===========================================================================
# AgriCropDeclaration routes
# ===========================================================================

@cue_bp.route('/parcelas/<parcel_id>/declaraciones', methods=['GET'])
@require_auth
def list_declaraciones_by_parcela(parcel_id):
    """Query AgriCropDeclaration by hasAgriParcel relationship."""
    tenant = get_current_tenant()
    parcel_uri = _entity_uri('AgriParcel', tenant, parcel_id)
    incluir_inactivos = request.args.get('incluir_inactivos', 'false').lower() == 'true'
    q_parts = [_tenant_filter(), f'hasAgriParcel=="{parcel_uri}"']
    if not incluir_inactivos:
        q_parts.append(ACTIVE_Q)
    q = ';'.join(q_parts)
    status, data = query_entities('AgriCropDeclaration', tenant, {'q': q})
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


@cue_bp.route('/declaraciones', methods=['POST'])
@require_auth
def create_declaracion():
    """Create AgriCropDeclaration entity in Orion-LD."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    decl_id = _generate_id()
    attributes = {
        'campaignYear': _property(body.get('campanya', '')),
        'declaredCrop': _property(body.get('cultivo', '')),
        'tenantId': _property(tenant),
        'version': _property(1),
        'isActive': _property(True),
    }

    superficie = body.get('superficie_ha')
    if superficie is not None:
        attributes['declaredArea'] = _property(superficie)

    parcela_id = body.get('parcela_id')
    if parcela_id:
        attributes['hasAgriParcel'] = _relationship(
            _entity_uri('AgriParcel', tenant, parcela_id)
        )

    status, resp = create_entity('AgriCropDeclaration', tenant, decl_id, attributes)
    if status not in (201, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriCropDeclaration', tenant, decl_id)
    return jsonify(entity), 201


@cue_bp.route('/declaraciones/<decl_id>', methods=['GET'])
@require_auth
def get_declaracion(decl_id):
    """Get single AgriCropDeclaration."""
    tenant = get_current_tenant()
    status, data = get_entity('AgriCropDeclaration', tenant, decl_id)
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


@cue_bp.route('/declaraciones/<decl_id>', methods=['PUT'])
@require_auth
def update_declaracion(decl_id):
    """Update AgriCropDeclaration fields."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    attributes = {}

    field_map = {
        'campanya': 'campaignYear',
        'cultivo': 'declaredCrop',
        'superficie_ha': 'declaredArea',
    }

    for client_key, ld_key in field_map.items():
        if client_key in body:
            attributes[ld_key] = _property(body[client_key])

    if 'parcela_id' in body:
        attributes['hasAgriParcel'] = _relationship(
            _entity_uri('AgriParcel', tenant, body['parcela_id'])
        )

    if not attributes:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    status, resp = update_entity('AgriCropDeclaration', tenant, decl_id, attributes)
    if status not in (200, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriCropDeclaration', tenant, decl_id)
    return jsonify(entity)


@cue_bp.route('/declaraciones/<decl_id>', methods=['DELETE'])
@require_auth
def delete_declaracion(decl_id):
    """Soft-delete AgriCropDeclaration."""
    tenant = get_current_tenant()
    status, resp = delete_entity('AgriCropDeclaration', tenant, decl_id)
    if status not in (200, 204):
        return jsonify({'error': resp}), status
    return jsonify({'status': 'deleted', 'id': decl_id})


@cue_bp.route('/declaraciones/<decl_id>/restore', methods=['POST'])
@require_auth
def restore_declaracion(decl_id):
    """Restore a soft-deleted AgriCropDeclaration."""
    tenant = get_current_tenant()
    status, result = update_entity('AgriCropDeclaration', tenant, decl_id, {'isActive': _property(True)})
    if status == 204:
        return jsonify({'status': 'restored', 'id': decl_id}), 200
    return jsonify(result), status


@cue_bp.route('/declaraciones/<decl_id>/duplicar', methods=['POST'])
@require_auth
def duplicar_declaracion(decl_id):
    """Duplicate a crop declaration for a new campaign year."""
    tenant = get_current_tenant()
    data = request.json or {}

    # Get the original declaration
    status, original = get_entity('AgriCropDeclaration', tenant, decl_id)
    if status != 200:
        return jsonify({'error': f'Declaración no encontrada (status {status})'}), 404

    # Determine target campaign year
    nueva_campanya = data.get('campanya')
    if not nueva_campanya:
        campanya_actual = original.get('campaignYear')
        if isinstance(campanya_actual, dict):
            campanya_actual = campanya_actual.get('value', 2026)
        nueva_campanya = campanya_actual + 1

    # Build new declaration from original
    new_id = _generate_id()
    attributes = {
        "campaignYear": _property(nueva_campanya),
        "tenantId": _property(tenant),
        "version": _property(1),
        "isActive": _property(True),
    }

    # Copy crop and area if present
    for attr_key, ngsi_key in [
        ('declaredCrop', 'declaredCrop'),
        ('declaredArea', 'declaredArea'),
    ]:
        val = original.get(attr_key)
        if val is not None:
            attributes[ngsi_key] = _property(val if not isinstance(val, dict) else val.get('value', val))

    # Copy relationship to the same AgriParcel
    parcel_rel = original.get('hasAgriParcel')
    if parcel_rel:
        attributes['hasAgriParcel'] = {
            "type": "Relationship",
            "object": parcel_rel.get('object') if isinstance(parcel_rel, dict) else parcel_rel
        }

    status, result = create_entity('AgriCropDeclaration', tenant, new_id, attributes)
    if status in (200, 201):
        return jsonify({
            'id': new_id,
            'campanya': nueva_campanya,
            'duplicado_de': decl_id,
            'status': 'created'
        }), 201
    return jsonify({'error': f'Error al duplicar: {result}'}), status


# ===========================================================================
# SigpacEnclosure routes (spatial — PostGIS cache + Orion-LD)
# ===========================================================================

@cue_bp.route('/declaraciones/<decl_id>/recintos', methods=['GET'])
@require_auth
def list_recintos_by_declaracion(decl_id):
    """
    Query Orion-LD SigpacEnclosure by hasAgriCropDeclaration relationship
    and enrich each result with GeoJSON geometry from PostGIS cache.
    """
    tenant = get_current_tenant()
    decl_uri = _entity_uri('AgriCropDeclaration', tenant, decl_id)
    incluir_inactivos = request.args.get('incluir_inactivos', 'false').lower() == 'true'
    q_parts = [_tenant_filter(), f'hasAgriCropDeclaration=="{decl_uri}"']
    if not incluir_inactivos:
        q_parts.append(ACTIVE_Q)
    q = ';'.join(q_parts)
    status, data = query_entities('SigpacEnclosure', tenant, {'q': q})
    if status != 200:
        return jsonify({'error': data}), status

    if not data:
        return jsonify([])

    orion_ids = [e.get('id', '') for e in data if e.get('id')]
    if not orion_ids:
        return jsonify(data)

    conn = None
    cur = None
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        placeholders = ','.join('%s' for _ in orion_ids)
        cur.execute(f"""
            SELECT orion_entity_id, ST_AsGeoJSON(geometria) AS geometria_geojson
            FROM cue_recinto_sigpac
            WHERE orion_entity_id IN ({placeholders})
              AND tenant_id = %s
        """, (*orion_ids, tenant))
        geo_rows = cur.fetchall()

        geo_map = {}
        for row in geo_rows:
            oid = row['orion_entity_id']
            geojson_str = row['geometria_geojson']
            if geojson_str:
                geo_map[oid] = json.loads(geojson_str)

        for entity in data:
            eid = entity.get('id', '')
            if eid in geo_map:
                entity['geometria'] = geo_map[eid]

        return jsonify(data)

    except psycopg2.Error as e:
        logger.error(f"PostGIS query error for recintos: {e}")
        return jsonify(data)
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


@cue_bp.route('/recintos/batch', methods=['POST'])
@require_auth
def create_recintos_batch():
    """Create multiple SigpacEnclosure entities in one request."""
    data = request.json or {}
    recintos = data.get('recintos', [])
    if not recintos or not isinstance(recintos, list):
        return jsonify({'error': 'Se requiere un array "recintos" con al menos un elemento'}), 400

    tenant = get_current_tenant()
    results = []
    errors = []

    for i, recinto_data in enumerate(recintos):
        recinto_id = recinto_data.get('id') or _generate_id()
        geo = recinto_data.get('geometria', {})

        valid, err = _validate_polygon(geo)
        if not valid:
            errors.append({'index': i, 'error': f'Geometría inválida: {err}'})
            continue

        attributes = {
            "sigpacReference": _property(recinto_data.get('referencia_sigpac', '')),
            "eligibleArea": _property({
                "value": recinto_data.get('superficie_admisible_ha', 0),
                "unitCode": "HAR"
            }),
            "location": _geo_property(geo),
            "tenantId": _property(tenant),
            "version": _property(1),
            "isActive": _property(True),
        }

        decl_id = recinto_data.get('declaracion_id')
        if decl_id:
            decl_uri = _entity_uri('AgriCropDeclaration', tenant, decl_id)
            attributes['hasAgriCropDeclaration'] = _relationship(decl_uri)

        status, result = create_entity('SigpacEnclosure', tenant, recinto_id, attributes)
        if status in (200, 201):
            results.append({'id': recinto_id, 'status': 'created'})
        else:
            errors.append({'index': i, 'id': recinto_id, 'error': str(result)})

    return jsonify({
        'total': len(recintos),
        'created': len(results),
        'errors': len(errors),
        'results': results,
        'error_details': errors if errors else None,
    }), 201 if results else 400


@cue_bp.route('/recintos', methods=['POST'])
@require_auth
def create_recinto():
    """
    Create SigpacEnclosure entity with GeoJSON Polygon in location.
    Also syncs geometry to PostGIS cache.
    """
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    location = body.get('location') or body.get('geometria')
    if not location:
        return jsonify({'error': 'Se requiere location o geometria (GeoJSON Polygon)'}), 400

    if not isinstance(location, dict):
        return jsonify({'error': 'location debe ser un objeto GeoJSON'}), 400

    valid, err = _validate_polygon(location)
    if not valid:
        return jsonify({'error': f'Geometría inválida: {err}'}), 400

    enclosure_id = _generate_id()
    attributes = {
        'sigpacReference': _property(body.get('referencia_sigpac', '')),
        'eligibleArea': _property(body.get('superficie_elegible', 0)),
        'location': _geo_property(location),
        'tenantId': _property(tenant),
        'version': _property(1),
        'isActive': _property(True),
    }

    declaracion_id = body.get('declaracion_id')
    if declaracion_id:
        attributes['hasAgriCropDeclaration'] = _relationship(
            _entity_uri('AgriCropDeclaration', tenant, declaracion_id)
        )

    status, resp = create_entity('SigpacEnclosure', tenant, enclosure_id, attributes)
    if status not in (201, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('SigpacEnclosure', tenant, enclosure_id)
    return jsonify(entity), 201


@cue_bp.route('/recintos/<enclosure_id>', methods=['GET'])
@require_auth
def get_recinto(enclosure_id):
    """
    Get SigpacEnclosure geometry from PostGIS cache.
    Falls back to Orion-LD if not found in PostGIS.
    """
    tenant = get_current_tenant()
    entity_uri = _entity_uri('SigpacEnclosure', tenant, enclosure_id)

    conn = None
    cur = None
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT
                orion_entity_id,
                tenant_id,
                ST_AsGeoJSON(geometria) AS geometria_geojson,
                created_at,
                updated_at
            FROM cue_recinto_sigpac
            WHERE orion_entity_id = %s
              AND tenant_id = %s
        """, (entity_uri, tenant))
        row = cur.fetchone()

        if row:
            result = dict(row)
            geojson_str = result.pop('geometria_geojson', None)
            if geojson_str:
                result['geometria'] = json.loads(geojson_str)
            result['id'] = result.pop('orion_entity_id', entity_uri)
            return jsonify(result)

    except psycopg2.Error as e:
        logger.error(f"PostGIS query error for recinto {enclosure_id}: {e}")
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

    # Fallback: get entity metadata from Orion-LD
    status, entity = get_entity('SigpacEnclosure', tenant, enclosure_id)
    if status != 200:
        return jsonify({'error': entity}), status
    return jsonify(entity)


@cue_bp.route('/recintos/<enclosure_id>', methods=['PUT'])
@require_auth
def update_recinto(enclosure_id):
    """Update SigpacEnclosure fields. Validates Polygon if geometria provided."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body:
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    attributes = {}

    if 'referencia_sigpac' in body:
        attributes['sigpacReference'] = _property(body['referencia_sigpac'])

    if 'superficie_elegible' in body:
        attributes['eligibleArea'] = _property(body['superficie_elegible'])

    location = body.get('location') or body.get('geometria')
    if location is not None:
        if not isinstance(location, dict):
            return jsonify({'error': 'location debe ser un objeto GeoJSON'}), 400
        valid, err = _validate_polygon(location)
        if not valid:
            return jsonify({'error': f'Geometría inválida: {err}'}), 400
        attributes['location'] = _geo_property(location)

    if 'declaracion_id' in body:
        attributes['hasAgriCropDeclaration'] = _relationship(
            _entity_uri('AgriCropDeclaration', tenant, body['declaracion_id'])
        )

    if not attributes:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    status, resp = update_entity('SigpacEnclosure', tenant, enclosure_id, attributes)
    if status not in (200, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('SigpacEnclosure', tenant, enclosure_id)
    return jsonify(entity)


@cue_bp.route('/recintos/<enclosure_id>', methods=['DELETE'])
@require_auth
def delete_recinto(enclosure_id):
    """Soft-delete SigpacEnclosure."""
    tenant = get_current_tenant()
    status, resp = delete_entity('SigpacEnclosure', tenant, enclosure_id)
    if status not in (200, 204):
        return jsonify({'error': resp}), status
    return jsonify({'status': 'deleted', 'id': enclosure_id})


@cue_bp.route('/recintos/<enclosure_id>/restore', methods=['POST'])
@require_auth
def restore_recinto(enclosure_id):
    """Restore a soft-deleted SigpacEnclosure."""
    tenant = get_current_tenant()
    status, result = update_entity('SigpacEnclosure', tenant, enclosure_id, {'isActive': _property(True)})
    if status == 204:
        return jsonify({'status': 'restored', 'id': enclosure_id}), 200
    return jsonify(result), status


# =========================================================================
# SIEX RECORDS: AgriPhytosanitary (/tratamientos) and AgriFertilize
# (/fertilizaciones). Every record comes from one completed field operation;
# see app/siex_records.py for the contract.
# =========================================================================

def _record_response(fn, *args):
    try:
        status, body = fn(*args)
    except siex_records.RecordError as e:
        return jsonify(e.body()), e.status
    except psycopg2.Error:
        # Ledger unreachable or migration 009 not applied: nothing was written.
        logger.exception('SIEX record ledger unavailable')
        return jsonify({'error': 'ledger_unavailable'}), 503
    return jsonify(body), status


# Who may withdraw or restore a legal record, or name its adviser: the technical adviser and the administrators.
_RECORD_MANAGER_ROLES = frozenset({'TechnicalConsultant', 'TenantAdmin', 'PlatformAdmin'})


def _is_record_manager():
    # Roles belong to the caller's own tenant: they say nothing on the tenant a gestor acts for.
    return not getattr(g, 'gestor_target_tenant', None) and bool(_RECORD_MANAGER_ROLES & set(getattr(g, 'roles', []) or []))


def _move_record(fn, record_type, entity_id):
    """Withdraw or restore a record: an adviser or administrator of the tenant, giving the reason (``motivo``)."""
    if not _is_record_manager():
        return jsonify({'error': 'record_manager_required'}), 403
    body = request.get_json(silent=True)
    motivo = body.get('motivo') if isinstance(body, dict) else None
    return _record_response(fn, get_current_tenant(), record_type, entity_id, motivo, g.user_id)


def _list_records(record_type):
    tenant = get_current_tenant()
    params = {}
    parcela_id = request.args.get('parcela_id')
    parcel_urn = _resolve_parcel_uri(tenant, parcela_id) if parcela_id else ''
    if parcel_urn:
        params['q'] = f'hasAgriParcel=="{parcel_urn}"'
    status, result = query_entities(record_type, tenant, params)
    if status != 200:
        return jsonify(result), status
    items = result if isinstance(result, list) else []
    if request.args.get('incluir_anulados', 'false').lower() == 'true':
        try:
            items = items + siex_records.withdrawn_snapshots(tenant, record_type, parcel_urn)
        except psycopg2.Error:
            logger.exception('SIEX record ledger unavailable')
            return jsonify({'error': 'ledger_unavailable'}), 503
    return jsonify(items), 200


def _get_record(record_type, record_id):
    tenant = get_current_tenant()
    status, result = get_entity(record_type, tenant, record_id)
    return jsonify(result), status


@cue_bp.route('/tratamientos', methods=['GET'])
@require_auth
def list_tratamientos():
    """List current AgriPhytosanitary records (withdrawn ones on request)."""
    return _list_records('AgriPhytosanitary')


@cue_bp.route('/tratamientos', methods=['POST'])
@require_auth
def create_tratamiento():
    """Register the AgriPhytosanitary record of a completed spraying operation."""
    body = request.get_json(silent=True) or {}
    # Field operations names the user it acts for; a user's own call is theirs, whatever it says.
    internal = g.user_id == 'internal-service'
    if not internal and not _is_record_manager():
        # Field operations registers for whoever completed the operation (it checks they did); a user registers
        # or replaces a record directly only as an adviser or administrator of the tenant (PND-732).
        return jsonify({'error': 'record_manager_required'}), 403
    user = body.get('usuario') if internal else g.user_id
    if internal and body.get('reemplazar') is True and 'motivo' in body and not (isinstance(user, str) and user.strip()):
        # A correction made for a person names them in the history (who replaced or put back the record).
        return jsonify({'error': 'usuario_required'}), 400
    # Putting back a withdrawn use (the correction of its sowing): field operations or a record manager. Stated
    # here too, so loosening who may register never lets anyone else revive a record.
    revive = internal or _is_record_manager()
    return _record_response(functools.partial(siex_records.register, revive=revive), get_current_tenant(),
                            'AgriPhytosanitary', body, user)


@cue_bp.route('/tratamientos/valoracion', methods=['POST'])
@require_auth
def assess_tratamiento_result():
    """Bring the efficacy and the remarks of a spraying (``operation_id``) to its record, nothing else."""
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    user = body.get('usuario') if g.user_id == 'internal-service' else g.user_id
    return _record_response(siex_records.update_assessment, get_current_tenant(), body.get('operation_id'), user)


@cue_bp.route('/tratamientos/<tratamiento_id>/versiones', methods=['GET'])
@require_auth
def list_tratamiento_versiones(tratamiento_id):
    """Earlier versions of a treatment record (what each held and why it was replaced)."""
    return _record_response(siex_records.versions, get_current_tenant(), 'AgriPhytosanitary', tratamiento_id)


@cue_bp.route('/tratamientos/<tratamiento_id>', methods=['GET'])
@require_auth
def get_tratamiento(tratamiento_id):
    return _get_record('AgriPhytosanitary', tratamiento_id)


@cue_bp.route('/tratamientos/<tratamiento_id>/baja', methods=['POST'])
@cue_bp.route('/tratamientos/<tratamiento_id>', methods=['DELETE'])
@require_auth
def delete_tratamiento(tratamiento_id):
    """Withdraw a record (history kept in PostgreSQL, entity removed from the broker).

    Field operations (internal secret, ``POST .../baja`` only) may withdraw a use of treated seed when the user it
    names (``usuario``, compulsory) corrects its sowing; never any other record."""
    if g.user_id == 'internal-service':
        body = request.get_json(silent=True)
        body = body if isinstance(body, dict) else {}
        user = body.get('usuario')
        if not isinstance(user, str) or not user.strip():
            return jsonify({'error': 'usuario_required'}), 400
        return _record_response(functools.partial(siex_records.withdraw, seed_use_only=True), get_current_tenant(),
                                'AgriPhytosanitary', tratamiento_id, body.get('motivo'), user.strip())
    return _move_record(siex_records.withdraw, 'AgriPhytosanitary', tratamiento_id)


@cue_bp.route('/tratamientos/<tratamiento_id>/restore', methods=['POST'])
@require_auth
def restore_tratamiento(tratamiento_id):
    return _move_record(siex_records.restore, 'AgriPhytosanitary', tratamiento_id)


@cue_bp.route('/tratamientos/<tratamiento_id>/campos-legales', methods=['POST'])
@require_auth
def complete_tratamiento(tratamiento_id):
    """Complete the legal copy of a treatment: ``situacion_tierra`` (no crop stood that day),
    ``recintos`` (the SIGPAC enclosures treated) or ``asesor_id`` (its adviser), one at a time."""
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    if sum(k in body for k in ('recintos', 'situacion_tierra', 'asesor_id')) > 1:
        return jsonify({'error': 'one_field_at_a_time'}), 400
    if 'asesor_id' in body and not _is_record_manager():
        return jsonify({'error': 'record_manager_required'}), 403
    if 'asesor_id' in body:
        return _record_response(siex_records.complete_adviser, get_current_tenant(), tratamiento_id, body, g.user_id)
    complete = siex_records.complete_enclosures if 'recintos' in body else siex_records.complete_land_situation
    return _record_response(complete, get_current_tenant(), tratamiento_id, body)


@cue_bp.route('/registro-fitosanitario/recintos', methods=['GET'])
@require_auth
def last_treated_enclosures():
    """The last treated SIGPAC enclosures confirmed for a parcel (?parcela=URN), to offer them again."""
    parcel = (request.args.get('parcela') or '').strip()
    if not parcel:
        return jsonify({'error': 'parcela_required'}), 400
    try:
        refs = siex_records.last_enclosures(get_current_tenant(), parcel)
    except psycopg2.Error:
        logger.exception('SIEX record ledger unavailable')
        return jsonify({'error': 'ledger_unavailable'}), 503
    return jsonify({'parcela': parcel, 'recintos': refs}), 200


@cue_bp.route('/registros/revalidar', methods=['POST'])
@require_auth
def revalidate_records():
    """Judge again this tenant's treatments that are not valid (after a catalogue load). Admins only."""
    roles = getattr(g, 'roles', []) or []
    if not ({'TenantAdmin', 'PlatformAdmin'} & set(roles)):
        return jsonify({'error': 'Acceso restringido a administración'}), 403
    return _record_response(siex_records.revalidate, get_current_tenant())


@cue_bp.route('/registro-fitosanitario/export', methods=['GET'])
@require_auth
def export_phytosanitary_register():
    """Machine-readable phytosanitary register (Reg. (UE) 2023/564): ?formato=csv|json and
    ?campana=YYYY or ?desde=YYYY-MM-DD&hasta=YYYY-MM-DD (366 days at most)."""
    import csv
    import io
    from datetime import date as _date
    tenant = get_current_tenant()
    fmt = (request.args.get('formato') or 'csv').lower().strip()
    if fmt not in ('csv', 'json'):
        return jsonify({'error': 'export_format_invalid'}), 400
    try:
        if request.args.get('campana'):
            year = int(request.args['campana'])
            if not (2000 <= year <= 2100):
                raise ValueError
            desde, hasta = _date(year, 1, 1), _date(year, 12, 31)
        else:
            desde = _date.fromisoformat(request.args.get('desde', ''))
            hasta = _date.fromisoformat(request.args.get('hasta', ''))
    except ValueError:
        return jsonify({'error': 'export_range_invalid'}), 400
    try:
        rows = siex_records.export_register(tenant, desde, hasta)
    except siex_records.RecordError as e:
        return jsonify(e.body()), e.status
    except psycopg2.Error:
        logger.exception('SIEX record ledger unavailable')
        return jsonify({'error': 'ledger_unavailable'}), 503
    try:
        pending = siex_records.unregistered(tenant, desde, hasta)
    except SourceReadError:
        # The register is whole without it: exported, saying that this could not be checked.
        logger.exception('unregistered treatments not checked', extra={'tenant': tenant})
        pending = {'sin_registrar': None, 'sin_completar': None}
    missing = pending['sin_registrar']
    headers = {'X-Registro-Sin-Registrar': 'desconocido' if missing is None else str(len(missing))}
    logger.info('phytosanitary register exported', extra={
        'tenant': tenant, 'user': getattr(g, 'user_id', None), 'desde': desde.isoformat(),
        'hasta': hasta.isoformat(), 'filas': len(rows), 'formato': fmt})
    filename = f'registro-fitosanitario-{desde.isoformat()}-{hasta.isoformat()}.{fmt}'
    if fmt == 'json':
        return Response(json.dumps({'desde': desde.isoformat(), 'hasta': hasta.isoformat(), 'registros': rows, **pending},
                                   ensure_ascii=False, default=str),
                        mimetype='application/json',
                        headers={**headers, 'Content-Disposition': f'attachment; filename="{filename}"'})
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';', lineterminator='\r\n')
    writer.writerow(siex_records.EXPORT_COLUMNS)
    for row in rows:
        writer.writerow(siex_records.csv_row(row))
    return Response('\ufeff' + out.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={**headers, 'Content-Disposition': f'attachment; filename="{filename}"'})


@cue_bp.route('/fertilizaciones', methods=['GET'])
@require_auth
def list_fertilizaciones():
    """List current AgriFertilize records (withdrawn ones on request)."""
    return _list_records('AgriFertilize')


@cue_bp.route('/fertilizaciones', methods=['POST'])
@require_auth
def create_fertilizacion():
    """Register the AgriFertilize record of a completed fertilization operation (field operations, or an adviser
    or administrator of the tenant: PND-732)."""
    if g.user_id != 'internal-service' and not _is_record_manager():
        return jsonify({'error': 'record_manager_required'}), 403
    return _record_response(siex_records.register, get_current_tenant(), 'AgriFertilize',
                            request.get_json(silent=True) or {})


@cue_bp.route('/fertilizaciones/<fertilizacion_id>', methods=['GET'])
@require_auth
def get_fertilizacion(fertilizacion_id):
    return _get_record('AgriFertilize', fertilizacion_id)


@cue_bp.route('/fertilizaciones/<fertilizacion_id>/baja', methods=['POST'])
@cue_bp.route('/fertilizaciones/<fertilizacion_id>', methods=['DELETE'])
@require_auth
def delete_fertilizacion(fertilizacion_id):
    return _move_record(siex_records.withdraw, 'AgriFertilize', fertilizacion_id)


@cue_bp.route('/fertilizaciones/<fertilizacion_id>/restore', methods=['POST'])
@require_auth
def restore_fertilizacion(fertilizacion_id):
    return _move_record(siex_records.restore, 'AgriFertilize', fertilizacion_id)


@cue_bp.route('/registros/<urn>/estado', methods=['GET'])
@require_auth
def record_state(urn):
    """State of a record by URN (vigente | anulado | desconocido); ``?aplicador=<ref>`` also says whether
    that reference names an applicator of this tenant's master."""
    return _record_response(siex_records.state, get_current_tenant(), urn, request.args.get('aplicador'))


# =========================================================================
# PRODUCT CATALOG ROUTES (ROPO + Fertilizantes master data)
# =========================================================================


def _int_arg(name: str, default: int) -> int:
    raw = request.args.get(name)
    if raw in (None, ''):
        return default
    value = int(raw)  # ValueError -> 400 in the caller
    if value < 1:
        raise ValueError(name)
    return value


@cue_bp.route('/productos-ropo', methods=['GET'])
@require_auth
def list_productos_ropo():
    """Phytosanitary products of the MAPA catalogue (open versions).

    ?q= (or ?nombre=) name, active substance or registry number; ?cultivo= crop name and/or
    ?cultivo_eppo= EPPO code (uses on its crop groups count); ?estado= (default autorizado);
    ?page= and ?limit= (at most 200); ?ambiguos=true adds products the crop rules cannot judge on
    that crop (cobertura=ambigua). Always a list.
    """
    try:
        page, limit = _int_arg('page', 1), _int_arg('limit', catalogo.MAX_LIMIT)
    except ValueError:
        return jsonify({'error': 'page_or_limit_invalid'}), 400
    try:
        rows = catalogo.list_products(
            q=request.args.get('q') or request.args.get('nombre'),
            cultivo=request.args.get('cultivo'),
            cultivo_eppo=request.args.get('cultivo_eppo'),
            # Empty means the default: readers take every listed row as authorised.
            estado=(request.args.get('estado') or '').strip() or 'autorizado',
            page=page, limit=limit,
            ambiguos=request.args.get('ambiguos', '').lower() in ('1', 'true'),
        )
    except Exception:
        logger.exception('phytosanitary catalogue unreadable')
        return jsonify({'error': 'catalogo_no_disponible'}), 503
    return jsonify(rows), 200


@cue_bp.route('/productos-ropo/<numero_registro>', methods=['GET'])
@require_auth
def get_producto_ropo(numero_registro):
    """One product of the MAPA catalogue with its authorised uses (the registry number is normalised)."""
    try:
        product = catalogo.product_detail(numero_registro)
    except Exception:
        logger.exception('phytosanitary catalogue unreadable')
        return jsonify({'error': 'catalogo_no_disponible'}), 503
    if product is None:
        return jsonify({'error': 'Producto ROPO no encontrado'}), 404
    return jsonify(product), 200


@cue_bp.route('/catalogo/evaluar', methods=['GET'])
@require_auth
def evaluate_against_catalogue():
    """Informative verdict of a planned or recorded treatment: the same engine as the record, nothing stored.

    ?numero_registro= (required), ?cultivo_eppo=, ?cultivo= (name), ?plaga=, ?dosis=, ?unidad=,
    ?fecha= (default today), ?fecha_cosecha=.
    """
    from .rules.engine import RulesUnavailable, assess_tratamiento
    args = request.args
    if not (args.get('numero_registro') or '').strip():
        return jsonify({'error': 'numero_registro_required'}), 400
    try:
        fecha = date.fromisoformat(args['fecha']) if args.get('fecha') else date.today()
        cosecha = date.fromisoformat(args['fecha_cosecha']) if args.get('fecha_cosecha') else None
    except ValueError:
        return jsonify({'error': 'fecha_invalid'}), 400
    if cosecha is not None and cosecha < fecha:
        return jsonify({'error': 'fecha_cosecha_before_fecha'}), 400
    try:
        verdict = assess_tratamiento(
            numero_registro=args['numero_registro'], dosis=args.get('dosis'),
            cultivo_eppo=args.get('cultivo_eppo'), cultivo_nombre=args.get('cultivo'),
            plaga=args.get('plaga'), fecha_aplicacion=fecha, fecha_cosecha=cosecha,
            fecha_registro=fecha, unidad_dosis=args.get('unidad'),
        )
    except RulesUnavailable:
        logger.exception('phytosanitary catalogue unreadable')
        return jsonify({'error': 'catalogo_no_disponible'}), 503
    return jsonify({**verdict, 'fuente': catalogo.FUENTE}), 200


@cue_bp.route('/catalogo/estado', methods=['GET'])
@require_auth
def catalogue_state():
    """MAPA date of the loaded catalogue, last load attempt and counts (for the «Fuente: MAPA» line)."""
    try:
        return jsonify(catalogo.state()), 200
    except Exception:
        logger.exception('phytosanitary catalogue unreadable')
        return jsonify({'error': 'catalogo_no_disponible'}), 503


@cue_bp.route('/productos-fertilizantes', methods=['GET'])
@require_auth
def list_productos_fertilizantes():
    """List/search fertilizer products with SCD Type 2 temporal validity."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor()

        query = request.args.get('q')
        tipo = request.args.get('tipo')
        estado = request.args.get('estado', 'autorizado')

        sql = """
            SELECT numero_registro, nombre_comercial, tipo,
                   composicion_n_pct, composicion_p_pct, composicion_k_pct,
                   fabricante, estado, cultivos_autorizados, dosis_maxima_kg_ha,
                   fecha_inicio_validez, fecha_fin_validez
            FROM cue_producto_fertilizante
            WHERE estado = %s AND fecha_fin_validez IS NULL
        """
        params = [estado]

        if query:
            sql += (" AND (nombre_comercial ILIKE %s OR numero_registro ILIKE %s)")
            params.extend([f'%{query}%', f'%{query}%'])

        if tipo:
            sql += " AND tipo = %s"
            params.append(tipo)

        sql += " ORDER BY nombre_comercial LIMIT 200"

        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify([dict(r) for r in rows]), 200
    except Exception as e:
        logger.error(f"Error querying fertilizer products: {e}")
        return jsonify({'error': 'Error al consultar productos fertilizantes'}), 500


@cue_bp.route('/productos-fertilizantes/<numero_registro>', methods=['GET'])
@require_auth
def get_producto_fertilizante(numero_registro):
    """Get a specific fertilizer product by registration number."""
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM cue_producto_fertilizante "
            "WHERE numero_registro = %s AND fecha_fin_validez IS NULL "
            "ORDER BY fecha_inicio_validez DESC LIMIT 1",
            (numero_registro,)
        )
        row = cur.fetchone()
        cur.close()
        conn.close()
        if row:
            return jsonify(dict(row)), 200
        return jsonify({'error': 'Producto fertilizante no encontrado'}), 404
    except Exception as e:
        logger.error(f"Error getting fertilizer product: {e}")
        return jsonify({'error': 'Error al consultar producto fertilizante'}), 500


# =========================================================================
# VALIDATION ROUTE
# =========================================================================

@cue_bp.route('/validate', methods=['POST'])
@require_auth
def validate_tratamiento_endpoint():
    """
    Validate a phytosanitary treatment against SIEX rules before creating.
    Does NOT create the entity — only validates.
    """
    from .rules.engine import validate_tratamiento as validate_tratamiento_rules

    data = request.json or {}
    tenant = get_current_tenant()

    required = ['numero_registro', 'dosis', 'cultivo', 'plaga', 'fecha_aplicacion']
    missing = [f for f in required if f not in data]
    if missing:
        return jsonify({'error': f'Faltan campos obligatorios: {", ".join(missing)}'}), 400

    try:
        fecha_aplicacion = date.fromisoformat(data['fecha_aplicacion'])
    except (ValueError, TypeError):
        return jsonify({'error': 'fecha_aplicacion debe ser una fecha ISO (YYYY-MM-DD)'}), 400

    fecha_cosecha = None
    if data.get('fecha_cosecha'):
        try:
            fecha_cosecha = date.fromisoformat(data['fecha_cosecha'])
        except (ValueError, TypeError):
            return jsonify({'error': 'fecha_cosecha debe ser una fecha ISO (YYYY-MM-DD)'}), 400

    result = validate_tratamiento_rules(
        numero_registro=data['numero_registro'],
        dosis=data['dosis'],
        cultivo=data['cultivo'],
        plaga=data.get('plaga', ''),
        fecha_aplicacion=fecha_aplicacion,
        fecha_cosecha=fecha_cosecha,
        unidad_dosis=data.get('unidad_dosis'),
    )

    # 422 only on a refusal; 503 when the catalogue could not be read; `no_validado` is not an error.
    if result.get('causa') == 'maestros_no_disponibles':
        return jsonify(result), 503
    status_code = 200 if result['valid'] or result.get('estado') == 'no_validado' else 422
    return jsonify(result), status_code


# ===========================================================================
# Register blueprint
# ===========================================================================

# =========================================================================
# SERIALIZATION ENDPOINT (Anti-Corruption Layer)
# =========================================================================

def _fetch_enclosures_for_parcelas(tenant: str, parcelas: list) -> list:
    """Resolve SigpacEnclosure entities for a list of parcels.

    Follows the canonical graph AgriParcel <- AgriCropDeclaration <- SigpacEnclosure,
    falling back to direct SigpacEnclosure.hasAgriParcel if no declarations exist.
    Each returned enclosure is tagged with '_parcel_uri' so the SIEX serializer
    places it under its owning parcel.
    """
    enclosures = []
    for p in parcelas:
        if not isinstance(p, dict):
            continue
        p_uri = p.get('id', '')
        p_id = _normalize_entity_id(p_uri)
        if not p_id:
            continue
        if not p_uri.startswith('urn:ngsi-ld:'):
            p_uri = _entity_uri('AgriParcel', tenant, p_id)

        decls = query_all(
            'AgriCropDeclaration', tenant,
            {'q': f'hasAgriParcel=="{p_uri}";{ACTIVE_Q}'}
        )
        decls = decls if isinstance(decls, list) else []

        parcel_encs = []
        for d in decls:
            if not isinstance(d, dict):
                continue
            d_uri = d.get('id', '')
            d_id = _normalize_entity_id(d_uri)
            if not d_id:
                continue
            if not d_uri.startswith('urn:ngsi-ld:'):
                d_uri = _entity_uri('AgriCropDeclaration', tenant, d_id)
            encs = query_all(
                'SigpacEnclosure', tenant,
                {'q': f'hasAgriCropDeclaration=="{d_uri}";{ACTIVE_Q}'}
            )
            if isinstance(encs, list):
                parcel_encs.extend(encs)

        # Fallback for legacy enclosures linked directly to AgriParcel
        if not parcel_encs:
            direct_encs = query_all(
                'SigpacEnclosure', tenant,
                {'q': f'hasAgriParcel=="{p_uri}";{ACTIVE_Q}'}
            )
            if isinstance(direct_encs, list):
                parcel_encs.extend(direct_encs)

        for enc in parcel_encs:
            if isinstance(enc, dict):
                tagged = dict(enc)
                tagged['_parcel_uri'] = p_uri
                enclosures.append(tagged)
    return enclosures

@cue_bp.route('/serialize/<farm_id>', methods=['GET'])
@require_auth
def serialize_explotacion(farm_id):
    """
    Serialize an entire explotacion (farm + parcels + enclosures + treatments
    + fertilizations) into a SIEX-compliant XML document.

    Query params:
        tipo: 'Alta' (default), 'Modificacion', or 'Anulacion'
        trace_id: original csv_trace_id (required for Modificacion/Anulacion)
        motivo: reason for cancellation (required for Anulacion)
        validate: 'true' (default) or 'false' — run XSD validation
    """
    tenant = get_current_tenant()
    payload_type = request.args.get('tipo', 'Alta')
    do_validate = request.args.get('validate', 'true').lower() != 'false'
    trace_id = request.args.get('trace_id')
    motivo = request.args.get('motivo')

    if payload_type not in ('Alta', 'Modificacion', 'Anulacion'):
        return jsonify({'error': 'Tipo debe ser Alta, Modificacion o Anulacion'}), 400

    try:
        # 1. Fetch farm from Orion-LD
        status, farm = get_entity('AgriFarm', tenant, farm_id)
        if status != 200:
            return jsonify({'error': f'Explotación no encontrada (status {status})'}), 404

        # 2. Fetch parcelas for this farm
        farm_uri = _entity_uri('AgriFarm', tenant, farm_id)
        parcelas = query_all(
            'AgriParcel', tenant,
            {'q': f'hasAgriFarm=="{farm_uri}";{ACTIVE_Q}'}
        )
        parcelas = parcelas if isinstance(parcelas, list) else []

        # 3. Fetch enclosures for all parcelas (via AgriCropDeclaration -> SigpacEnclosure)
        enclosures = _fetch_enclosures_for_parcelas(tenant, parcelas)

        # 4. Fetch treatments for all parcelas
        treatments = []
        for p in parcelas:
            p_id = p.get('id', '').split(':')[-1] if isinstance(p, dict) else ''
            if p_id:
                p_uri = _entity_uri('AgriParcel', tenant, p_id)
                trts = query_all(
                    'AgriPhytosanitary', tenant,
                    {'q': f'hasAgriParcel=="{p_uri}"'}
                )
                treatments.extend(trts if isinstance(trts, list) else [])

        # 5. Fetch fertilizations for all parcelas
        fertilizations = []
        for p in parcelas:
            p_id = p.get('id', '').split(':')[-1] if isinstance(p, dict) else ''
            if p_id:
                p_uri = _entity_uri('AgriParcel', tenant, p_id)
                ferts = query_all(
                    'AgriFertilize', tenant,
                    {'q': f'hasAgriParcel=="{p_uri}"'}
                )
                fertilizations.extend(ferts if isinstance(ferts, list) else [])

        # A withdrawn or unledgered record must never reach the document.
        siex_records.require_current(tenant, treatments, fertilizations)
        # A use of treated seed is not a treatment: it waits for SIEX `UsoSemillaTratada`.
        treatments, seed_uses = siex_records.without_seed_uses(tenant, treatments)
        # Only `valido` treatments with a complete, current legal copy go to SIEX.
        siex_records.require_submittable(tenant, treatments)

        # 6. Generate XML
        xml_str = serialize_explotacion_to_xml(
            farm, parcelas, enclosures, treatments, fertilizations,
            payload_type=payload_type,
            original_trace_id=trace_id,
            motivo_anulacion=motivo,
        )

        # 7. Validate if requested
        validation_result = None
        if do_validate:
            valid, err = validate_against_xsd(xml_str, payload_type)
            validation_result = {'valid': valid, 'error': err if not valid else None}

        return jsonify({
            'farm_id': farm_id,
            'tipo': payload_type,
            'parcelas': len(parcelas),
            'recintos': len(enclosures),
            'tratamientos': len(treatments),
            'usos_semilla_tratada_no_incluidos': len(seed_uses),
            'fertilizaciones': len(fertilizations),
            'xml': xml_str,
            'xsd_validation': validation_result,
        }), 200

    except SourceReadError:
        raise
    except siex_records.RecordError as e:
        return jsonify(e.body()), e.status
    except Exception as e:
        logger.error(f"Serialization error for farm {farm_id}: {e}", exc_info=True)
        return jsonify({'error': f'Error de serialización: {str(e)}'}), 500


# =========================================================================
# IUWS SUBMISSION ROUTES
# =========================================================================

def _iuws_submission_enabled() -> bool:
    return os.getenv('CUE_IUWS_SUBMIT_ENABLED', 'false').lower() in ('1', 'true', 'yes', 'on')


def _transition_or_log(submission_id, new_state, metadata=None):
    ok, msg = transition_state(submission_id, new_state, metadata)
    if not ok:
        logger.error("Submission state transition failed submission=%s to=%s: %s",
                     submission_id, new_state, msg)
    return ok


@cue_bp.route('/submit/<farm_id>', methods=['POST'])
@require_auth
def submit_to_iuws(farm_id):
    """
    Submit a complete explotacion to the IUWS endpoint.

    1. Fetches farm + parcels + enclosures + treatments + fertilizations
    2. Serializes to SIEX XML
    3. Validates against XSD
    4. Resolves IUWS URL from REGEPA province code
    5. Submits XML payload via mTLS
    6. Returns idTicket for status polling
    """
    if not _iuws_submission_enabled():
        # Fail-safe: no real submission to the administration until the official
        # IUWS contract is implemented and the switch is turned on deliberately.
        logger.warning("IUWS submission refused: disabled (farm_id=%s)", farm_id)
        return jsonify({'error': 'El envío a la administración está desactivado'}), 503

    tenant = get_current_tenant()
    data = request.json or {}
    payload_type = data.get('tipo', 'Alta')

    # 1. Fetch farm
    status, farm = get_entity('AgriFarm', tenant, farm_id)
    if status != 200:
        return jsonify({'error': f'Explotación no encontrada (status {status})'}), 404

    # 2. Resolve IUWS endpoint
    regepa = _get_ngsi_value(farm.get('regepa', ''))
    provincia = extract_province_from_regepa(regepa)
    if not provincia:
        return jsonify({'error': f'No se pudo extraer el código provincial del REGEPA: {regepa}'}), 400

    iuws_url = resolve_iuws_url(provincia)
    if not iuws_url:
        return jsonify({'error': f'No hay endpoint IUWS configurado para la provincia {provincia}'}), 400

    # 3. Fetch related entities
    farm_uri = _entity_uri('AgriFarm', tenant, farm_id)
    parcelas = query_all('AgriParcel', tenant, {'q': f'hasAgriFarm=="{farm_uri}";{ACTIVE_Q}'})
    parcelas = parcelas if isinstance(parcelas, list) else []

    enclosures = _fetch_enclosures_for_parcelas(tenant, parcelas)
    treatments, fertilizations = [], []
    for p in parcelas:
        p_id = p.get('id', '').split(':')[-1] if isinstance(p, dict) else ''
        if not p_id:
            continue
        p_uri = _entity_uri('AgriParcel', tenant, p_id)
        for etype, lst in [
            ('AgriPhytosanitary', treatments),
            ('AgriFertilize', fertilizations),
        ]:
            # The broker holds only current records (withdrawals live in PostgreSQL).
            items = query_all(etype, tenant, {'q': f'hasAgriParcel=="{p_uri}"'})
            lst.extend(items if isinstance(items, list) else [])

    # A withdrawn or unledgered record must never be sent.
    try:
        siex_records.require_current(tenant, treatments, fertilizations)
        # A use of treated seed is not a treatment: it waits for SIEX `UsoSemillaTratada`.
        treatments, seed_uses = siex_records.without_seed_uses(tenant, treatments)
        siex_records.require_submittable(tenant, treatments)
    except siex_records.RecordError as e:
        return jsonify(e.body()), e.status
    if seed_uses:
        logger.info('uses of treated seed left out of the submission',
                    extra={'tenant': tenant, 'farm': farm_id, 'n': len(seed_uses)})

    # 4. Serialize
    xml_str = serialize_explotacion_to_xml(
        farm, parcelas, enclosures, treatments, fertilizations,
        payload_type=payload_type,
        original_trace_id=data.get('trace_id'),
        motivo_anulacion=data.get('motivo'),
    )

    # 5. Validate
    valid, err = validate_against_xsd(xml_str, payload_type)
    if not valid:
        return jsonify({
            'error': 'El XML no supera la validación XSD',
            'xsd_error': err,
            'xml': xml_str[:1000],
        }), 422

    # 6. Extract NIF and CIF
    nif_urn = _get_ngsi_value(farm.get('ownedBy', ''))
    nif = str(nif_urn).split(':')[-1] if nif_urn else ''
    cif = _get_ngsi_value(farm.get('cifEntidadHabilitada', ''))

    if not nif:
        return jsonify({'error': 'La explotación no tiene NIF del titular (ownedBy)'}), 400

    # 7. Read the ephemeral PKCS#12 cert (Vía B) BEFORE recording anything: an
    # invalid certificate must not leave a submission row behind.
    cert_b64 = data.get('certificado')
    cert_password = data.get('contrasena')
    cert_pair = None
    if cert_b64 and cert_password:
        try:
            cert_pair = _extract_pkcs12_pem(cert_b64, cert_password)
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400

    # State machine: borrador -> validado now; firmado only once the signed
    # (mTLS) request is actually sent.
    submission_id = create_submission(
        tenant, farm_id, payload_type, provincia, iuws_url, xml_str, True
    )
    _transition_or_log(submission_id, 'validado')
    siex_records.link_submission(submission_id, treatments + fertilizations)

    # 8. Submit to IUWS
    try:
        if cert_pair:
            set_ephemeral_cert(*cert_pair)
        status, result = submit_cue(iuws_url, xml_str, nif, cif)
    except Exception:
        # The row must not stay at `validado` when the send itself blew up.
        logger.exception("IUWS submission raised submission=%s", submission_id)
        status, result = 502, {'error': 'Fallo de comunicación con la administración'}
    finally:
        # Always purge ephemeral cert after IUWS call, regardless of outcome
        purge_ephemeral_cert()
    _transition_or_log(submission_id, 'firmado')

    if status in (200, 201, 202):
        set_ticket(submission_id, result.get('idTicket'))
        _transition_or_log(submission_id, 'pendiente')
        return jsonify({
            'status': 'submitted',
            'idTicket': result.get('idTicket'),
            'iuws_url': iuws_url,
            'comunidad': provincia,
            'submission_id': submission_id,
        }), 200
    else:
        _transition_or_log(submission_id, 'rechazado_con_errores', result)
        return jsonify({
            'error': 'El envío a la administración falló',
            'iuws_status': status,
            'iuws_response': result,
            'submission_id': submission_id,
        }), 502


@cue_bp.route('/submission/<id_ticket>', methods=['GET'])
@require_auth
def check_submission(id_ticket):
    """
    Check the status of a submitted CUE transaction.

    Query params:
        provincia: 2-digit province code to resolve IUWS endpoint
    """
    tenant = get_current_tenant()
    provincia = request.args.get('provincia')
    if not provincia:
        return jsonify({'error': 'Se requiere el parámetro provincia (código de 2 dígitos)'}), 400

    # Verify tenant owns this ticket before querying IUWS
    conn = cur = None
    try:
        conn = get_pg_conn()
        cur = conn.cursor()
        cur.execute(
            "SELECT 1 FROM cue_estado_envio WHERE id_ticket = %s AND tenant_id = %s LIMIT 1",
            (id_ticket, tenant),
        )
        if not cur.fetchone():
            return jsonify({'error': 'Ticket de envío no encontrado'}), 404
    except Exception as e:
        logger.error(f"Error verifying ticket ownership for {id_ticket}: {e}")
        return jsonify({'error': 'Error al verificar el envío'}), 500
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

    iuws_url = resolve_iuws_url(provincia)
    if not iuws_url:
        return jsonify({'error': f'No hay endpoint IUWS para la provincia {provincia}'}), 400

    status, result = check_submission_status(iuws_url, id_ticket)

    if status == 200:
        estado = result.get('estado', 'unknown')
        if estado in ('Rechazado', 'rechazado', 'rejected'):
            error_codes = result.get('detail', {}).get('errores', [])
            translated = [translate_siex_error(e) for e in error_codes]
            result['errores_traducidos'] = translated
        return jsonify(result), 200
    else:
        return jsonify(result), status


@cue_bp.route('/rea/<farm_id>', methods=['GET'])
@require_auth
def download_rea_endpoint(farm_id):
    """
    Download REA data for a farm from the IUWS endpoint.

    Fetches farm data (parcels, SIGPAC enclosures, machinery) from
    the autonomous community system.
    """
    tenant = get_current_tenant()

    status, farm = get_entity('AgriFarm', tenant, farm_id)
    if status != 200:
        return jsonify({'error': f'Explotación no encontrada (status {status})'}), 404

    regepa = _get_ngsi_value(farm.get('regepa', ''))
    provincia = extract_province_from_regepa(regepa)
    if not provincia:
        return jsonify({'error': f'No se pudo extraer código provincial del REGEPA: {regepa}'}), 400

    iuws_url = resolve_iuws_url(provincia)
    if not iuws_url:
        return jsonify({'error': f'No hay endpoint IUWS para provincia {provincia}'}), 400

    nif_urn = _get_ngsi_value(farm.get('ownedBy', ''))
    nif = str(nif_urn).split(':')[-1] if nif_urn else ''
    cif = _get_ngsi_value(farm.get('cifEntidadHabilitada', ''))

    if not nif:
        return jsonify({'error': 'La explotación no tiene NIF del titular'}), 400

    status, result = download_rea(iuws_url, nif, cif)
    return jsonify(result), status


# =========================================================================
# SUBMISSION STATE MACHINE ROUTES
# =========================================================================

@cue_bp.route('/submissions', methods=['GET'])
@require_auth
def list_submissions_endpoint():
    """List submission history for current tenant."""
    tenant = get_current_tenant()
    farm_id = request.args.get('farm_id')
    estado = request.args.get('estado')
    submissions = list_submissions(tenant, farm_id, estado)
    return jsonify(submissions), 200


@cue_bp.route('/submissions/<int:submission_id>', methods=['GET'])
@require_auth
def get_submission_endpoint(submission_id):
    """Get a single submission by ID (scoped to current tenant)."""
    tenant = get_current_tenant()
    sub = get_submission(submission_id, tenant_id=tenant)
    if sub:
        return jsonify(sub), 200
    return jsonify({'error': 'Envio no encontrado'}), 404


@cue_bp.route('/submissions/<int:submission_id>/transition', methods=['POST'])
@require_auth
def transition_submission_endpoint(submission_id):
    """Manually transition a submission state (scoped to current tenant).

    PlatformAdmin only: the states after `pendiente` record the administration's
    answer, which a tenant user must never be able to set by hand.
    """
    if 'PlatformAdmin' not in (getattr(g, 'roles', []) or []):
        logger.warning("Manual submission transition refused user=%s submission=%s",
                       getattr(g, 'user_id', None), submission_id)
        return jsonify({'error': 'Acceso restringido a administración de la plataforma'}), 403
    tenant = get_current_tenant()
    data = request.json or {}
    new_state = data.get('estado')
    if not new_state:
        return jsonify({'error': 'Se requiere el campo estado'}), 400

    ok, msg = transition_state(submission_id, new_state, data.get('metadata'), tenant_id=tenant)
    if ok:
        return jsonify({'status': 'transitioned', 'message': msg}), 200
    return jsonify({'error': msg}), 422


# =========================================================================
# POLLING WORKER ENDPOINT
# =========================================================================

@cue_bp.route('/poll-iuws', methods=['POST'])
@require_auth
def trigger_iuws_polling():
    """
    Trigger a manual IUWS polling cycle.

    Restricted to internal service calls or PlatformAdmin because it polls
    pending submissions across all tenants.
    """
    is_internal = getattr(g, 'user_id', None) == 'internal-service'
    roles = getattr(g, 'roles', []) or []
    if not is_internal and 'PlatformAdmin' not in roles:
        return jsonify({'error': 'Acceso restringido a administración o servicio interno'}), 403

    tenant = get_current_tenant()
    logger.info(f"Manual IUWS polling triggered by {getattr(g, 'user_id', 'unknown')} (tenant={tenant})")
    summary = run_polling_cycle()
    return jsonify(summary), 200


# =========================================================================
# FIRMA (AutoFirma ephemeral cert flow)
# =========================================================================


def _extract_pkcs12_pem(cert_b64: str, password: str) -> tuple[str, str]:
    """Extract (cert_pem, key_pem) from a base64 PKCS#12 bundle strictly in memory.

    Uses cryptography.hazmat instead of spawning an openssl subprocess (avoids
    exposing the passphrase in /proc/<pid>/cmdline or writing .p12 temp files).
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs12

    try:
        cert_der = base64.b64decode(cert_b64, validate=True)
    except Exception as exc:
        raise ValueError('El certificado no esta codificado en base64 valido') from exc

    try:
        private_key, certificate, _additional = pkcs12.load_key_and_certificates(
            cert_der,
            password.encode('utf-8'),
        )
    except Exception as exc:
        raise ValueError('No se pudo leer el certificado. Verifique la contrasena.') from exc

    if private_key is None or certificate is None:
        raise ValueError('El archivo PKCS#12 no contiene certificado y clave privada validos.')

    cert_pem = certificate.public_bytes(serialization.Encoding.PEM).decode('utf-8')
    key_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode('utf-8')
    return cert_pem, key_pem


@cue_bp.route('/firma/<farm_id>', methods=['POST'])
@require_auth
def upload_firma_cert(farm_id):
    """
    Validate and load a PKCS#12 certificate in memory (legacy two-step endpoint;
    prefer sending certificado/contrasena atomically in POST /submit/<farm_id>).
    """
    data = request.json or {}
    cert_b64 = data.get('certificado')
    password = data.get('contrasena')

    if not cert_b64 or not password:
        return jsonify({'error': 'Se requiere certificado (base64) y contrasena'}), 400

    try:
        cert_pem, key_pem = _extract_pkcs12_pem(cert_b64, password)
        set_ephemeral_cert(cert_pem, key_pem)
        logger.info(f"Ephemeral certificate loaded in memory for farm {farm_id}")
        return jsonify({
            'status': 'loaded',
            'message': 'Certificado cargado en memoria. Se eliminara tras el envio.',
        }), 200
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception as e:
        logger.error(f"Error loading ephemeral cert for farm {farm_id}: {e}")
        purge_ephemeral_cert()
        return jsonify({'error': 'Error al procesar el certificado'}), 500


@cue_bp.route('/firma', methods=['DELETE'])
@require_auth
def purge_firma_cert():
    """Manually purge ephemeral certificate from RAM."""
    purge_ephemeral_cert()
    return jsonify({
        'status': 'purged',
        'message': 'Certificado eliminado de la memoria',
    }), 200


# =========================================================================
# CAMPAIGN NOTEBOOK (read-only consolidation: field-ops + FaST + core)
# =========================================================================

@cue_bp.route('/cuaderno/<int:campaign>', methods=['GET'])
@require_auth
def get_campaign_notebook(campaign):
    """Return the consolidated RD 1054/2022 + RD 1051/2022 campaign notebook."""
    if not (2000 <= campaign <= 2100):
        return jsonify({'error': 'La campaña debe estar entre 2000 y 2100'}), 400
    from .notebook_aggregator import build_campaign_notebook
    tenant = get_current_tenant()
    zvn = request.args.get('zvn', 'false').lower() in ('1', 'true', 'yes', 'on')
    notebook = build_campaign_notebook(tenant, campaign, vulnerable_zone=zvn)
    return jsonify(notebook), 200


@cue_bp.route('/cuaderno/<int:campaign>/export', methods=['GET'])
@require_auth
def export_campaign_notebook(campaign):
    """Export the consolidated campaign notebook as PDF, XLSX, or HTML."""
    if not (2000 <= campaign <= 2100):
        return jsonify({'error': 'La campaña debe estar entre 2000 y 2100'}), 400
    fmt = (request.args.get('format') or 'pdf').lower().strip()
    if fmt not in ('pdf', 'xlsx', 'html'):
        return jsonify({'error': 'Formato no soportado. Use pdf, xlsx o html'}), 400
    from .notebook_aggregator import build_campaign_notebook
    from .exporters import export_notebook_html, export_notebook_pdf, export_notebook_xlsx
    tenant = get_current_tenant()
    zvn = request.args.get('zvn', 'false').lower() in ('1', 'true', 'yes', 'on')
    notebook = build_campaign_notebook(tenant, campaign, vulnerable_zone=zvn)
    filename = f'cuaderno-cue-{campaign}.{fmt}'
    if fmt == 'html':
        return Response(
            export_notebook_html(notebook),
            mimetype='text/html; charset=utf-8',
            headers={'Content-Disposition': f'inline; filename="{filename}"'},
        )
    if fmt == 'xlsx':
        return Response(
            export_notebook_xlsx(notebook),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={'Content-Disposition': f'attachment; filename="{filename}"'},
        )
    return Response(
        export_notebook_pdf(notebook),
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


@app.errorhandler(SourceReadError)
def _orion_read_failed(exc):
    # A legal document (notebook, SIEX payload) is never produced from a partial read.
    logger.error("Aborting request: %s path=%s", exc, request.path)
    return jsonify({
        'error': 'No se pudieron leer los datos de la explotación; inténtelo más tarde',
        'tipo_entidad': exc.entity_type,
    }), 503


from .gestor_routes import gestor_bp
from .maestros_routes import maestros_bp
app.register_blueprint(gestor_bp)
app.register_blueprint(maestros_bp)

app.register_blueprint(cue_bp)


# ===========================================================================
# Entrypoint
# ===========================================================================

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
