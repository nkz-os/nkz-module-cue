"""SIEX records (AgriPhytosanitary / AgriFertilize) derived from field operations.

Contract (internal docs, approved 2026-12-01):
- Every record comes from one completed AgriParcelOperation; field-operations owns
  the operation and links it to the record through the official ``workRecord``.
- Record URN = operation URN with the type segment swapped, so a repeated request
  maps to the same record and the operation is found back without a query.
- The broker holds only current records. Versions, withdrawals and the applicator
  live in PostgreSQL (migration 009).
"""

import logging
from typing import Any, Dict, Optional

import psycopg2
import psycopg2.extras

from .common.db import get_postgres_url
from .notebook_aggregator import _unwrap, fertilization_fields, spraying_fields
from .orion_client import (
    OrionReadError,
    _SAFE_ENTITY_ID_RE,
    _SAFE_TENANT_RE,
    _property,
    _relationship,
    append_attrs,
    create_entity,
    delete_attr,
    get_entity_by_uri,
    remove_entity,
)

logger = logging.getLogger(__name__)

OPERATION_TYPE = 'AgriParcelOperation'
RECORD_TYPE_BY_OPERATION = {
    'spraying': 'AgriPhytosanitary',
    'fertilization': 'AgriFertilize',
}
RECORD_TYPES = frozenset(RECORD_TYPE_BY_OPERATION.values())

# Once a submission containing the record is signed, the record is frozen:
# corrections go through the SIEX amendment flow, not through a replacement.
LOCKED_SUBMISSION_STATES = (
    'firmado', 'pendiente', 'procesando', 'aceptado', 'aceptado_con_advertencias',
    'pendiente_de_subsanacion', 'rechazado_con_errores', 'subsanado',
)

_PRODUCT_FIELDS = (
    'productName', 'productRegistryRef', 'productRate',
    'fertilizerType', 'fertilizerRegistryRef', 'fertilizerRate',
)


class RecordError(Exception):
    """A request that cannot be served; carries the HTTP status and a stable code."""

    def __init__(self, status: int, code: str, **extra: Any):
        super().__init__(code)
        self.status = status
        self.code = code
        self.extra = extra

    def body(self) -> Dict[str, Any]:
        return {'error': self.code, **self.extra}


def _conn():
    conn = psycopg2.connect(get_postgres_url())
    conn.cursor_factory = psycopg2.extras.RealDictCursor
    return conn


def _safe_tenant(tenant: str) -> str:
    return _SAFE_TENANT_RE.sub('_', tenant)


def record_id_for_operation(operation_urn: str, tenant: str) -> str:
    """Entity id (last URN segment) shared by the operation and its record.

    The operation must belong to the caller's tenant; anything else is rejected
    before any read.
    """
    prefix = f'urn:ngsi-ld:{OPERATION_TYPE}:{_safe_tenant(tenant)}:'
    if not isinstance(operation_urn, str) or not operation_urn.startswith(prefix):
        raise RecordError(400, 'operation_id_invalid')
    entity_id = operation_urn[len(prefix):]
    if not entity_id or not _SAFE_ENTITY_ID_RE.match(entity_id):
        raise RecordError(400, 'operation_id_invalid')
    return entity_id


def record_urn(record_type: str, tenant: str, entity_id: str) -> str:
    return f'urn:ngsi-ld:{record_type}:{_safe_tenant(tenant)}:{entity_id}'


def operation_urn_for_record(urn: str) -> str:
    for record_type in RECORD_TYPES:
        prefix = f'urn:ngsi-ld:{record_type}:'
        if urn.startswith(prefix):
            return f'urn:ngsi-ld:{OPERATION_TYPE}:' + urn[len(prefix):]
    raise RecordError(400, 'record_urn_invalid')


# --- operation -------------------------------------------------------------

def _read_operation(tenant: str, operation_urn: str) -> dict:
    status, op = get_entity_by_uri(tenant, operation_urn)
    if status == 404:
        raise RecordError(404, 'operation_not_found')
    if status != 200 or not isinstance(op, dict):
        raise OrionReadError(OPERATION_TYPE, status, op)
    return op


