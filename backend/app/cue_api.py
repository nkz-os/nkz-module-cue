#!/usr/bin/env python3
# =============================================================================
# CUE API — Cuaderno de Campo (SIEX Spain) — NGSI-LD CRUD + PostGIS Spatial
# =============================================================================
# Phase 1 backend-only. Orion-LD source of truth, PostGIS spatial cache.
# Flask + psycopg2 + Orion-LD client wrappers.

import functools
import re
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
    create_entity, get_entity, get_entity_by_uri, query_entities, update_entity, delete_entity,
    update_entity_by_uri, append_attrs_by_uri, delete_attr, has_null,
    ACTIVE_Q, OrionReadError, SourceReadError, query_all,
)
from .common.tenant_utils import normalize_tenant_id
from .entity_refs import RefError, read_ref, resolve_uri
from .orion_sync import process_notification
from .farm_routes import HolderStoreError, can_manage_farm, load_holders
from . import catalogo, direct_records, siex_records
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


# ===========================================================================
# Input checks and the two-step write shared by the parcel and declaration routes
# ===========================================================================

class InputError(ValueError):
    """A request the route refuses before any write; ``code`` is the client-facing error."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def _campaign_year(raw) -> int:
    """A campaign is a year: an integer (or its digits) between 2000 and 2100."""
    if isinstance(raw, bool):
        raise InputError('campaign_invalid')
    if isinstance(raw, str) and raw.strip().isdigit():
        raw = int(raw.strip())
    if not isinstance(raw, int) or not 2000 <= raw <= 2100:
        raise InputError('campaign_invalid')
    return raw


def _crop(raw) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise InputError('crop_required')
    return raw.strip()


def _refuse_nulls(body: dict, keys) -> None:
    """A null is not a value: refused before any write. The null shorthand string is refused wherever it
    appears in the body, for the same reason."""
    if any(k in body and body[k] is None for k in keys) or has_null([v for v in body.values() if v is not None]):
        raise InputError('null_value')


_SAFE_ID = re.compile(r'^[A-Za-z0-9_-]+$')  # a row id the module may give an entity (as orion_client checks)


def _geometry(node):
    """A GeoJSON geometry from a key-values value (the geometry itself) or a GeoProperty ``{"type", "value"}``."""
    if isinstance(node, dict) and node.get('type') == 'GeoProperty':
        return node.get('value')
    return node


def _taken_id(tenant: str, enclosure_id: str, attributes: dict) -> bool:
    """A create answered 409: whether the enclosure stored under ``enclosure_id`` is this one, sent again after
    its first answer was lost. The same one is active, under the same declaration and with the same SIGPAC
    reference; anything else is a conflict (False). When it is the same, what was sent last is what counts: an
    area or a shape changed since the lost answer is written now (the person saw it on screen), so "saved"
    never hides an older value. A broker that gives no answer: 503."""
    uri = _entity_uri('SigpacEnclosure', tenant, enclosure_id)
    status, stored = get_entity_by_uri(tenant, uri)
    if status != 200 or not isinstance(stored, dict):
        raise _BrokerError(503)
    if not (_plain(stored.get('isActive')) is not False
            and _plain(stored.get('hasAgriCropDeclaration')) == _plain(attributes.get('hasAgriCropDeclaration'))
            and _plain(stored.get('sigpacReference')) == _plain(attributes.get('sigpacReference'))):
        return False
    set_whole = {}
    if _geometry(stored.get('location')) != _geometry(attributes.get('location')):
        set_whole['location'] = attributes['location']
    sent_area = attributes.get('eligibleArea')
    if sent_area and _area_value(stored.get('eligibleArea')) != _area_value(sent_area):
        set_whole['eligibleArea'] = sent_area
    if set_whole:
        status, _ = append_attrs_by_uri(tenant, uri, set_whole)
        if status not in (200, 204):
            raise _BrokerError(503)
    if not sent_area and stored.get('eligibleArea') is not None:
        status, _ = delete_attr('SigpacEnclosure', tenant, enclosure_id, 'eligibleArea')
        if status not in (200, 204, 404):
            raise _BrokerError(503)
    return True


def _plain(node):
    """A key-values value or a normalized one (``{"type", "value"}`` / ``{"type", "object"}``), read the same way."""
    if isinstance(node, dict):
        return node.get('object', node.get('value'))
    return node


def _same_tenant(stored, session: str) -> bool:
    """A stored ``tenantId`` and the session's tenant, compared in the platform's canonical form: a platform
    entity may carry it with an underscore or in capitals (``Tenant_A`` is ``tenant-a``)."""
    if stored == session:
        return True
    try:
        return isinstance(stored, str) and normalize_tenant_id(stored) == normalize_tenant_id(session)
    except ValueError:
        return False


def _linked(entity_type: str, tenant: str, raw, missing: str) -> str:
    """The URN of a parent to link to, read first with the session's tenant (PND-1055).

    It must exist and be of that type (404 ``missing``), belong to the session's organisation (a ``tenantId``
    naming another one reads as not found; none, as on platform entities, is fine) and be active (409
    ``<parent>_inactive``; no ``isActive``, as on platform entities, is active). A broker that gives no
    answer is 503 ``broker_unavailable``, never "not found".
    """
    uri = resolve_uri(entity_type, tenant, raw)
    status, entity = read_ref(entity_type, tenant, uri)
    if status == 404:
        raise InputError(missing, 404)
    if status == 400:
        raise InputError('invalid_reference')
    if status != 200 or not isinstance(entity, dict):
        raise _BrokerError(503)
    owner = _plain(entity.get('tenantId'))
    if owner is not None and not _same_tenant(owner, tenant):
        logger.warning('parent refused: its tenantId names another organisation (type=%s)', entity_type)
        raise InputError(missing, 404)
    if _plain(entity.get('isActive')) is False:
        raise InputError(missing.replace('_not_found', '_inactive'), 409)
    return uri


def _linked_on_edit(child_type: str, tenant: str, child_id: str, rel: str,
                    parent_type: str, raw, missing: str) -> str:
    """The parent of an edit: checked only when it changes. Sending the parent the entity already has is no
    change, so an edit of another field never fails because that parent was withdrawn since."""
    uri = resolve_uri(parent_type, tenant, raw)
    status, child = get_entity_by_uri(tenant, resolve_uri(child_type, tenant, child_id))
    if status == 200 and isinstance(child, dict) and _plain(child.get(rel)) == uri:
        return uri
    if status not in (200, 404):
        raise _BrokerError(503)
    return _linked(parent_type, tenant, uri, missing)


# The eligible area: one key, ``superficie_admisible_ha``. ``superficie_elegible`` is accepted as its alias
# until the screens of tranche A are deployed (PND-1044); then the alias is removed.
_AREA_KEYS = ('superficie_admisible_ha', 'superficie_elegible')


def _eligible_area(body: dict, *, updating: bool):
    """The ``eligibleArea`` Property, or None when no area was given (nothing is written: no false zero).

    The person declares it; the module never fills it in. 0 or less, two different values, or a
    value that is not a number: 400. A null on an edit: 400 (not a value: refused before any write).
    """
    given = [body[k] for k in _AREA_KEYS if k in body]
    if len(given) == 2 and given[0] != given[1]:
        raise InputError('area_conflict')
    if not given:
        return None
    value = given[0]
    if value is None:
        if updating:
            raise InputError('null_value')
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value \
            or value in (float('inf'), float('-inf')) or value <= 0:
        raise InputError('area_invalid')
    return {"type": "Property", "value": float(value), "unitCode": "HAR"}


def _area_value(raw):
    """The area as a number from any stored shape: a bare number (key-values), a Property, or the old nested
    ``{"value": n, "unitCode": "HAR"}``. None when there is none or it is not positive (an old false zero)."""
    if isinstance(raw, dict):
        raw = raw.get('value')
        if isinstance(raw, dict):
            raw = raw.get('value')
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
        return None
    return float(raw)


class _BrokerError(Exception):
    def __init__(self, status: int):
        super().__init__(status)
        self.status = status


def _write_in_two_steps(tenant: str, uri: str, replace: dict, set_whole: dict):
    """PATCH the attributes the entity has, then POST the ones it may lack (they are created or replaced whole).

    Everything is validated before the first write. If the second write fails the answer is an
    error naming what the first one already saved; never a success. Returns None on success.
    """
    if has_null(replace) or has_null(set_whole):
        raise InputError('null_value')
    saved = []
    if replace:
        status, resp = update_entity_by_uri(tenant, uri, replace)
        if status not in (200, 204):  # 207 = some attribute was not written: an error, never a 2xx
            return jsonify({'error': resp or 'update_failed', 'saved': []}), (status if status >= 400 else 502)
        saved = sorted(replace)
    if set_whole:
        status, resp = append_attrs_by_uri(tenant, uri, set_whole)
        if status != 204:  # 207 = some attribute was not written
            return jsonify({'error': resp or 'update_failed', 'saved': saved}), (status if status >= 400 else 502)
    return None


# ===========================================================================
# AgriParcel routes
# ===========================================================================

@cue_bp.route('/explotaciones/<farm_id>/parcelas', methods=['GET'])
@require_auth
def list_parcelas_by_farm(farm_id):
    """Query AgriParcel by hasAgriFarm relationship + isActive. ``farm_id``: short id or the farm's URN."""
    tenant = get_current_tenant()
    farm_uri = resolve_uri('AgriFarm', tenant, farm_id)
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
    if not body or not isinstance(body, dict):
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400
    _refuse_nulls(body, ['nombre', 'area_ha', 'cultivo', 'estado', 'riego', 'explotacion_id'])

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
            _linked('AgriFarm', tenant, explotacion_id, 'farm_not_found'))

    status, resp = create_entity('AgriParcel', tenant, parcel_id, attributes)
    if status not in (201, 204):
        return jsonify({'error': resp}), status

    _, entity = get_entity('AgriParcel', tenant, parcel_id)
    return jsonify(entity), 201


