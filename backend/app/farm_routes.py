"""The farm and its holder (PND-773): block 1 of the campaign notebook and the SIEX header.

The farm is the official SDM ``AgriFarm`` in the broker (name, address, location) plus the platform terms
``regepa`` (the farm's registry code: REA, which absorbed REGEPA) and ``cifEntidadHabilitada``. The holder is
personal data: it lives in CUE's table ``cue_titular_explotacion`` (``holder.py``), never in the broker.

One farm per tenant (owner, 13-12): a second one is refused; cooperatives and advisers reach several farms as
gestores of several tenants. The table and the reads still allow several.

Who may write the farm and read its holder: the tenant's administrators and technical advisers, and a gestor
with a current authorisation over the tenant (the middleware has checked it). Any other user of the tenant sees
the farm's name, address and registry code, never the holder.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import psycopg2
import psycopg2.extras
from flask import Blueprint, g, jsonify, request

from .auth_middleware import get_current_tenant, require_auth
from .common.db import get_postgres_url
from .holder import clean_holder, holders_of, upsert_holder
from .entity_refs import RefError, read_ref, resolve_uri
from .orion_client import (
    ACTIVE_Q, NULL_SENTINEL, _entity_uri, _geo_property, _property, append_attrs, append_attrs_by_uri, create_entity,
    get_entity, get_entity_by_uri, query_entities,
    update_entity,
)

logger = logging.getLogger(__name__)

farm_bp = Blueprint('cue_farms', __name__, url_prefix='/api/modules/cue')

FARM_MANAGER_ROLES = frozenset({'TechnicalConsultant', 'TenantAdmin', 'PlatformAdmin'})
_TEXT = {'nombre': 'name', 'descripcion': 'description', 'regepa': 'regepa',
         'cif_entidad_habilitada': 'cifEntidadHabilitada'}
_ADDRESS = {'calle': 'streetAddress', 'cp': 'postalCode', 'municipio': 'addressLocality', 'provincia': 'addressRegion'}
_MAX_TEXT = 255


class HolderStoreError(RuntimeError):
    """The holder table could not be read or written: the caller answers 503, never a partial farm."""


def can_manage_farm() -> bool:
    if getattr(g, 'gestor_target_tenant', None):
        return True  # the middleware let the gestor through only with a current authorisation
    return bool(FARM_MANAGER_ROLES & set(getattr(g, 'roles', []) or []))


def _conn():
    conn = psycopg2.connect(get_postgres_url())
    conn.cursor_factory = psycopg2.extras.RealDictCursor
    return conn


def load_holders(tenant_id: str, farm_ids: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """The holders of the tenant's farms by farm id; HolderStoreError when the table cannot be read."""
    conn = None
    try:
        conn = _conn()
        with conn.cursor() as cur:
            return holders_of(cur, tenant_id, farm_ids)
    except psycopg2.Error as exc:
        # Never the exception text: an integrity or data error can carry the row's values.
        logger.error('holder read failed tenant=%s error=%s', tenant_id, type(exc).__name__)
        raise HolderStoreError('holder_store_unavailable') from None
    finally:
        if conn is not None:
            conn.close()


def _val(node: Any) -> Any:
    if isinstance(node, dict) and 'value' in node:
        return node['value']
    if isinstance(node, dict) and 'object' in node:
        return node['object']
    return node


def _farm_ref(tenant: str, raw: str) -> str:
    """The farm's URN: a short id of the notebook's farms, or the full URN of any farm of the tenant (the
    platform's wizard writes ``urn:ngsi-ld:AgriFarm:current:<n>``). RefError when it is neither."""
    return resolve_uri('AgriFarm', tenant, raw)


def _platform_farm(tenant: str, raw: str) -> bool:
    """A farm the notebook did not create: its URN is not of the notebook's shape."""
    s = str(raw or '').strip()
    if not s.startswith('urn:'):
        return False
    try:
        return _entity_uri('AgriFarm', tenant, s.split(':')[-1]) != s
    except ValueError:
        return True


def _short_id(raw: str) -> str:
    """The farm id in a path: a short id, or a URN of this tenant's farms (the list returns URNs)."""
    s = str(raw or '').strip()
    if s.startswith('urn:ngsi-ld:AgriFarm:'):
        s = s.split(':')[-1]
    return s


def _coordinates(raw: Any) -> List[float]:
    """[lon, lat] from a list, a GeoJSON Point or {lng, lat}; ValueError otherwise."""
    if isinstance(raw, dict):
        raw = raw.get('coordinates') if raw.get('type') == 'Point' else [raw.get('lng'), raw.get('lat')]
    try:
        lon, lat = (float(v) for v in raw)
    except (TypeError, ValueError):
        raise ValueError('coordenadas_invalidas') from None
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError('coordenadas_invalidas')
    return [lon, lat]