def _check_operation(op: dict, record_type: str) -> str:
    """Validate the operation for this record type; return its operationType."""
    if op.get('type') != OPERATION_TYPE:
        raise RecordError(422, 'not_an_operation')
    op_type = _unwrap(op.get('operationType')) or ''
    if RECORD_TYPE_BY_OPERATION.get(op_type) != record_type:
        raise RecordError(422, 'operation_type_mismatch', operation_type=op_type)
    if (_unwrap(op.get('status')) or '') != 'completed':
        raise RecordError(409, 'operation_not_completed')
    for field in _PRODUCT_FIELDS:
        if isinstance(_unwrap(op.get(field)), list):
            raise RecordError(422, 'one_product_per_operation')
    return op_type


# --- attribute builders (official AgriPhytosanitary / AgriFertilize) --------

def _num_text(value: Optional[float]) -> Optional[str]:
    return None if value is None else f'{value:g}'


def _operation_day(op: dict) -> str:
    for key in ('endedAt', 'startedAt'):
        raw = _unwrap(op.get(key))
        if raw and len(str(raw)) >= 10:
            return str(raw)[:10]
    return ''


def _operation_parcel(op: dict) -> str:
    # The platform context maps refAgriParcel and hasAgriParcel to the same IRI, so
    # the broker may compact the link to either name: read both.
    return _unwrap(op.get('hasAgriParcel')) or _unwrap(op.get('refAgriParcel')) or ''


def _put(attrs: dict, name: str, value: Any) -> None:
    if value in (None, '', [], {}):
        return
    attrs[name] = _property(value)


def _subtype(fields: dict) -> dict:
    return {k: v for k, v in (('code', fields['numero_registro']), ('name', fields['producto'])) if v}


def build_phytosanitary_attrs(op: dict) -> dict:
    f = spraying_fields(op)
    attrs: dict = {}
    _put(attrs, 'name', f['producto'])
    _put(attrs, 'subtype', _subtype(f))
    _put(attrs, 'dose', _num_text(f['dosis']))
    if f['dosis'] is not None:
        _put(attrs, 'measure', f['unidad_dosis'])
    _put(attrs, 'infection', f['plaga_objeto'])
    if f['equipo_roma']:
        attrs['machine'] = _property([{'idmachine': f['equipo_roma']}])
    _put(attrs, 'dt', _operation_day(op))
    if f['justificacion_gip']:
        attrs['tj'] = _property([f['justificacion_gip']])
    if f['eficacia']:
        attrs['efficacy'] = _property({'name': str(f['eficacia'])})
    _put(attrs, 'batch', f['lote'])
    _put(attrs, 'soup', _num_text(f['volumen_caldo_l_ha']))
    _put(attrs, 'surface', _num_text(f['superficie_tratada_ha']))
    _put(attrs, 'detail', f['notas'])
    parcel = _operation_parcel(op)
    if parcel:
        attrs['hasAgriParcel'] = _relationship(parcel)
    return attrs


def build_fertilize_attrs(op: dict) -> dict:
    f = fertilization_fields(op)
    attrs: dict = {}
    _put(attrs, 'name', f['producto'])
    _put(attrs, 'subtype', _subtype(f))
    if _unwrap(op.get('fertilizerRate')) not in (None, ''):
        attrs['dose'] = _property(f['dosis_kg_ha'])
        attrs['measure'] = _property({'symbol': 'kg/ha'})
    _put(attrs, 'inidate', _operation_day(op))
    _put(attrs, 'detail', f['notas'])
    parcel = _operation_parcel(op)
    if parcel:
        attrs['hasAgriParcel'] = _relationship(parcel)
    return attrs


BUILDERS = {
    'AgriPhytosanitary': build_phytosanitary_attrs,
    'AgriFertilize': build_fertilize_attrs,
}


# --- ledger ------------------------------------------------------------------

def _ledger_row(cur, urn: str, tenant: str) -> Optional[dict]:
    cur.execute(
        'SELECT urn, tenant_id, entity_type, operation_urn, aplicador_id, estado, version, snapshot '
        'FROM cue_registro_siex WHERE urn = %s AND tenant_id = %s FOR UPDATE',
        (urn, tenant),
    )
    return cur.fetchone()