@cue_bp.route('/parcelas/<parcel_id>', methods=['GET'])
@require_auth
def get_parcela(parcel_id):
    """Get single AgriParcel. ``parcel_id``: short id or the parcel's URN (platform parcels)."""
    tenant = get_current_tenant()
    status, data = read_ref('AgriParcel', tenant, resolve_uri('AgriParcel', tenant, parcel_id))
    if status != 200:
        return jsonify({'error': data}), status
    return jsonify(data)


_PARCEL_FIELDS = {
    'nombre': 'name',
    'area_ha': 'area',
    'cultivo': 'cropType',
    'estado': 'state',
    'riego': 'irrigation',
}


@cue_bp.route('/parcelas/<parcel_id>', methods=['PUT'])
@require_auth
def update_parcela(parcel_id):
    """Update AgriParcel fields; ``explotacion_id`` links the parcel to a farm (a platform parcel has no link yet)."""
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body or not isinstance(body, dict):
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400
    _refuse_nulls(body, [*_PARCEL_FIELDS, 'explotacion_id'])

    replace = {ld_key: _property(body[k]) for k, ld_key in _PARCEL_FIELDS.items() if k in body}
    set_whole = {}
    if 'explotacion_id' in body:
        set_whole['hasAgriFarm'] = _relationship(_linked_on_edit(
            'AgriParcel', tenant, parcel_id, 'hasAgriFarm', 'AgriFarm', body['explotacion_id'], 'farm_not_found'))
    if not replace and not set_whole:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    uri = resolve_uri('AgriParcel', tenant, parcel_id)
    status, _ = read_ref('AgriParcel', tenant, uri)
    if status != 200:
        return jsonify({'error': 'parcel_not_found' if status == 404 else 'broker_unavailable'}), status

    failed = _write_in_two_steps(tenant, uri, replace, set_whole)
    if failed:
        return failed
    _, entity = get_entity_by_uri(tenant, uri)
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
    """Query AgriCropDeclaration by hasAgriParcel relationship. ``parcel_id``: short id or the parcel's URN."""
    tenant = get_current_tenant()
    parcel_uri = resolve_uri('AgriParcel', tenant, parcel_id)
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
    if not body or not isinstance(body, dict):
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400

    _refuse_nulls(body, ['superficie_ha', 'parcela_id'])
    attributes = {
        'campaignYear': _property(_campaign_year(body.get('campanya'))),
        'declaredCrop': _property(_crop(body.get('cultivo'))),
        'tenantId': _property(tenant),
        'version': _property(1),
        'isActive': _property(True),
    }

    if 'superficie_ha' in body:
        attributes['declaredArea'] = _property(body['superficie_ha'])

    if 'parcela_id' in body:
        attributes['hasAgriParcel'] = _relationship(
            _linked('AgriParcel', tenant, body['parcela_id'], 'parcel_not_found'))

    decl_id = _generate_id()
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

    if not isinstance(body, dict):
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400
    _refuse_nulls(body, ['campanya', 'cultivo', 'superficie_ha', 'parcela_id'])

    replace = {}
    if 'campanya' in body:
        replace['campaignYear'] = _property(_campaign_year(body['campanya']))
    if 'cultivo' in body:
        replace['declaredCrop'] = _property(_crop(body['cultivo']))
    if 'superficie_ha' in body:
        replace['declaredArea'] = _property(body['superficie_ha'])
    set_whole = {}
    if 'parcela_id' in body:
        set_whole['hasAgriParcel'] = _relationship(_linked_on_edit(
            'AgriCropDeclaration', tenant, decl_id, 'hasAgriParcel', 'AgriParcel', body['parcela_id'],
            'parcel_not_found'))

    if not replace and not set_whole:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    uri = resolve_uri('AgriCropDeclaration', tenant, decl_id)  # a short id or the URN the list gives
    failed = _write_in_two_steps(tenant, uri, replace, set_whole)
    if failed:
        return failed

    _, entity = get_entity_by_uri(tenant, uri)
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

    # The original: it must be there and active (a withdrawn declaration is not carried to a new campaign).
    _linked('AgriCropDeclaration', tenant, decl_id, 'declaration_not_found')
    status, original = get_entity('AgriCropDeclaration', tenant, decl_id)
    if status != 200:
        raise _BrokerError(503)

    # Determine target campaign year
    nueva_campanya = data.get('campanya')
    if nueva_campanya is not None:
        nueva_campanya = _campaign_year(nueva_campanya)
    else:
        campanya_actual = original.get('campaignYear')
        if isinstance(campanya_actual, dict):
            campanya_actual = campanya_actual.get('value')
        try:
            nueva_campanya = _campaign_year(_campaign_year(campanya_actual) + 1)
        except InputError:
            raise InputError('campaign_required') from None
    # A copy is a declaration like any other: it needs its crop.
    crop = original.get('declaredCrop')
    _crop(crop.get('value') if isinstance(crop, dict) else crop)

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
    parcel_rel = _plain(original.get('hasAgriParcel'))
    if parcel_rel:
        attributes['hasAgriParcel'] = _relationship(
            _linked('AgriParcel', tenant, parcel_rel, 'parcel_not_found'))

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
# SigpacEnclosure routes (geometry lives in Orion-LD, as ``location``)
# ===========================================================================