def _farm_attributes(body: dict, creating: bool) -> Dict[str, Any]:
    """The broker attributes a request sets; ValueError names the field, never its value."""
    if 'nif' in body:
        raise ValueError('nif_va_en_titular')  # the holder's NIF is personal data, sent inside ``titular``
    attrs: Dict[str, Any] = {}
    for key, term in _TEXT.items():
        if key in body:
            text = str(body.get(key) or '').strip()
            if len(text) > _MAX_TEXT:
                raise ValueError(f'{key}_demasiado_largo')
            if '\x00' in text or text.lower() == NULL_SENTINEL:  # not a value: refused before any write
                raise ValueError(f'{key}_invalido')
            attrs[term] = _property(text)
    if creating and not str(body.get('nombre') or '').strip():
        raise ValueError('nombre_obligatorio')
    if any(key in body for key in _ADDRESS):
        address = {'addressCountry': 'ES'}
        for key, term in _ADDRESS.items():
            text = str(body.get(key) or '').strip()
            if len(text) > _MAX_TEXT:
                raise ValueError(f'{key}_demasiado_largo')
            if '\x00' in text or text.lower() == NULL_SENTINEL:  # not a value: refused before any write
                raise ValueError(f'{key}_invalido')
            if text:
                address[term] = text
        attrs['address'] = _property(address)
    if body.get('coordenadas'):
        attrs['location'] = _geo_property({'type': 'Point', 'coordinates': _coordinates(body['coordenadas'])})
    return attrs


def farm_view(entity: dict, holder: Optional[dict], with_holder: bool) -> Dict[str, Any]:
    """The farm as the screen reads and writes it (the same keys as the request)."""
    address = _val(entity.get('address')) or {}
    address = address if isinstance(address, dict) else {}
    location = _val(entity.get('location')) or {}
    coords = location.get('coordinates') if isinstance(location, dict) else None
    view = {
        'id': entity.get('id', ''),
        'nombre': _val(entity.get('name')) or '',
        'descripcion': _val(entity.get('description')) or '',
        'calle': address.get('streetAddress') or '',
        'cp': address.get('postalCode') or '',
        'municipio': address.get('addressLocality') or '',
        'provincia': address.get('addressRegion') or '',
        'coordenadas': coords if isinstance(coords, list) and len(coords) == 2 else None,
        'regepa': _val(entity.get('regepa')) or '',
        'cif_entidad_habilitada': _val(entity.get('cifEntidadHabilitada')) or '',
        'isActive': _val(entity.get('isActive')) is not False,
    }
    if with_holder:
        view['titular'] = holder
    return view


def _no_tenant_yet(status: int, body: Any) -> bool:
    # The broker answers 404 NonExistingTenant until a tenant's first entity: that tenant has no farm.
    return status == 404 and isinstance(body, dict) and str(body.get('type', '')).endswith('/NonExistingTenant')


def _active_farms(tenant: str) -> Optional[List[dict]]:
    status, data = query_entities('AgriFarm', tenant, {'q': ACTIVE_Q})
    if _no_tenant_yet(status, data):
        return []
    return data if status == 200 and isinstance(data, list) else None


def _forbidden():
    return jsonify({'error': 'farm_manager_required'}), 403


@farm_bp.route('/explotaciones', methods=['GET'])
@require_auth
def list_farms():
    tenant = get_current_tenant()
    params = {} if request.args.get('incluir_inactivos', 'false').lower() == 'true' else {'q': ACTIVE_Q}
    status, data = query_entities('AgriFarm', tenant, params)
    if _no_tenant_yet(status, data):
        return jsonify([])
    if status != 200 or not isinstance(data, list):
        return jsonify({'error': 'broker_unavailable'}), 503
    manager = can_manage_farm()
    try:
        holders = load_holders(tenant, [f.get('id') for f in data]) if manager and data else {}
    except HolderStoreError:
        return jsonify({'error': 'holder_store_unavailable'}), 503
    nombre = (request.args.get('nombre') or '').strip().lower()
    municipio = (request.args.get('municipio') or '').strip().lower()
    out = [farm_view(f, holders.get(f.get('id')), manager) for f in data if isinstance(f, dict)]
    out = [v for v in out if (not nombre or nombre in v['nombre'].lower())
           and (not municipio or municipio == v['municipio'].lower())]
    return jsonify(out)


@farm_bp.route('/explotaciones/<farm_id>', methods=['GET'])
@require_auth
def get_farm(farm_id):
    tenant = get_current_tenant()
    try:
        status, entity = read_ref('AgriFarm', tenant, _farm_ref(tenant, farm_id))
    except RefError:
        return jsonify({'error': 'id_invalido'}), 400
    if status != 200:
        return jsonify({'error': 'not_found' if status == 404 else 'broker_unavailable'}), status
    manager = can_manage_farm()
    try:
        holder = load_holders(tenant, [entity.get('id')]).get(entity.get('id')) if manager else None
    except HolderStoreError:
        return jsonify({'error': 'holder_store_unavailable'}), 503
    return jsonify(farm_view(entity, holder, manager))