def _locking_submission(cur, urn: str) -> Optional[str]:
    cur.execute(
        'SELECT e.estado FROM cue_registro_envio r JOIN cue_estado_envio e ON e.id = r.envio_id '
        'WHERE r.urn = %s AND e.estado = ANY(%s) ORDER BY e.id DESC LIMIT 1',
        (urn, list(LOCKED_SUBMISSION_STATES)),
    )
    row = cur.fetchone()
    return row['estado'] if row else None


def _check_applicator(cur, tenant: str, aplicador_id: Any) -> Optional[int]:
    if aplicador_id in (None, ''):
        return None
    try:
        aid = int(aplicador_id)
    except (TypeError, ValueError):
        raise RecordError(400, 'aplicador_id_invalid')
    cur.execute(
        'SELECT id FROM cue_aplicador_ropo WHERE id = %s AND tenant_id = %s AND activo',
        (aid, tenant),
    )
    if not cur.fetchone():
        raise RecordError(422, 'aplicador_not_found')
    return aid


def _save_version(cur, row: dict, motivo: str) -> None:
    cur.execute(
        'INSERT INTO cue_registro_siex_version (urn, version, estado, snapshot, motivo) '
        'VALUES (%s, %s, %s, %s, %s)',
        (row['urn'], row['version'], row['estado'], psycopg2.extras.Json(row['snapshot']), motivo),
    )


# --- broker writes -------------------------------------------------------------

def _broker_create(record_type: str, tenant: str, entity_id: str, attrs: dict) -> str:
    """Create the record; on 409 overwrite it so the broker matches ``attrs``."""
    status, body = create_entity(record_type, tenant, entity_id, attrs)
    if status in (200, 201, 204):
        return 'created'
    if status == 409:
        _broker_overwrite(record_type, tenant, entity_id, attrs, stale=())
        return 'existing'
    raise RecordError(502, 'broker_write_failed', broker_status=status)


def _broker_overwrite(record_type: str, tenant: str, entity_id: str, attrs: dict, stale) -> None:
    status, _ = append_attrs(record_type, tenant, entity_id, attrs)
    if status not in (200, 204):
        raise RecordError(502, 'broker_write_failed', broker_status=status)
    for name in stale:
        d_status, _ = delete_attr(record_type, tenant, entity_id, name)
        if d_status not in (204, 404):
            raise RecordError(502, 'broker_write_failed', broker_status=d_status)


# --- service -----------------------------------------------------------------------

def register(tenant: str, record_type: str, body: dict) -> tuple[int, dict]:
    """Create (or, with ``reemplazar``, replace) the record of one operation."""
    operation_urn = body.get('operation_id')
    if not operation_urn:
        raise RecordError(400, 'operation_id_required')
    entity_id = record_id_for_operation(operation_urn, tenant)
    urn = record_urn(record_type, tenant, entity_id)
    replace = body.get('reemplazar') is True

    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if row and row['estado'] == 'anulado':
                    raise RecordError(410, 'record_withdrawn', id=urn, estado='anulado')
                if row and not replace:
                    return 200, {'id': urn, 'estado': row['estado'], 'version': row['version'], 'created': False}
                if row:
                    locked = _locking_submission(cur, urn)
                    if locked:
                        raise RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)

                op = _read_operation(tenant, operation_urn)
                _check_operation(op, record_type)
                aplicador_id = _check_applicator(cur, tenant, body.get('aplicador_id'))
                attrs = BUILDERS[record_type](op)

                if row:
                    stale = set(row['snapshot'] or {}) - set(attrs)
                    _broker_overwrite(record_type, tenant, entity_id, attrs, stale)
                    _save_version(cur, row, 'reemplazo')
                    cur.execute(
                        'UPDATE cue_registro_siex SET snapshot = %s, aplicador_id = %s, version = version + 1 '
                        'WHERE urn = %s RETURNING version',
                        (psycopg2.extras.Json(attrs), aplicador_id, urn),
                    )
                    version = cur.fetchone()['version']
                    logger.info('siex record replaced', extra={'tenant': tenant, 'urn': urn, 'version': version})
                    return 200, {'id': urn, 'estado': 'vigente', 'version': version, 'created': False}

                outcome = _broker_create(record_type, tenant, entity_id, attrs)
                cur.execute(
                    'INSERT INTO cue_registro_siex (urn, tenant_id, entity_type, operation_urn, aplicador_id, snapshot) '
                    'VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (urn) DO NOTHING',
                    (urn, tenant, record_type, operation_urn, aplicador_id, psycopg2.extras.Json(attrs)),
                )
                if cur.rowcount == 0:
                    # A concurrent request for the same operation registered it first.
                    return 200, {'id': urn, 'estado': 'vigente', 'created': False}
                logger.info('siex record created', extra={'tenant': tenant, 'urn': urn, 'broker': outcome})
                return 201, {'id': urn, 'estado': 'vigente', 'version': 1, 'created': True}
    finally:
        conn.close()