def _with_geometria(entity: dict) -> dict:
    """The enclosure as the screen reads it: ``geometria`` is its Orion ``location``, and
    ``superficie_admisible_ha`` its ``eligibleArea`` as a number (None when there is none).

    Derived on every read, never stored. An entity without a GeoJSON ``location``
    gets ``geometria = None``, which the screen already treats as "no geometry".
    """
    location = entity.get('location') if isinstance(entity, dict) else None
    valid = isinstance(location, dict) and location.get('type') and location.get('coordinates')
    # The screen reads the area under one key whatever shape was stored.
    area = _area_value(entity.get('eligibleArea')) if isinstance(entity, dict) else None
    return {**entity, 'geometria': location if valid else None, 'superficie_admisible_ha': area}

@cue_bp.route('/declaraciones/<decl_id>/recintos', methods=['GET'])
@require_auth
def list_recintos_by_declaracion(decl_id):
    """
    Query Orion-LD SigpacEnclosure by hasAgriCropDeclaration relationship.

    Each enclosure carries ``geometria``, derived from its Orion ``location`` (see
    _with_geometria); the same shape as GET /recintos/<id>.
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

    return jsonify([_with_geometria(e) for e in (data or [])])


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

    # Each declaration is read once, before any write: one that is missing, of another organisation or withdrawn
    # fails its rows; a broker that gives no answer fails the whole batch (503) with nothing written.
    parents = {}
    for row in recintos:
        ref = row.get('declaracion_id') if isinstance(row, dict) else None
        if ref and isinstance(ref, str) and ref not in parents:
            try:
                parents[ref] = (_linked('AgriCropDeclaration', tenant, ref, 'declaration_not_found'), None)
            except (InputError, RefError) as exc:
                parents[ref] = (None, exc.code)

    lost = False
    for i, recinto_data in enumerate(recintos):
        if not isinstance(recinto_data, dict):
            errors.append({'index': i, 'error': 'invalid_row'})
            continue
        try:
            _refuse_nulls(recinto_data, ['referencia_sigpac', 'declaracion_id', 'id'])
        except InputError as exc:
            errors.append({'index': i, 'error': exc.code})
            continue
        row_id, row_decl = recinto_data.get('id'), recinto_data.get('declaracion_id')
        if (row_id and not (isinstance(row_id, str) and _SAFE_ID.match(row_id))) \
                or (row_decl and not isinstance(row_decl, str)):
            errors.append({'index': i, 'error': 'invalid_reference'})
            continue
        recinto_id = row_id or _generate_id()
        geo = recinto_data.get('geometria', {})

        valid, err = _validate_polygon(geo)
        if not valid:
            errors.append({'index': i, 'error': f'Geometría inválida: {err}'})
            continue

        try:
            area = _eligible_area(recinto_data, updating=False)
        except InputError as exc:
            errors.append({'index': i, 'error': exc.code})
            continue

        attributes = {
            "sigpacReference": _property(recinto_data.get('referencia_sigpac', '')),
            "location": _geo_property(geo),
            "tenantId": _property(tenant),
            "version": _property(1),
            "isActive": _property(True),
        }

        if area:
            attributes["eligibleArea"] = area

        decl_id = recinto_data.get('declaracion_id')
        if decl_id:
            decl_uri, refused = parents.get(decl_id, (None, 'invalid_reference'))
            if refused:
                errors.append({'index': i, 'error': refused})
                continue
            attributes['hasAgriCropDeclaration'] = _relationship(decl_uri)

        if lost:
            # The broker went away on an earlier row: the rest are not tried (each could hang for its timeout).
            errors.append({'index': i, 'id': recinto_id, 'error': 'broker_unavailable'})
            continue
        status, result = create_entity('SigpacEnclosure', tenant, recinto_id, attributes)
        if status in (200, 201):
            results.append({'index': i, 'id': recinto_id, 'status': 'created'})
        elif status >= 500:
            lost = True
            # The broker went away during the writes. The rows in ``results`` are saved; this one is not known (a
            # timeout may have saved it): sending it again with the same ``id`` finds it ``already_saved``.
            errors.append({'index': i, 'id': recinto_id, 'error': 'broker_unavailable'})
        elif status == 409:
            # The id is taken. The same enclosure (a retry whose first answer was lost) counts as saved.
            try:
                same = _taken_id(tenant, recinto_id, attributes)
            except _BrokerError:
                lost = True
                errors.append({'index': i, 'id': recinto_id, 'error': 'broker_unavailable'})
                continue
            if same:
                results.append({'index': i, 'id': recinto_id, 'status': 'already_saved'})
            else:
                errors.append({'index': i, 'id': recinto_id, 'error': 'id_conflict'})
        else:
            errors.append({'index': i, 'id': recinto_id, 'error': str(result)})

    unavailable = any(e['error'] == 'broker_unavailable' for e in errors)
    return jsonify({
        'total': len(recintos),
        'created': len(results),
        'errors': len(errors),
        'results': results,
        'error_details': errors if errors else None,
    }), 201 if results else (503 if unavailable else 400)


@cue_bp.route('/recintos', methods=['POST'])
@require_auth
def create_recinto():
    """
    Create SigpacEnclosure entity with GeoJSON Polygon in location.
    The geometry lives only in Orion-LD; reads derive ``geometria`` from it.
    """
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body or not isinstance(body, dict):
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400
    _refuse_nulls(body, ['referencia_sigpac', 'declaracion_id', 'id'])
    # The screen gives each enclosure its id when it is picked, so that sending it again never saves it twice.
    given_id = body.get('id')
    if given_id is not None and not (isinstance(given_id, str) and _SAFE_ID.match(given_id)):
        raise InputError('invalid_reference')

    location = body.get('location') or body.get('geometria')
    if not location:
        return jsonify({'error': 'Se requiere location o geometria (GeoJSON Polygon)'}), 400

    if not isinstance(location, dict):
        return jsonify({'error': 'location debe ser un objeto GeoJSON'}), 400

    valid, err = _validate_polygon(location)
    if not valid:
        return jsonify({'error': f'Geometría inválida: {err}'}), 400

    area = _eligible_area(body, updating=False)
    enclosure_id = given_id or _generate_id()
    attributes = {
        'sigpacReference': _property(body.get('referencia_sigpac', '')),
        'location': _geo_property(location),
        'tenantId': _property(tenant),
        'version': _property(1),
        'isActive': _property(True),
    }

    if area:
        attributes['eligibleArea'] = area

    declaracion_id = body.get('declaracion_id')
    if declaracion_id:
        attributes['hasAgriCropDeclaration'] = _relationship(
            _linked('AgriCropDeclaration', tenant, declaracion_id, 'declaration_not_found'))

    status, resp = create_entity('SigpacEnclosure', tenant, enclosure_id, attributes)
    created = status in (201, 204)
    if status == 409 and given_id:
        if not _taken_id(tenant, enclosure_id, attributes):
            return jsonify({'error': 'id_conflict'}), 409
    elif not created:
        if status >= 500:
            return jsonify({'error': 'broker_unavailable'}), 503
        return jsonify({'error': resp}), status

    _, entity = get_entity('SigpacEnclosure', tenant, enclosure_id)
    # 200: it was already saved (a save sent again after its first answer was lost).
    return jsonify(_with_geometria(entity)), 201 if created else 200


@cue_bp.route('/recintos/<enclosure_id>', methods=['GET'])
@require_auth
def get_recinto(enclosure_id):
    """
    Get a SigpacEnclosure from Orion-LD, with ``geometria`` derived from its
    ``location`` (see _with_geometria); the same shape as one element of the list.
    """
    tenant = get_current_tenant()
    status, entity = get_entity('SigpacEnclosure', tenant, enclosure_id)
    if status != 200:
        return jsonify({'error': entity}), status
    return jsonify(_with_geometria(entity))


@cue_bp.route('/recintos/<enclosure_id>', methods=['PUT'])
@require_auth
def update_recinto(enclosure_id):
    """Update SigpacEnclosure fields. Validates Polygon if geometria provided.

    The area may be missing on the entity (none was declared): it is set whole (POST /attrs), the
    rest replaced (PATCH /attrs); everything is checked before the first write.
    """
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not body or not isinstance(body, dict):
        return jsonify({'error': 'El cuerpo de la solicitud es obligatorio'}), 400
    _refuse_nulls(body, ['referencia_sigpac', 'declaracion_id'])

    replace = {}

    if 'referencia_sigpac' in body:
        replace['sigpacReference'] = _property(body['referencia_sigpac'])

    location = body.get('location') or body.get('geometria')
    if location is not None:
        if not isinstance(location, dict):
            return jsonify({'error': 'location debe ser un objeto GeoJSON'}), 400
        valid, err = _validate_polygon(location)
        if not valid:
            return jsonify({'error': f'Geometría inválida: {err}'}), 400
        replace['location'] = _geo_property(location)

    set_whole = {}
    if 'declaracion_id' in body:
        # Set whole (POST /attrs): an enclosure saved without a declaration has no link to replace.
        set_whole['hasAgriCropDeclaration'] = _relationship(_linked_on_edit(
            'SigpacEnclosure', tenant, enclosure_id, 'hasAgriCropDeclaration', 'AgriCropDeclaration',
            body['declaracion_id'], 'declaration_not_found'))

    area = _eligible_area(body, updating=True)
    if area:
        set_whole['eligibleArea'] = area

    if not replace and not set_whole:
        return jsonify({'error': 'No hay campos para actualizar'}), 400

    uri = resolve_uri('SigpacEnclosure', tenant, enclosure_id)  # a short id or the URN the list gives
    failed = _write_in_two_steps(tenant, uri, replace, set_whole)
    if failed:
        return failed

    _, entity = get_entity_by_uri(tenant, uri)
    return jsonify(_with_geometria(entity))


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


def _direct_response(fn, *args):
    """A record made in cue reads the broker (facility, farm, crop): unreadable = 503, nothing written."""
    try:
        return _record_response(fn, *args)
    except SourceReadError as e:
        logger.error('direct record: broker unreadable', extra={'entity_type': e.entity_type, 'error': str(e)})
        return jsonify({'error': 'broker_unavailable'}), 503


@cue_bp.route('/registros-directos', methods=['POST'])
@require_auth
def create_registro_directo():
    """Record a treatment of seed or of a closed space, made in cue (no field operation; PND-747/748).

    Only an adviser or an administrator of the tenant, as for registering a record directly (PND-732);
    field operations never calls it."""
    if not _is_record_manager():
        return jsonify({'error': 'record_manager_required'}), 403
    return _direct_response(direct_records.register_direct, get_current_tenant(),
                            request.get_json(silent=True), g.user_id)


@cue_bp.route('/registros-directos/<registro_id>/completar', methods=['POST'])
@require_auth
def complete_registro_directo(registro_id):
    """Fill what a record made in cue lacks (applicator, pest, equipment) or state its efficacy."""
    if not _is_record_manager():
        return jsonify({'error': 'record_manager_required'}), 403
    return _direct_response(direct_records.complete_direct, get_current_tenant(), registro_id,
                            request.get_json(silent=True), g.user_id)


@cue_bp.route('/registros-directos/opciones', methods=['GET'])
@require_auth
def registro_directo_opciones():
    """Facilities, farms and catalogue crops of the tenant, and the units, for the form."""
    return _direct_response(direct_records.options, get_current_tenant())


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


@cue_bp.route('/catalogo/compacto', methods=['GET'])
@require_auth
def compact_catalogue():
    """The whole phytosanitary catalogue, compact, to search it on the device. ?version= the one it has:
    ``sin_cambios`` when it is still this one (the gateway passes no conditional headers)."""
    try:
        return jsonify(catalogo.compact((request.args.get('version') or '').strip() or None)), 200
    except catalogo.CatalogueEmpty:
        return jsonify({'error': 'catalogo_vacio'}), 503
    except Exception:
        logger.exception('phytosanitary catalogue unreadable')
        return jsonify({'error': 'catalogo_no_disponible'}), 503


@cue_bp.route('/catalogo/cobertura', methods=['GET'])
@require_auth
def catalogue_crop_coverage():
    """Registry numbers authorised for a crop, by the rules of the verdict. ?cultivo_eppo= and/or ?cultivo= (name)."""
    eppo, name = (request.args.get(k) or '' for k in ('cultivo_eppo', 'cultivo'))
    if not (eppo.strip() or name.strip()):
        return jsonify({'error': 'cultivo_required'}), 400
    try:
        return jsonify(catalogo.crop_coverage(cultivo=name, cultivo_eppo=eppo)), 200
    except catalogo.CatalogueEmpty:
        return jsonify({'error': 'catalogo_vacio'}), 503
    except Exception:
        logger.exception('phytosanitary catalogue unreadable')
        return jsonify({'error': 'catalogo_no_disponible'}), 503


@cue_bp.route('/catalogo/usados', methods=['GET'])
@require_auth
def used_products():
    """Products of the tenant's own records, the latest first. Tenant data: never open to service calls."""
    try:
        return jsonify({'productos': siex_records.used_products(get_current_tenant(), date.today())}), 200
    except psycopg2.Error:
        logger.exception('SIEX record ledger unavailable')
        return jsonify({'error': 'ledger_unavailable'}), 503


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