def _save(tenant: str, farm_urn: str, holder: Optional[dict], write_broker) -> Any:
    """Holder and farm in one save: the holder row waits uncommitted for the broker; a failed broker write rolls
    it back, so a retry converges."""
    conn = None
    try:
        if holder is not None:
            conn = _conn()
            with conn.cursor() as cur:
                upsert_holder(cur, tenant, farm_urn, holder)
        status = write_broker()
        if status not in (200, 201, 204, 207):
            if conn is not None:
                conn.rollback()
            return jsonify({'error': 'broker_write_failed'}), 502 if status >= 500 else status
        if conn is not None:
            conn.commit()
        return None
    except psycopg2.Error as exc:
        if conn is not None:
            conn.rollback()
        logger.error('holder write failed tenant=%s error=%s', tenant, type(exc).__name__)
        return jsonify({'error': 'holder_store_unavailable'}), 503
    finally:
        if conn is not None:
            conn.close()


@farm_bp.route('/explotaciones', methods=['POST'])
@require_auth
def create_farm():
    if not can_manage_farm():
        return _forbidden()
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({'error': 'cuerpo_obligatorio'}), 400
    try:
        attrs = _farm_attributes(body, creating=True)
        holder = clean_holder(body['titular']) if body.get('titular') else None
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 422
    active = _active_farms(tenant)
    if active is None:
        return jsonify({'error': 'broker_unavailable'}), 503
    if active:
        return jsonify({'error': 'explotacion_existente', 'id': active[0].get('id')}), 409
    farm_id = os.urandom(8).hex()
    farm_urn = _entity_uri('AgriFarm', tenant, farm_id)
    attrs.update({'isActive': _property(True), 'tenantId': _property(tenant)})
    failed = _save(tenant, farm_urn, holder, lambda: create_entity('AgriFarm', tenant, farm_id, attrs)[0])
    if failed:
        return failed
    status, entity = get_entity('AgriFarm', tenant, farm_id)
    return jsonify(farm_view(entity if status == 200 else {'id': farm_urn}, holder, True)), 201


@farm_bp.route('/explotaciones/<farm_id>', methods=['PUT'])
@require_auth
def update_farm(farm_id):
    if not can_manage_farm():
        return _forbidden()
    tenant = get_current_tenant()
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({'error': 'cuerpo_obligatorio'}), 400
    try:
        farm_urn = _farm_ref(tenant, farm_id)
    except RefError:
        return jsonify({'error': 'id_invalido'}), 400
    try:
        attrs = _farm_attributes(body, creating=False)
        holder = clean_holder(body['titular']) if body.get('titular') else None
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 422
    status, _ = read_ref('AgriFarm', tenant, farm_urn)
    if status != 200:
        return jsonify({'error': 'not_found' if status == 404 else 'broker_unavailable'}), status
    if not attrs and holder is None:
        return jsonify({'error': 'sin_cambios'}), 400
    # POST /attrs: creates an attribute the farm did not have yet (PATCH /attrs would not).
    write = (lambda: append_attrs_by_uri(tenant, farm_urn, attrs)[0]) if attrs else (lambda: 204)
    failed = _save(tenant, farm_urn, holder, write)
    if failed:
        return failed
    status, entity = get_entity_by_uri(tenant, farm_urn)
    try:
        holder = load_holders(tenant, [farm_urn]).get(farm_urn)
    except HolderStoreError:
        return jsonify({'error': 'holder_store_unavailable'}), 503
    return jsonify(farm_view(entity if status == 200 else {'id': farm_urn}, holder, True))


@farm_bp.route('/explotaciones/<farm_id>', methods=['DELETE'])
@require_auth
def delete_farm(farm_id):
    """Soft delete (isActive=false); the holder row stays for a restore."""
    if not can_manage_farm():
        return _forbidden()
    tenant = get_current_tenant()
    if _platform_farm(tenant, farm_id):
        # Deleting or restoring a farm the whole platform uses is not the notebook's to do.
        return jsonify({'error': 'farm_managed_by_platform'}), 409
    try:
        short = _short_id(farm_id)
        status, _ = update_entity('AgriFarm', tenant, short, {'isActive': _property(False)})
    except ValueError:
        return jsonify({'error': 'id_invalido'}), 400
    if status not in (200, 204):
        return jsonify({'error': 'broker_write_failed'}), status
    return jsonify({'status': 'deleted', 'id': farm_id})


@farm_bp.route('/explotaciones/<farm_id>/restore', methods=['POST'])
@require_auth
def restore_farm(farm_id):
    if not can_manage_farm():
        return _forbidden()
    tenant = get_current_tenant()
    if _platform_farm(tenant, farm_id):
        # Deleting or restoring a farm the whole platform uses is not the notebook's to do.
        return jsonify({'error': 'farm_managed_by_platform'}), 409
    try:
        short = _short_id(farm_id)
        urn = _entity_uri('AgriFarm', tenant, short)
    except ValueError:
        return jsonify({'error': 'id_invalido'}), 400
    active = _active_farms(tenant)
    if active is None:
        return jsonify({'error': 'broker_unavailable'}), 503
    others = [f for f in active if f.get('id') != urn]
    if others:
        return jsonify({'error': 'explotacion_existente', 'id': others[0].get('id')}), 409
    status, _ = update_entity('AgriFarm', tenant, short, {'isActive': _property(True)})
    if status not in (200, 204):
        return jsonify({'error': 'broker_write_failed'}), status
    return jsonify({'status': 'restored', 'id': farm_id}), 200