def withdraw(tenant: str, record_type: str, entity_id: str) -> tuple[int, dict]:
    """Withdraw a record: ledger first (committed), then remove it from the broker.

    A failed broker delete leaves the record withdrawn in the ledger; repeating the
    call retries only the broker delete.
    """
    urn = record_urn(record_type, tenant, entity_id)
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if not row:
                    raise RecordError(404, 'record_not_found')
                if row['estado'] == 'vigente':
                    locked = _locking_submission(cur, urn)
                    if locked:
                        raise RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)
                    _save_version(cur, row, 'baja')
                    cur.execute("UPDATE cue_registro_siex SET estado = 'anulado' WHERE urn = %s", (urn,))
    finally:
        conn.close()

    status, _ = remove_entity(record_type, tenant, entity_id)
    if status not in (204, 404):
        logger.error('siex record withdrawn but broker delete failed',
                     extra={'tenant': tenant, 'urn': urn, 'broker_status': status})
        raise RecordError(502, 'broker_delete_failed', id=urn, estado='anulado', retry=True)
    logger.info('siex record withdrawn', extra={'tenant': tenant, 'urn': urn})
    return 200, {'id': urn, 'estado': 'anulado'}


def restore(tenant: str, record_type: str, entity_id: str) -> tuple[int, dict]:
    """Put a withdrawn record back from its last snapshot."""
    urn = record_urn(record_type, tenant, entity_id)
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if not row:
                    raise RecordError(404, 'record_not_found')
                if row['estado'] == 'vigente':
                    return 200, {'id': urn, 'estado': 'vigente', 'version': row['version']}
                _broker_create(record_type, tenant, entity_id, row['snapshot'] or {})
                _save_version(cur, row, 'restauracion')
                cur.execute("UPDATE cue_registro_siex SET estado = 'vigente' WHERE urn = %s", (urn,))
                logger.info('siex record restored', extra={'tenant': tenant, 'urn': urn})
                return 200, {'id': urn, 'estado': 'vigente', 'version': row['version']}
    finally:
        conn.close()


def state(tenant: str, urn: str) -> tuple[int, dict]:
    """State of a record by URN, for readers that find a dangling workRecord."""
    operation_urn_for_record(urn)  # rejects anything that is not a record URN
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT estado, version, operation_urn FROM cue_registro_siex WHERE urn = %s AND tenant_id = %s',
                (urn, tenant),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return 404, {'id': urn, 'estado': 'desconocido'}
    return 200, {'id': urn, 'estado': row['estado'], 'version': row['version'],
                 'operation_id': row['operation_urn']}


def withdrawn_snapshots(tenant: str, record_type: str) -> list:
    """Withdrawn records of a type, for listings that ask for them."""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT urn, version, snapshot FROM cue_registro_siex "
                "WHERE tenant_id = %s AND entity_type = %s AND estado = 'anulado' ORDER BY urn",
                (tenant, record_type),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [{'id': r['urn'], 'type': record_type, 'estado': 'anulado', 'version': r['version'],
             **(r['snapshot'] or {})} for r in rows]


def link_submission(envio_id: int, records: list) -> None:
    """Remember which record versions a submission contains.

    Called before the send: a record in a submission that reaches `firmado` can no
    longer be replaced or withdrawn from cue.
    """
    urns = [r.get('id') for r in records if isinstance(r, dict) and r.get('id')]
    if not urns:
        return
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                for urn in urns:
                    cur.execute(
                        'INSERT INTO cue_registro_envio (urn, envio_id, version) '
                        'SELECT urn, %s, version FROM cue_registro_siex WHERE urn = %s '
                        'ON CONFLICT (urn, envio_id) DO NOTHING',
                        (envio_id, urn),
                    )
    finally:
        conn.close()