# An id the broker returned: any AgriParcel URN whose characters are safe inside a ``q`` string and a path.
_LISTED_PARCEL_RE = re.compile(r'^urn:ngsi-ld:AgriParcel:[A-Za-z0-9_.:\-]+$')


def _listed_parcel_uri(parcel) -> str:
    """The URN of a parcel the broker listed, as stored. A legal document must not lose a parcel's records
    in silence: an id that cannot be queried safely raises, and the document is not built."""
    pid = parcel.get('id') if isinstance(parcel, dict) else None
    if not isinstance(pid, str) or not _LISTED_PARCEL_RE.fullmatch(pid):
        raise ValueError('a listed parcel has an id that cannot be queried')
    return pid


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

def _farm_manager_only(view):
    """The SIEX routes carry the holder's NIF (PND-773): only those who may read the holder reach them."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if not can_manage_farm():
            return jsonify({'error': 'farm_manager_required'}), 403
        return view(*args, **kwargs)
    return wrapper


@cue_bp.route('/serialize/<farm_id>', methods=['GET'])
@require_auth
@_farm_manager_only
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
    # A short id of the notebook's farms, or the full URN of a platform farm (RefError -> 400).
    farm_uri = resolve_uri('AgriFarm', tenant, farm_id)

    try:
        # 1. Fetch farm from Orion-LD
        status, farm = read_ref('AgriFarm', tenant, farm_uri)
        if status != 200:
            return jsonify({'error': f'Explotación no encontrada (status {status})'}), 404

        # 2. Fetch parcelas for this farm
        parcelas = query_all(
            'AgriParcel', tenant,
            {'q': f'hasAgriFarm=="{farm_uri}";{ACTIVE_Q}'}
        )
        parcelas = parcelas if isinstance(parcelas, list) else []

        # 3. Fetch enclosures for all parcelas (via AgriCropDeclaration -> SigpacEnclosure)
        enclosures = _fetch_enclosures_for_parcelas(tenant, parcelas)

        # 4. Fetch treatments for all parcelas: each parcel by its own id, whatever its shape
        # (a platform parcel is not ``<tenant>:<id>``).
        parcel_uris = [_listed_parcel_uri(p) for p in parcelas]
        treatments = []
        for p_uri in parcel_uris:
            trts = query_all(
                'AgriPhytosanitary', tenant,
                {'q': f'hasAgriParcel=="{p_uri}"'}
            )
            treatments.extend(trts if isinstance(trts, list) else [])

        # 5. Fetch fertilizations for all parcelas
        fertilizations = []
        for p_uri in parcel_uris:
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
        try:
            nif_titular = _holder_nif(tenant, farm, farm_uri)
        except HolderStoreError:
            return jsonify({'error': 'holder_store_unavailable'}), 503
        xml_str = serialize_explotacion_to_xml(
            farm, parcelas, enclosures, treatments, fertilizations,
            payload_type=payload_type,
            original_trace_id=trace_id,
            motivo_anulacion=motivo,
            nif_titular=nif_titular,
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
        # Only the exception type: its text may quote a value of the XML, holder NIF included.
        logger.error("Serialization error for farm %s: %s", farm_id, type(e).__name__)
        return jsonify({'error': 'serialization_failed'}), 500


# =========================================================================
# IUWS SUBMISSION ROUTES
# =========================================================================

def _holder_nif(tenant: str, farm: dict, farm_uri: str) -> str:
    """The holder's NIF for the SIEX header (PND-773); HolderStoreError when the holder table cannot be read."""
    urn = farm.get('id') or farm_uri
    return (load_holders(tenant, [urn]).get(urn) or {}).get('nif') or ''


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
@_farm_manager_only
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
    try:
        nif_titular = _holder_nif(tenant, farm, farm_uri)
    except HolderStoreError:
        return jsonify({'error': 'holder_store_unavailable'}), 503
    xml_str = serialize_explotacion_to_xml(
        farm, parcelas, enclosures, treatments, fertilizations,
        payload_type=payload_type,
        original_trace_id=data.get('trace_id'),
        motivo_anulacion=data.get('motivo'),
        nif_titular=nif_titular,
    )

    # 5. Validate
    valid, err = validate_against_xsd(xml_str, payload_type)
    if not valid:
        return jsonify({
            'error': 'El XML no supera la validación XSD',
            'xsd_error': err,
        }), 422

    # 6. Extract NIF and CIF
    nif = nif_titular
    cif = _get_ngsi_value(farm.get('cifEntidadHabilitada', ''))

    if not nif:
        return jsonify({'error': 'titular_sin_nif'}), 400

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
@_farm_manager_only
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

    try:
        nif = _holder_nif(tenant, farm, _entity_uri('AgriFarm', tenant, farm_id))
    except HolderStoreError:
        return jsonify({'error': 'holder_store_unavailable'}), 503
    cif = _get_ngsi_value(farm.get('cifEntidadHabilitada', ''))

    if not nif:
        return jsonify({'error': 'titular_sin_nif'}), 400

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


@app.errorhandler(RefError)
@app.errorhandler(InputError)
def _bad_request(exc):
    # Refused before any write: a reference or value the route cannot use, or an entity to link that is not there.
    return jsonify({'error': exc.code}), getattr(exc, 'status', 400)


@app.errorhandler(_BrokerError)
def _broker_failed(exc):
    return jsonify({'error': 'broker_unavailable'}), exc.status if exc.status >= 500 else 502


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
from .farm_routes import farm_bp
app.register_blueprint(gestor_bp)
app.register_blueprint(maestros_bp)
app.register_blueprint(farm_bp)

app.register_blueprint(cue_bp)


# ===========================================================================
# Entrypoint
# ===========================================================================

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
