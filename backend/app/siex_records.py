"""SIEX records (AgriPhytosanitary / AgriFertilize) derived from field operations.

Contract (internal docs, approved 2026-12-01):
- Every record comes from one completed AgriParcelOperation; field-operations owns
  the operation and links it to the record through the official ``workRecord``.
- Record URN = operation URN with the type segment swapped, so a repeated request
  maps to the same record and the operation is found back without a query.
- The broker holds only current records. Versions, withdrawals and the applicator
  live in PostgreSQL (migration 009).
- v2.2 (migration 010): a treatment is recorded whatever its legal verdict (Reg. (UE)
  2023/564, art. 3). The verdict and the legal copy (``legal_copy``) live in the ledger;
  only a `valido` and complete record can be sent to SIEX.
"""

import json
import logging
from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
import psycopg2.extras

from . import legal_copy
from .applicator_ref import applicator_id, applicator_ref
from .common.db import get_postgres_url
from .notebook_aggregator import (
    DIRECT_SEED, DIRECT_SPACE, _fetch_record_states, _op_date, _unwrap, fertilization_fields, place_text,
    spraying_fields,
)
from .rules.engine import RulesUnavailable, assess_tratamiento
from .orion_client import (
    OrionReadError,
    SourceReadError,
    _SAFE_ENTITY_ID_RE,
    _SAFE_TENANT_RE,
    _property,
    _relationship,
    append_attrs,
    create_entity,
    delete_attr,
    get_entity_by_uri,
    query_all,
    remove_entity,
)

logger = logging.getLogger(__name__)

OPERATION_TYPE = 'AgriParcelOperation'
RECORD_TYPE_BY_OPERATION = {
    'spraying': 'AgriPhytosanitary',
    'fertilization': 'AgriFertilize',
    # Only a use of treated seed (linked to its sowing): a bare `pesticide` is refused.
    legal_copy.SEED_USE_OPERATION: 'AgriPhytosanitary',
}
RECORD_TYPES = frozenset(RECORD_TYPE_BY_OPERATION.values())

# Once a submission containing the record is signed, the record is frozen:
# corrections go through the SIEX amendment flow, not through a replacement.
LOCKED_SUBMISSION_STATES = (
    'firmado', 'pendiente', 'procesando', 'aceptado', 'aceptado_con_advertencias',
    'pendiente_de_subsanacion', 'rechazado_con_errores', 'subsanado',
)

_RATE_FIELDS = ('productRate', 'fertilizerRate', 'sprayVolumeLHa', 'treatedAreaHa')

_PRODUCT_FIELDS = (
    'productName', 'productRegistryRef', 'productRate',
    'fertilizerType', 'fertilizerRegistryRef', 'fertilizerRate',
)


class LedgerReadError(SourceReadError):
    """The record ledger could not be read; no legal document is built."""

    entity_type = 'cue_registro_siex'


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
    if op_type == legal_copy.SEED_USE_OPERATION and not legal_copy.is_seed_use(op):
        raise RecordError(422, 'operation_type_mismatch', operation_type=op_type)
    if (_unwrap(op.get('status')) or '') != 'completed':
        raise RecordError(409, 'operation_not_completed')
    for field in _PRODUCT_FIELDS:
        if isinstance(_unwrap(op.get(field)), list):
            raise RecordError(422, 'one_product_per_operation')
    for field in _RATE_FIELDS:
        raw = _unwrap(op.get(field))
        if raw in (None, ''):
            continue
        try:
            number = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            raise RecordError(422, 'rate_not_a_number', field=field)
        if not number.is_finite():  # NaN/Infinity cannot be stored in the ledger (jsonb)
            raise RecordError(422, 'rate_not_a_number', field=field)
    return op_type


def _applicator(cur, tenant: str, aplicador_id: Optional[int]) -> Optional[dict]:
    if aplicador_id is None:
        return None
    cur.execute(
        'SELECT id, nombre, nif, numero_carne_ropo, nivel_capacitacion FROM cue_aplicador_ropo '
        'WHERE id = %s AND tenant_id = %s',
        (aplicador_id, tenant),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _fetch_enclosures(tenant: str, parcels: list) -> list:
    # Same resolver as the SIEX payload; imported here to keep one definition.
    from .cue_api import _fetch_enclosures_for_parcelas
    return _fetch_enclosures_for_parcelas(tenant, parcels)


def _legal_copy(cur, tenant: str, op: dict, applicator: Optional[dict], version: int,
                land_situation: Optional[str], previous: Optional[dict] = None) -> dict:
    try:
        sources = legal_copy.read_sources(tenant, op, get_entity_by_uri, _fetch_enclosures)
    except legal_copy.LegalCopyError as e:
        raise RecordError(e.status, e.code, **e.extra)
    copy = legal_copy.build(op, applicator=applicator, version=version, land_situation=land_situation,
                             previous=previous, **sources)
    if not copy['dia']:
        raise RecordError(422, 'operation_date_missing')
    seed = _treated_seed_of_crop(cur, tenant, copy)
    if seed:
        copy['semilla_tratada'] = seed  # only when there is any: an older copy stays unchanged
    if copy['hora_inicio'] is None and legal_copy.is_user_time(op):
        logger.warning('user start time without a usable parcel zone: hour not recorded',
                       extra={'tenant': tenant, 'operation': op.get('id'), 'parcel': copy.get('parcela_id')})
    return copy


def _treated_seed_of_crop(cur, tenant: str, copy: dict) -> List[dict]:
    """The treated seed the crop of a treatment was sown with (RD 1311/2012 annex III I.B.e): the current uses
    recorded in the ledger for the same crop and parcel, from its latest sowing on or before the treatment day.
    A catalogue AgriCrop is one per species and tenant: parcel and day keep other fields and years out.
    ASSUMPTION: a treatment recorded before its use is not rewritten."""
    crop_ref, parcel, day = copy.get('cultivo_ref'), copy.get('parcela_id'), copy.get('dia')
    if not (crop_ref and parcel and day):
        return []
    cur.execute(
        "SELECT campos_legales->>'producto' AS producto, campos_legales->>'numero_registro' AS numero_registro, "
        "campos_legales->>'siembra_id' AS siembra_id, campos_legales->>'dia' AS dia "
        "FROM cue_registro_siex WHERE tenant_id = %s AND entity_type = 'AgriPhytosanitary' AND estado = 'vigente' "
        "AND campos_legales->>'tipo' = %s AND campos_legales->>'cultivo_ref' = %s "
        "AND campos_legales->>'parcela_id' = %s AND campos_legales->>'dia' <= %s ORDER BY urn",
        (tenant, legal_copy.SEED_USE, crop_ref, parcel, day),
    )
    rows = cur.fetchall()
    if not rows:
        return []
    latest = max(r['dia'] for r in rows)
    sowings = {r['siembra_id'] for r in rows if r['dia'] == latest}
    return [{'producto': r['producto'], 'numero_registro': r['numero_registro']}
            for r in rows if r['dia'] == latest and r['siembra_id'] in sowings]


def _in_catalogue(cur, number: Optional[str]) -> Optional[bool]:
    """Whether a registry number is in the loaded MAPA catalogue at all (None without a number), whatever
    its state or validity: a notice for the reader, never a judgement and never a block."""
    if not number:
        return None
    cur.execute('SELECT 1 FROM cue_producto_ropo WHERE numero_registro = %s LIMIT 1', (number,))
    return cur.fetchone() is not None


def _seed_use_copy(cur, tenant: str, op: dict, version: int, previous: Optional[dict] = None) -> dict:
    """The legal copy of a use of treated seed: no verdict, the rules judge sprayings only."""
    try:
        sources = legal_copy.read_sources(tenant, op, get_entity_by_uri, _fetch_enclosures)
        linked = legal_copy.read_seed_use_sources(tenant, op, get_entity_by_uri)
    except legal_copy.LegalCopyError as e:
        raise RecordError(e.status, e.code, **e.extra)
    copy = legal_copy.build_seed_use(
        op, parcel=sources['parcel'], crop=sources['crop'], crop_ref=sources['crop_ref'],
        enclosures=sources['enclosures'], version=version, previous=previous,
        in_catalogue=_in_catalogue(cur, legal_copy.registry_number(linked['product'])), **linked)
    if not copy['dia']:
        raise RecordError(422, 'operation_date_missing')
    return copy


def is_seed_use_copy(legal: Optional[dict]) -> bool:
    return (legal or {}).get('tipo') == legal_copy.SEED_USE


def assess(copy: dict, fecha_cosecha: Optional[date] = None, fecha_registro: Optional[date] = None) -> dict:
    """Legal verdict of a recorded treatment, from its legal copy (never re-reads the operation).

    The crop goes to the catalogue as its EPPO code and its name: the engine maps the code first.
    ``fecha_cosecha``: the first harvest of the parcel after the treatment, when one is recorded.
    ``fecha_registro``: when the record was made (the 30-day window), today by default.
    """
    try:
        applied_on = date.fromisoformat(copy['dia'])
    except (TypeError, ValueError):
        raise RecordError(422, 'operation_date_missing')
    try:
        return assess_tratamiento(
            numero_registro=copy.get('numero_registro') or '',
            dosis=copy.get('dosis'),
            unidad_dosis=copy.get('unidad_dosis'),
            cultivo_eppo=copy.get('cultivo_eppo'),
            cultivo_nombre=copy.get('cultivo_nombre'),
            plaga=copy.get('plaga') or '',
            fecha_aplicacion=applied_on,
            fecha_cosecha=fecha_cosecha,
            fecha_registro=fecha_registro,
        )
    except RulesUnavailable:
        logger.exception('product masters unavailable: record not written')
        raise RecordError(503, 'rules_unavailable')


# --- attribute builders (official AgriPhytosanitary / AgriFertilize) --------

def _num_text(value: Optional[float]) -> Optional[str]:
    """Plain decimal text, no exponent and no lost digits (1.5, 2, 0.0000125)."""
    if value is None:
        return None
    text = format(Decimal(repr(float(value))), 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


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


def _assessment_attrs(f: dict) -> dict:
    """Efficacy and remarks of a spraying, the stated ones."""
    attrs: dict = {}
    if f['eficacia']:
        attrs['efficacy'] = _property({'name': str(f['eficacia'])})
    _put(attrs, 'detail', f['notas'])
    return attrs


def build_phytosanitary_attrs(op: dict, legal: Optional[dict] = None) -> dict:
    """``legal`` (the legal copy) gives the local day and the crop of the day."""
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
    _put(attrs, 'dt', (legal or {}).get('dia') or _operation_day(op))
    if f['justificacion_gip']:
        attrs['tj'] = _property([f['justificacion_gip']])
    _put(attrs, 'batch', f['lote'])
    _put(attrs, 'soup', _num_text(f['volumen_caldo_l_ha']))
    _put(attrs, 'surface', _num_text(f['superficie_tratada_ha']))
    attrs.update(_assessment_attrs(f))
    parcel = _operation_parcel(op)
    if parcel:
        attrs['hasAgriParcel'] = _relationship(parcel)
    crop = (legal or {}).get('cultivo_ref')
    if crop:
        attrs['hasAgriCrop'] = _relationship(crop)
    return attrs


def build_fertilize_attrs(op: dict, legal: Optional[dict] = None) -> dict:
    f = fertilization_fields(op)
    attrs: dict = {}
    _put(attrs, 'name', f['producto'])
    _put(attrs, 'subtype', _subtype(f))
    if _unwrap(op.get('fertilizerRate')) not in (None, ''):
        attrs['dose'] = _property(f['dosis_kg_ha'])
        attrs['measure'] = _property({'symbol': 'kg/ha', 'name': 'kilogram per hectare'})
    _put(attrs, 'inidate', _operation_day(op))
    _put(attrs, 'detail', f['notas'])
    parcel = _operation_parcel(op)
    if parcel:
        attrs['hasAgriParcel'] = _relationship(parcel)
    return attrs


def build_seed_use_attrs(op: dict, legal: dict) -> dict:
    """The official record of a use: product, registry number, seed lot, day, parcel and crop.
    The kilograms stay in the legal copy: AgriPhytosanitary has no attribute for a quantity used."""
    attrs: dict = {}
    _put(attrs, 'name', legal.get('producto'))
    _put(attrs, 'subtype', _subtype({'numero_registro': legal.get('numero_registro'), 'producto': legal.get('producto')}))
    _put(attrs, 'batch', legal.get('lote'))
    _put(attrs, 'dt', legal.get('dia'))
    parcel = _operation_parcel(op)
    if parcel:
        attrs['hasAgriParcel'] = _relationship(parcel)
    if legal.get('cultivo_ref'):
        attrs['hasAgriCrop'] = _relationship(legal['cultivo_ref'])
    return attrs


BUILDERS = {
    'AgriPhytosanitary': build_phytosanitary_attrs,
    'AgriFertilize': build_fertilize_attrs,
}


# --- ledger ------------------------------------------------------------------

def _ledger_row(cur, urn: str, tenant: str) -> Optional[dict]:
    cur.execute(
        'SELECT urn, tenant_id, entity_type, operation_urn, aplicador_id, estado, version, snapshot, '
        'validacion_estado, validacion_detalle, validado_en, campos_legales '
        'FROM cue_registro_siex WHERE urn = %s AND tenant_id = %s FOR UPDATE',
        (urn, tenant),
    )
    return cur.fetchone()


def _locking_submission(cur, urn: str) -> Optional[str]:
    # A record is frozen once the administration holds it (the submission has a
    # ticket) or while its send is in flight (`firmado`). A send that failed before
    # IUWS answered leaves no ticket and frees the record again.
    cur.execute(
        'SELECT e.estado FROM cue_registro_envio r JOIN cue_estado_envio e ON e.id = r.envio_id '
        "WHERE r.urn = %s AND e.estado = ANY(%s) AND (e.id_ticket IS NOT NULL OR e.estado = 'firmado') "
        'ORDER BY e.id DESC LIMIT 1',
        (urn, list(LOCKED_SUBMISSION_STATES)),
    )
    row = cur.fetchone()
    return row['estado'] if row else None


def _record_applicator(cur, tenant: str, body: dict, op: dict, row: Optional[dict]) -> Optional[int]:
    """The applicator of the record: the one the request names, else the one the operation names
    (``hasOperator``, chosen in the form), else the one already recorded."""
    if 'aplicador_id' in body:
        return _check_applicator(cur, tenant, body.get('aplicador_id'))
    named = applicator_id(op.get('hasOperator'), tenant)
    if named is not None:
        # Active or not: who made the treatment may have left since. Unknown here (deleted row): nobody.
        if _applicator(cur, tenant, named):
            return named
        logger.warning('siex record: the operation names an unknown applicator',
                       extra={'tenant': tenant, 'operation': op.get('id'), 'aplicador_id': named})
        return None
    return row['aplicador_id'] if row else None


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


def _json(value):
    return psycopg2.extras.Json(value) if value is not None else None


def _save_version(cur, row: dict, motivo: str) -> None:
    """Keep the whole current version (broker snapshot, legal copy, verdict) before it changes."""
    cur.execute(
        'INSERT INTO cue_registro_siex_version (urn, version, estado, aplicador_id, snapshot, motivo, '
        'validacion_estado, validacion_detalle, validado_en, campos_legales) '
        'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
        (row['urn'], row['version'], row['estado'], row['aplicador_id'],
         psycopg2.extras.Json(row['snapshot']), motivo,
         row.get('validacion_estado'), _json(row.get('validacion_detalle')), row.get('validado_en'),
         _json(row.get('campos_legales'))),
    )


# Avisos that only help the form (the pests the catalogue accepts): not part of the judgement, never stored.
_FORM_ONLY_AVISOS = frozenset({'plagas_cultivo'})


def _judgement(verdict: dict) -> dict:
    """What a record keeps of a verdict."""
    detail = {k: verdict.get(k) for k in ('causa', 'motivos', 'avisos', 'version_catalogo')}
    if isinstance(detail['avisos'], list):
        detail['avisos'] = [a for a in detail['avisos']
                            if not (isinstance(a, dict) and a.get('rule') in _FORM_ONLY_AVISOS)]
    return detail


def _verdict_columns(verdict: Optional[dict]) -> tuple:
    if verdict is None:
        return None, None, None
    return verdict['estado'], psycopg2.extras.Json(_judgement(verdict)), datetime.now(timezone.utc)


def _summary(row_or_copy_state: Optional[str], legal: Optional[dict]) -> dict:
    """Fields the caller sees about the legal state (absent for fertilizations)."""
    if legal is None and row_or_copy_state is None:
        return {}
    return {'validacion_estado': row_or_copy_state, 'faltan': (legal or {}).get('faltan', [])}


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

def _stated(node: Any) -> Any:
    """A stored copy without what it does not state: a field added later and left empty is no change."""
    if isinstance(node, dict):
        return {k: _stated(v) for k, v in node.items() if v is not None}
    return [_stated(v) for v in node] if isinstance(node, list) else node


def _unchanged(row: dict, attrs: dict, legal: Optional[dict], aplicador_id: Optional[int]) -> bool:
    """The record already holds what a rebuild would give (its verdict apart: ``revalidate`` judges again)."""
    held = row.get('campos_legales')
    if legal is not None:
        if not held or held.get('version') != row['version']:
            return False
        # As stored: the copy goes to a JSON column.
        if _stated(json.loads(json.dumps(dict(legal, version=None)))) != _stated(dict(held, version=None)):
            return False
    return row['aplicador_id'] == aplicador_id and row['snapshot'] == json.loads(json.dumps(attrs))


def register(tenant: str, record_type: str, body: dict, usuario: Optional[str] = None, *,
             revive: bool = False) -> tuple[int, dict]:
    """Create (or, with ``reemplazar``, replace) the record of one operation.

    A replacement that would change nothing keeps the current version (``sin_cambios``). Its reason
    (``motivo``), who (``usuario``) and when are kept on the version it replaces, as ``sustituida_por``:
    why that version was replaced, never why it was made.

    A withdrawn record is gone (410), except a use of treated seed put back by the correction of its sowing:
    ``revive`` (the caller may), ``reemplazar`` and a ``motivo`` rebuild it from today's sowing and product as
    a new current version (a ``restauracion`` in the history). Restoring brings back the old copy instead.
    """
    operation_urn = body.get('operation_id')
    if not operation_urn:
        raise RecordError(400, 'operation_id_required')
    entity_id = record_id_for_operation(operation_urn, tenant)
    urn = record_urn(record_type, tenant, entity_id)
    replace = body.get('reemplazar') is True
    correction = _movement(body['motivo'], usuario) if replace and 'motivo' in body else None

    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if row and row['operation_urn'] != operation_urn:
                    # The id is another record's: one made in cue without an operation (migration 013).
                    raise RecordError(409, 'record_mismatch', id=urn)
                reviving = False
                if row and row['estado'] == 'anulado':
                    if not (revive and replace and correction
                            and (row.get('campos_legales') or {}).get('tipo') == legal_copy.SEED_USE):
                        raise RecordError(410, 'record_withdrawn', id=urn, estado='anulado')
                    reviving = True
                if row and not replace:
                    return 200, {'id': urn, 'estado': row['estado'], 'version': row['version'], 'created': False,
                                 **_summary(row.get('validacion_estado'), row.get('campos_legales'))}
                if row:
                    locked = _locking_submission(cur, urn)
                    if locked:
                        raise RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)

                op = _read_operation(tenant, operation_urn)
                _check_operation(op, record_type)
                seed_use = legal_copy.is_seed_use(op)
                if reviving and not seed_use:
                    raise RecordError(410, 'record_withdrawn', id=urn, estado='anulado')
                # A use has no applicator: it was sown, not sprayed.
                aplicador_id = None if seed_use else _record_applicator(cur, tenant, body, op, row)

                # Every read happens before the first broker write.
                legal = verdict = None
                previous = (row or {}).get('campos_legales') or {}
                version = (row['version'] + 1) if row else 1
                if seed_use:
                    legal = _seed_use_copy(cur, tenant, op, version=version, previous=previous)
                    attrs = build_seed_use_attrs(op, legal)
                else:
                    if record_type == 'AgriPhytosanitary':
                        legal = _legal_copy(cur, tenant, op, _applicator(cur, tenant, aplicador_id),
                                            version=version, land_situation=previous.get('situacion_tierra'),
                                            previous=previous)
                        # Same inputs as revalidate: a treatment recorded after its harvest is judged on it.
                        verdict = assess(legal, fecha_cosecha=_first_harvest(_harvests_by_parcel(tenant), legal))
                    attrs = BUILDERS[record_type](op, legal)
                estado_v, detalle_v, validado_en = _verdict_columns(verdict)

                if row and not reviving and _unchanged(row, attrs, legal, aplicador_id):
                    return 200, {'id': urn, 'estado': 'vigente', 'version': row['version'], 'created': False,
                                 'sin_cambios': True,
                                 **_summary(row.get('validacion_estado'), row.get('campos_legales'))}
                if row:
                    if reviving:  # the withdrawal removed it from the broker
                        _broker_create(record_type, tenant, entity_id, attrs)
                    else:
                        stale = set(row['snapshot'] or {}) - set(attrs)
                        _broker_overwrite(record_type, tenant, entity_id, attrs, stale)
                    replaced = row
                    if correction:
                        moved = {'restauracion': correction} if reviving else {}
                        replaced = dict(row, validacion_detalle=dict(row.get('validacion_detalle') or {},
                                                                     sustituida_por=correction, **moved))
                    # Put back, rebuilt: a restoration in the history (the ledger keeps a closed list of reasons).
                    _save_version(cur, replaced, 'restauracion' if reviving else 'reemplazo')
                    cur.execute(
                        "UPDATE cue_registro_siex SET estado = 'vigente', snapshot = %s, aplicador_id = %s, "
                        'version = version + 1, '
                        'validacion_estado = %s, validacion_detalle = %s, validado_en = %s, campos_legales = %s '
                        'WHERE urn = %s RETURNING version',
                        (psycopg2.extras.Json(attrs), aplicador_id, estado_v, detalle_v, validado_en,
                         _json(legal), urn),
                    )
                    version = cur.fetchone()['version']
                    logger.info('siex record replaced', extra={'tenant': tenant, 'urn': urn, 'version': version,
                                                               'validacion_estado': estado_v})
                    return 200, {'id': urn, 'estado': 'vigente', 'version': version, 'created': False,
                                 **_summary(estado_v, legal)}

                outcome = _broker_create(record_type, tenant, entity_id, attrs)
                cur.execute(
                    'INSERT INTO cue_registro_siex (urn, tenant_id, entity_type, operation_urn, aplicador_id, snapshot, '
                    'validacion_estado, validacion_detalle, validado_en, campos_legales) '
                    'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (urn) DO NOTHING',
                    (urn, tenant, record_type, operation_urn, aplicador_id, psycopg2.extras.Json(attrs),
                     estado_v, detalle_v, validado_en, _json(legal)),
                )
                if cur.rowcount == 0:
                    # A concurrent request for the same operation registered it first.
                    return 200, {'id': urn, 'estado': 'vigente', 'created': False}
                logger.info('siex record created', extra={'tenant': tenant, 'urn': urn, 'broker': outcome,
                                                          'validacion_estado': estado_v})
                return 201, {'id': urn, 'estado': 'vigente', 'version': 1, 'created': True,
                             **_summary(estado_v, legal)}
    finally:
        conn.close()


# Reasons kept on the version that an assessment, or naming the adviser, replaces (the screen translates them).
ASSESSMENT_REASON = 'valoracion'
ADVISER_REASON = 'asesor'


def update_assessment(tenant: str, operation_urn: Any, usuario: Optional[str]) -> tuple[int, dict]:
    """Bring the efficacy and the remarks of an operation to its record, and nothing else.

    Whatever else changed on the operation or the catalogue stays out: the rest of the record and of its
    legal copy, and its verdict, are the ones it had. A new version; the one it replaces keeps who and
    when. With nothing to change the version stays (``sin_cambios``), so a failed call can be repeated.
    """
    if not isinstance(operation_urn, str) or not operation_urn:
        raise RecordError(400, 'operation_id_required')
    entity_id = record_id_for_operation(operation_urn, tenant)
    urn = record_urn('AgriPhytosanitary', tenant, entity_id)
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if not row:
                    raise RecordError(404, 'record_not_found')
                if row['estado'] == 'anulado':
                    raise RecordError(410, 'record_withdrawn', id=urn, estado='anulado')
                locked = _locking_submission(cur, urn)
                if locked:
                    raise RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)
                legal = row.get('campos_legales')
                if not legal:
                    raise RecordError(409, 'legal_copy_missing', id=urn)
                if legal.get('version') != row['version']:
                    raise RecordError(409, 'legal_copy_stale', id=urn)
                if is_seed_use_copy(legal):
                    raise RecordError(422, 'not_a_spraying', id=urn)

                f = spraying_fields(_read_operation(tenant, operation_urn))
                attrs = _assessment_attrs(f)
                stated = {k: v for k, v in (('eficacia', f['eficacia']), ('observaciones', f['notas'])) if v}
                held = row['snapshot'] or {}
                answer = {'id': urn, 'estado': 'vigente', 'created': False,
                          **_summary(row.get('validacion_estado'), legal)}
                if all(held.get(k) == v for k, v in attrs.items()) and all(legal.get(k) == v for k, v in stated.items()):
                    return 200, {**answer, 'version': row['version'], 'sin_cambios': True}
                _broker_overwrite('AgriPhytosanitary', tenant, entity_id, attrs, stale=())
                _save_version(cur, dict(row, validacion_detalle=dict(
                    row.get('validacion_detalle') or {}, sustituida_por=_movement(ASSESSMENT_REASON, usuario))), 'reemplazo')
                cur.execute(
                    'UPDATE cue_registro_siex SET snapshot = %s, campos_legales = %s, version = version + 1 '
                    'WHERE urn = %s RETURNING version',
                    (psycopg2.extras.Json(dict(held, **attrs)),
                     _json(dict(legal, **stated, version=row['version'] + 1)), urn),
                )
                version = cur.fetchone()['version']
                logger.info('siex record assessed', extra={'tenant': tenant, 'urn': urn, 'version': version})
                return 200, {**answer, 'version': version}
    finally:
        conn.close()


LAND_SITUATION_MAX = 200


def complete_land_situation(tenant: str, entity_id: str, body: dict) -> tuple[int, dict]:
    """Record the land situation of a treatment without a crop (annex: "situations/uses of the land").

    Only when the legal copy lacks the crop or situation; a new version of the legal copy,
    nothing written to the broker. Contract v2.2 §3.5 (d).
    """
    situation = body.get('situacion_tierra')
    if not isinstance(situation, str) or not situation.strip() or len(situation.strip()) > LAND_SITUATION_MAX:
        raise RecordError(400, 'situacion_tierra_invalid', max_length=LAND_SITUATION_MAX)
    situation = situation.strip()

    def change(legal: dict, urn: str) -> dict:
        if 'cultivo_o_situacion' not in (legal.get('faltan') or []):
            raise RecordError(409, 'land_situation_not_needed', id=urn)
        return {'situacion_tierra': situation}

    return _complete(tenant, entity_id, change, 'land situation')


def complete_enclosures(tenant: str, entity_id: str, body: dict) -> tuple[int, dict]:
    """Record which SIGPAC enclosures of the parcel a treatment covered, as the user confirms them.

    Only for a parcel with several; a later confirmation replaces the earlier one (kept as a version).
    """
    raw = body.get('recintos')
    if not isinstance(raw, list) or not raw or not all(isinstance(r, str) for r in raw):
        raise RecordError(400, 'recintos_invalid')
    chosen = sorted(set(raw))

    def change(legal: dict, urn: str) -> Optional[dict]:
        refs = {c.get('referencia') for c in legal.get('recintos_parcela') or []}
        if len(refs) < 2:
            raise RecordError(409, 'enclosures_not_needed', id=urn)
        if not set(chosen) <= refs:
            raise RecordError(422, 'recintos_invalid', id=urn)
        if legal.get('recintos_sigpac') == chosen and legal.get('recintos_confirmado_en'):
            return None
        return {'recintos_sigpac': chosen,
                'recintos_confirmado_en': datetime.now(timezone.utc).isoformat(timespec='seconds')}

    return _complete(tenant, entity_id, change, 'treated enclosures')


def complete_adviser(tenant: str, entity_id: str, body: dict, usuario: Optional[str]) -> tuple[int, dict]:
    """Name the adviser of a treatment (RD 1311/2012 annex III I.B.d; Orden APA/204/2023 annex II.3).

    One of the tenant's masters marked as adviser, and the day they validated it. Only in the legal copy:
    nothing written to the broker. A later call replaces it. The version it replaces keeps who and when.
    """
    adviser_id, raw_day = body.get('asesor_id'), body.get('asesor_validado_el')
    if isinstance(adviser_id, bool) or not isinstance(adviser_id, int):
        raise RecordError(400, 'asesor_invalid')
    try:
        day = date.fromisoformat(raw_day) if isinstance(raw_day, str) else None
    except ValueError:
        day = None
    # A day of margin: the day at the farm may already be the next one in UTC.
    if day is None or day > datetime.now(timezone.utc).date() + timedelta(days=1):
        raise RecordError(400, 'asesor_fecha_invalid')
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, nombre, nif, numero_carne_ropo FROM cue_aplicador_ropo "
                "WHERE id = %s AND tenant_id = %s AND activo AND nivel_capacitacion = 'asesor_gip'",
                (adviser_id, tenant))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise RecordError(422, 'asesor_invalid')
    changes = {'asesor': dict(row), 'asesor_validado_el': day.isoformat()}

    def change(legal: dict, urn: str) -> Optional[dict]:
        if is_seed_use_copy(legal):
            raise RecordError(422, 'not_a_spraying', id=urn)
        return None if all(_stated(legal.get(k)) == _stated(v) for k, v in changes.items()) else changes

    return _complete(tenant, entity_id, change, 'adviser',
                     trace=_movement(ADVISER_REASON, usuario))


def last_enclosures(tenant: str, parcel_urn: str) -> List[str]:
    """The last selection of treated enclosures confirmed for a parcel (empty when there is none)."""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT campos_legales->'recintos_sigpac' AS recintos FROM cue_registro_siex "
                "WHERE tenant_id = %s AND entity_type = 'AgriPhytosanitary' AND estado = 'vigente' "
                "AND campos_legales->>'parcela_id' = %s AND campos_legales->>'recintos_confirmado_en' IS NOT NULL "
                "ORDER BY campos_legales->>'recintos_confirmado_en' DESC, urn LIMIT 1",
                (tenant, parcel_urn),
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return row['recintos'] if row and isinstance(row['recintos'], list) else []


def _complete(tenant: str, entity_id: str, change, what: str, trace: Optional[dict] = None, *,
              seen: Optional[int] = None, attrs_of=None) -> tuple[int, dict]:
    """Complete the legal copy of a record with what ``change`` returns (None = nothing to change).

    A new version, the previous one kept; the missing fields are worked out again from the whole copy.
    ``trace`` (who, when and why) is kept on the previous version, as ``sustituida_por``.
    ``seen``: the version the caller completes; another one is a conflict, so two people never overwrite each other.
    ``attrs_of`` (records whose broker attributes come from the copy alone): the broker record and the applicator
    of the ledger row follow the completed copy, in the same transaction.
    """
    urn = record_urn('AgriPhytosanitary', tenant, entity_id)
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if not row:
                    raise RecordError(404, 'record_not_found')
                if row['estado'] == 'anulado':
                    raise RecordError(410, 'record_withdrawn', id=urn, estado='anulado')
                locked = _locking_submission(cur, urn)
                if locked:
                    raise RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)
                legal = row.get('campos_legales')
                if not legal:
                    raise RecordError(409, 'legal_copy_missing', id=urn)
                if legal.get('version') != row['version']:
                    raise RecordError(409, 'legal_copy_stale', id=urn)
                changes = change(legal, urn)
                if changes is None:
                    return 200, {'id': urn, 'estado': 'vigente', 'version': row['version'],
                                 **_summary(row.get('validacion_estado'), legal)}
                if seen is not None and seen != row['version']:
                    raise RecordError(409, 'record_changed', id=urn, version=row['version'])
                updated = dict(legal, **changes, version=row['version'] + 1)
                updated['faltan'] = legal_copy.missing(updated)
                replaced = row
                if trace:
                    replaced = dict(row, validacion_detalle=dict(row.get('validacion_detalle') or {}, sustituida_por=trace))
                _save_version(cur, replaced, 'complecion')
                cur.execute(
                    'UPDATE cue_registro_siex SET campos_legales = %s, version = version + 1 '
                    'WHERE urn = %s RETURNING version',
                    (psycopg2.extras.Json(updated), urn),
                )
                version = cur.fetchone()['version']
                if attrs_of is not None:
                    attrs = attrs_of(updated)
                    cur.execute('UPDATE cue_registro_siex SET snapshot = %s, aplicador_id = %s WHERE urn = %s',
                                (psycopg2.extras.Json(attrs), (updated.get('aplicador') or {}).get('id'), urn))
                    _broker_overwrite('AgriPhytosanitary', tenant, entity_id, attrs, set(row['snapshot'] or {}) - set(attrs))
                logger.info('siex record completed',
                            extra={'tenant': tenant, 'urn': urn, 'version': version, 'campo': what})
                return 200, {'id': urn, 'estado': 'vigente', 'version': version,
                             **_summary(row.get('validacion_estado'), updated)}
    finally:
        conn.close()


def _ok_loads(cur) -> List[date]:
    """MAPA dates of the catalogue loads that succeeded, oldest first."""
    cur.execute("SELECT DISTINCT fecha_mapa AS f FROM cue_catalogo_carga WHERE resultado = 'ok' ORDER BY 1")
    return [r['f'] for r in cur.fetchall()]


def _covering_version(loads: List[date], day: Optional[str]) -> Optional[str]:
    """The catalogue version that holds for a treatment day (None before the first load)."""
    try:
        d = date.fromisoformat(day or '')
    except ValueError:
        return None
    versions = [f for f in loads if f <= d]
    return versions[-1].isoformat() if versions else None


HARVEST_TYPES = ('harvesting', 'haymaking', 'baling')  # the notebook's harvest block


def _harvests_by_parcel(tenant: str) -> Dict[str, List[dict]]:
    """Completed harvest operations of the tenant, by parcel (OrionReadError if the broker fails)."""
    out: Dict[str, List[dict]] = {}
    for op in query_all(OPERATION_TYPE, tenant, {'q': 'status=="completed"'}):
        parcel = _operation_parcel(op)
        if parcel and (_unwrap(op.get('operationType')) or '') in HARVEST_TYPES:
            out.setdefault(parcel, []).append(op)
    return out


def _first_harvest(harvests: Dict[str, List[dict]], legal: dict) -> Optional[date]:
    """First harvest day of the treated parcel on or after the treatment day, in the parcel's zone."""
    try:
        zone = ZoneInfo(legal['zona_horaria']) if legal.get('zona_horaria') else None
    except (ZoneInfoNotFoundError, ValueError):
        zone = None
    parcel = legal.get('parcela_id')
    if not parcel:
        return None
    crop = legal.get('cultivo_ref')
    days = []
    for op in harvests.get(parcel, []):
        harvested = legal_copy.relationship(op, 'hasAgriCrop', 'refAgriCrop')
        if crop and harvested and harvested != crop:
            continue  # another crop of the same parcel
        day, _ = legal_copy.day_and_hour(op, zone)
        if day and day >= (legal.get('dia') or ''):
            days.append(day)
    return date.fromisoformat(min(days)) if days else None


# A valid verdict whose safety interval waits for a harvest: in days, or written as text
# (with a harvest, text is `plazo_no_interpretable`).
_PENDING_INTERVAL_RULES = ('plazo_seguridad_pendiente', 'plazo_seguridad_texto')


def _pending_safety_interval(detail: dict) -> bool:
    return any(isinstance(a, dict) and a.get('rule') in _PENDING_INTERVAL_RULES for a in detail.get('avisos') or [])


def revalidate(tenant: str) -> tuple[int, dict]:
    """Judge again the treatments whose verdict may have changed (after a catalogue load or a harvest).

    * not `valido`;
    * `valido` judged against another catalogue version than the one that now holds for its day;
    * `valido` with a pending safety interval whose parcel now has a harvest (owner decision 2026-12-07).
    Reads only the stored legal copy and the parcel's completed harvests; changes only the verdict.
    """
    changed, kept, skipped = [], 0, 0
    harvests: Optional[Dict[str, List[dict]]] = None
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                loads = _ok_loads(cur)
                catalogue = loads[-1].isoformat() if loads else None
                cur.execute(
                    "SELECT urn, version, validacion_estado, validacion_detalle, campos_legales, created_at "
                    "FROM cue_registro_siex WHERE tenant_id = %s AND entity_type = 'AgriPhytosanitary' "
                    "AND estado = 'vigente' AND validacion_estado IN ('no_valido', 'no_validado', 'valido') "
                    "AND campos_legales->>'tipo' IS DISTINCT FROM %s "
                    "ORDER BY urn FOR UPDATE",
                    (tenant, legal_copy.SEED_USE),
                )
                for row in cur.fetchall():
                    legal = row['campos_legales']
                    before = row['validacion_detalle'] or {}
                    if not legal or legal.get('version') != row['version']:
                        skipped += 1
                        continue
                    if harvests is None:
                        harvests = _harvests_by_parcel(tenant)
                    harvest = _first_harvest(harvests, legal)
                    current = before.get('version_catalogo') and \
                        before['version_catalogo'] == _covering_version(loads, legal.get('dia'))
                    if row['validacion_estado'] == 'valido' and current and \
                            not (harvest and _pending_safety_interval(before)):
                        kept += 1
                        continue
                    created = row.get('created_at')
                    verdict = assess(legal, fecha_cosecha=harvest,
                                     fecha_registro=created.date() if created else None)
                    judged = _judgement(verdict)
                    if (verdict['estado'], *(judged[k] for k in ('causa', 'motivos', 'avisos', 'version_catalogo'))) \
                            == (row['validacion_estado'], *(before.get(k) for k in ('causa', 'motivos', 'avisos', 'version_catalogo'))):
                        kept += 1
                        continue
                    estado_v, detalle_v, validado_en = _verdict_columns(verdict)
                    cur.execute(
                        'UPDATE cue_registro_siex SET validacion_estado = %s, validacion_detalle = %s, '
                        'validado_en = %s WHERE urn = %s',
                        (estado_v, detalle_v, validado_en, row['urn']),
                    )
                    logger.info('siex record revalidated', extra={
                        'tenant': tenant, 'urn': row['urn'], 'version': row['version'],
                        'antes': row['validacion_estado'], 'despues': estado_v, 'catalogo': catalogue,
                        'cosecha': harvest.isoformat() if harvest else None})
                    changed.append({'id': row['urn'], 'antes': row['validacion_estado'], 'despues': estado_v})
    finally:
        conn.close()
    return 200, {'cambiados': changed, 'sin_cambio': kept, 'sin_copia_legal': skipped, 'catalogo': catalogue}


REASON_MAX = 300


def _movement(motivo: Any, usuario: Optional[str]) -> dict:
    """Why, who and when of a withdrawal or a restoration; the reason is compulsory."""
    if not isinstance(motivo, str) or not motivo.strip() or len(motivo.strip()) > REASON_MAX:
        raise RecordError(400, 'motivo_invalid', max_length=REASON_MAX)
    return {'motivo': motivo.strip(), 'por': usuario,
            'en': datetime.now(timezone.utc).isoformat(timespec='seconds')}


def withdraw(tenant: str, record_type: str, entity_id: str, motivo: Any,
             usuario: Optional[str], *, seed_use_only: bool = False) -> tuple[int, dict]:
    """Withdraw a record: mark it `anulado` and remove it from the broker.

    The reason, the user and the moment stay in the ledger row (``validacion_detalle.baja``).
    Both happen under the row lock, so a concurrent restore waits. The withdrawal is
    committed even when the broker delete fails; repeating the call then retries
    only the broker delete.
    """
    baja = _movement(motivo, usuario)
    urn = record_urn(record_type, tenant, entity_id)
    broker_status = None
    conn = _conn()
    try:
        with conn:
            with conn.cursor() as cur:
                row = _ledger_row(cur, urn, tenant)
                if not row:
                    raise RecordError(404, 'record_not_found')
                if seed_use_only and (row.get('campos_legales') or {}).get('tipo') != legal_copy.SEED_USE:
                    # Field operations withdraws a use when its sowing is corrected; any other record is the
                    # record managers' (an adviser or an administrator, in person).
                    raise RecordError(403, 'record_manager_required')
                if row['estado'] == 'vigente':
                    locked = _locking_submission(cur, urn)
                    if locked:
                        raise RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)
                    _save_version(cur, row, 'baja')
                    detail = dict(row.get('validacion_detalle') or {}, baja=baja)
                    cur.execute(
                        "UPDATE cue_registro_siex SET estado = 'anulado', validacion_detalle = %s WHERE urn = %s",
                        (psycopg2.extras.Json(detail), urn),
                    )
                broker_status, _ = remove_entity(record_type, tenant, entity_id)
    finally:
        conn.close()

    if broker_status not in (204, 404):
        logger.error('siex record withdrawn but broker delete failed',
                     extra={'tenant': tenant, 'urn': urn, 'broker_status': broker_status})
        raise RecordError(502, 'broker_delete_failed', id=urn, estado='anulado', retry=True)
    logger.info('siex record withdrawn', extra={'tenant': tenant, 'urn': urn, 'user': usuario})
    return 200, {'id': urn, 'estado': 'anulado'}


def restore(tenant: str, record_type: str, entity_id: str, motivo: Any,
            usuario: Optional[str]) -> tuple[int, dict]:
    """Put a withdrawn record back from its last snapshot; both movements stay in the version history."""
    movement = _movement(motivo, usuario)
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
                detail = row.get('validacion_detalle') or {}
                _save_version(cur, dict(row, validacion_detalle=dict(detail, restauracion=movement)), 'restauracion')
                kept = {k: v for k, v in detail.items() if k != 'baja'}
                cur.execute(
                    "UPDATE cue_registro_siex SET estado = 'vigente', validacion_detalle = %s WHERE urn = %s",
                    (_json(kept or None), urn),
                )
                logger.info('siex record restored', extra={'tenant': tenant, 'urn': urn, 'user': usuario})
                return 200, {'id': urn, 'estado': 'vigente', 'version': row['version']}
    finally:
        conn.close()


def state(tenant: str, urn: str, proposed_applicator: Optional[str] = None) -> tuple[int, dict]:
    """State of a record by URN, for readers that find a dangling workRecord or correct an operation.

    Besides the state: whether a submission holds it (``bloqueo_envio``, the submission state or None),
    the verdict, and the applicator and equipment its legal copy carries. The applicator comes as the
    reference the operation would name (never its personal data), so a reader compares it as text.
    With ``proposed_applicator`` (a reference), also whether it names an applicator of this tenant's
    master (active or not), as a registration would resolve it: ``aplicador_propuesto_valido``.
    """
    operation_urn_for_record(urn)  # rejects anything that is not a record URN
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT estado, version, operation_urn, origen, aplicador_id, validacion_estado, campos_legales '
                'FROM cue_registro_siex WHERE urn = %s AND tenant_id = %s',
                (urn, tenant),
            )
            row = cur.fetchone()
            locked = _locking_submission(cur, urn) if row else None
            proposed = {}
            if proposed_applicator is not None:
                named = applicator_id(proposed_applicator, tenant)
                proposed['aplicador_propuesto_valido'] = bool(named is not None and _applicator(cur, tenant, named))
    finally:
        conn.close()
    if not row:
        return 404, {'id': urn, 'estado': 'desconocido', **proposed}
    legal = row.get('campos_legales') or {}
    return 200, {'id': urn, 'estado': row['estado'], 'version': row['version'], **proposed,
                 'operation_id': row['operation_urn'],
                 'origen': row['origen'],
                 'bloqueo_envio': locked,
                 'validacion_estado': row.get('validacion_estado'),
                 'aplicador_ref': applicator_ref(tenant, row['aplicador_id']) if row.get('aplicador_id') else None,
                 'equipo_roma': legal.get('equipo_roma')}


# What the screen shows of an earlier version: the legal copy it carried, without who moved it.
_VERSION_FIELDS = ('dia', 'hora_inicio', 'producto', 'numero_registro', 'dosis', 'unidad_dosis',
                   'superficie_tratada_ha', 'plaga', 'bbch', 'cultivo_nombre', 'cultivo_eppo', 'situacion_tierra',
                   'recintos_sigpac', 'equipo_roma', 'cultivo_variedad', 'eficacia', 'observaciones',
                   'tipo', 'lote', 'cantidad_semilla_kg', 'equipo_descripcion')
# Per kind of change, where the reason of the change that ended the version is kept.
_VERSION_REASON = {'reemplazo': 'sustituida_por', 'complecion': 'sustituida_por', 'restauracion': 'restauracion'}


def versions(tenant: str, record_type: str, entity_id: str) -> tuple[int, dict]:
    """Earlier versions of a record, the latest first; ``motivo`` is why that version stopped being the current one."""
    urn = record_urn(record_type, tenant, entity_id)
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s AND tenant_id = %s', (urn, tenant))
            current = cur.fetchone()
            if not current:
                raise RecordError(404, 'record_not_found')
            cur.execute(
                'SELECT version, estado, motivo, created_at, validacion_estado, validacion_detalle, campos_legales '
                'FROM cue_registro_siex_version WHERE urn = %s ORDER BY id DESC', (urn,))
            rows = cur.fetchall()
    finally:
        conn.close()
    out, withdrawal = [], (current.get('validacion_detalle') or {}).get('baja')
    for row in rows:
        detail, legal = row.get('validacion_detalle') or {}, row.get('campos_legales') or {}
        # A withdrawal ends a version, but its reason is written after the version is saved: it is on
        # the next one kept (the restoration's), or on the record while it is withdrawn.
        why = withdrawal if row['motivo'] == 'baja' else detail.get(_VERSION_REASON.get(row['motivo'], ''))
        withdrawal = detail.get('baja', withdrawal if row['motivo'] != 'baja' else None)
        item = {'version': row['version'], 'cambio': row['motivo'], 'hasta': row['created_at'].isoformat(timespec='seconds'),
                'motivo': why.get('motivo') if isinstance(why, dict) else None,
                'validacion_estado': row.get('validacion_estado'),
                'aplicador_nombre': (legal.get('aplicador') or {}).get('nombre'),
                'asesor_nombre': (legal.get('asesor') or {}).get('nombre')}
        item.update({k: legal.get(k) for k in _VERSION_FIELDS})
        out.append(item)
    return 200, {'id': urn, 'versiones': out}


def split_current(tenant: str, records: List[dict]) -> Tuple[List[dict], List[str]]:
    """Keep the broker records the ledger holds as `vigente`; return the rest's URNs.

    A record withdrawn whose broker delete failed, or a broker entity without a
    ledger row, must never reach a legal document: callers refuse when the second
    list is not empty.
    """
    urns = [r.get('id') for r in records if isinstance(r, dict) and r.get('id')]
    if not urns:
        return [], []
    try:
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT urn FROM cue_registro_siex WHERE tenant_id = %s AND estado = 'vigente' AND urn = ANY(%s)",
                    (tenant, urns),
                )
                current = {row['urn'] for row in cur.fetchall()}
        finally:
            conn.close()
    except psycopg2.Error as e:
        logger.exception('SIEX record ledger read failed')
        raise LedgerReadError(str(e)) from e
    kept = [r for r in records if isinstance(r, dict) and r.get('id') in current]
    return kept, sorted(set(urns) - current)


def require_current(tenant: str, treatments: List[dict], fertilizations: List[dict]) -> None:
    """Refuse (409) when any broker record is not `vigente` in the ledger."""
    _, stray = split_current(tenant, list(treatments) + list(fertilizations))
    if stray:
        logger.error('siex records out of sync with the ledger', extra={'tenant': tenant, 'urns': stray})
        raise RecordError(409, 'records_out_of_sync', urns=stray)


def without_seed_uses(tenant: str, treatments: List[dict]) -> Tuple[List[dict], List[str]]:
    """The treatments that are sprayings, and the URNs of the uses of treated seed left out.

    SIEX takes a use as `UsoSemillaTratada`, not as a treatment; until that is sent, no use goes in a
    submission. The broker record has no official attribute that tells them apart: the ledger does.
    """
    urns = [r.get('id') for r in treatments if isinstance(r, dict) and r.get('id')]
    if not urns:
        return list(treatments), []
    try:
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT urn, campos_legales->>'tipo' AS tipo FROM cue_registro_siex "
                    "WHERE tenant_id = %s AND urn = ANY(%s) AND campos_legales->>'tipo' = ANY(%s)",
                    (tenant, urns, [legal_copy.SEED_USE, *legal_copy.DIRECT_TYPES]),
                )
                found = cur.fetchall()
                uses = {row['urn'] for row in found if row['tipo'] == legal_copy.SEED_USE}
                # A record made in cue (seed or closed space) is no spraying either; never sent from here.
                direct = {row['urn'] for row in found if row['tipo'] != legal_copy.SEED_USE}
        finally:
            conn.close()
    except psycopg2.Error as e:
        logger.exception('SIEX record ledger read failed')
        raise LedgerReadError(str(e)) from e
    kept = [r for r in treatments if not (isinstance(r, dict) and r.get('id') in uses | direct)]
    return kept, sorted(uses)


def not_submittable(row: dict) -> List[str]:
    """Why a phytosanitary ledger row cannot be sent to SIEX (empty list = it can)."""
    legal = row.get('campos_legales')
    if not legal:
        return ['copia_legal_ausente']
    reasons = []
    if legal.get('version') != row.get('version'):
        reasons.append('copia_legal_desfasada')
    if row.get('validacion_estado') != 'valido':
        reasons.append(f"validacion_{row.get('validacion_estado') or 'ausente'}")
    reasons.extend(f'falta_{f}' for f in legal.get('faltan') or [])
    return reasons


def require_submittable(tenant: str, treatments: List[dict]) -> None:
    """Refuse (409) when a phytosanitary record is not `valido` with a complete, current legal copy.

    Recording never fails on the legal verdict (contract v2.2 §1); sending does.
    Fertilizations carry no verdict in v2.2 and are not gated here.
    """
    urns = [r.get('id') for r in treatments if isinstance(r, dict) and r.get('id')]
    if not urns:
        return
    try:
        conn = _conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT urn, version, validacion_estado, campos_legales FROM cue_registro_siex '
                    'WHERE tenant_id = %s AND urn = ANY(%s)',
                    (tenant, urns),
                )
                rows = {r['urn']: r for r in cur.fetchall()}
        finally:
            conn.close()
    except psycopg2.Error as e:
        logger.exception('SIEX record ledger read failed')
        raise LedgerReadError(str(e)) from e
    blocked = []
    for urn in sorted(set(urns)):
        reasons = not_submittable(rows[urn]) if urn in rows else ['sin_registro']
        if reasons:
            blocked.append({'id': urn, 'motivos': reasons})
    if blocked:
        logger.warning('siex records not submittable', extra={'tenant': tenant, 'n': len(blocked)})
        raise RecordError(409, 'record_not_submittable', registros=blocked)


# --- machine-readable register export (contract v2.2 §3.6) -------------------------------

EXPORT_MAX_DAYS = 366
# Fixed order: the annex of Reg. (UE) 2023/564 and part I.B of RD 1311/2012, plus the record state.
EXPORT_COLUMNS = (
    'registro_id', 'operacion_id', 'version', 'estado_registro', 'validacion_estado', 'validacion_causa',
    'validacion_motivos',
    'copia_legal', 'fecha', 'hora_inicio', 'zona_horaria', 'parcela_id', 'parcela_nombre', 'recintos_sigpac',
    'cultivo_eppo', 'cultivo_nombre', 'cultivo_fuente', 'situacion_tierra', 'bbch',
    'producto', 'numero_registro', 'dosis', 'unidad_dosis', 'superficie_tratada_ha', 'plaga',
    'aplicador_nombre', 'aplicador_carne_ropo', 'aplicador_declarado', 'equipo_roma', 'eficacia',
    'observaciones', 'faltan',
    # Appended (2026-12): what the rules did not judge, and the first harvest day the safety
    # interval allows while no harvest is recorded.
    'validacion_avisos', 'cosecha_no_antes_de',
    # Appended (2026-12): every SIGPAC enclosure of the parcel (`recintos_sigpac` holds the treated ones,
    # or `sin_indicar`), when the user confirmed them, and whether the treated area exceeds them.
    'recintos_parcela', 'recintos_confirmado_en', 'recintos_avisos',
    # Appended (2026-12): why and when a withdrawn record was withdrawn.
    'baja_motivo', 'baja_fecha',
    # Appended (2026-12): the rest of RD 1311/2012 annex III I.B (variety, total used, adviser) and the
    # applicator's NIF. The total is dose x treated area, empty when the dose is not per hectare.
    'cultivo_variedad', 'cantidad_total', 'cantidad_total_unidad', 'aplicador_nif',
    'asesor_nombre', 'asesor_nif', 'asesor_carne_ropo', 'asesor_validado_el',
    # Appended (2026-12): treated seed (RD 1311/2012 annex III I.B.e). A use of treated seed is a row of
    # its own (`tipo_registro`), with the sowing, the seed lot and the kilograms; a later treatment of the
    # crop names the treated seed it was sown with (`semilla_tratada`, "product (number)").
    'tipo_registro', 'siembra_id', 'semilla_lote', 'semilla_kg', 'semilla_numero_en_catalogo', 'semilla_tratada',
    # Appended (2026-12, PND-747/748): records made in cue without an operation, Reg. (UE) 2023/564 annex rows 3
    # and 2 (`tipo_registro` = `tratamiento_semilla` | `espacio_cerrado`): the quantity of seed treated, the
    # volume or surface of the space, the facility treated and the farm. Seed lot: `semilla_lote`.
    'cantidad_tratada', 'cantidad_tratada_unidad', 'volumen_m3', 'superficie_m2',
    'instalacion_id', 'instalacion_tipo', 'instalacion_nombre', 'explotacion_nombre',
    # Appended (2026-12, PND-581): where the facility or the farm is (art. 1.2), and what the record should state
    # and does not, worked out on reading (`plaga`, `cultivo_sin_eppo`); unlike `faltan` it holds nothing back.
    'instalacion_direccion', 'explotacion_direccion', 'avisos_registro',
    # Appended (2026-12, PND-581): the equipment of a record made in cue, when it has no ROMA number.
    'equipo_descripcion',
)

# Dose unit (lower case) -> unit of the total, and how many dose units make one of it.
_TOTAL_UNITS = {'l/ha': ('L', 1), 'ml/ha': ('L', 1000), 'kg/ha': ('kg', 1), 'g/ha': ('kg', 1000)}
# Seed and closed spaces: dose unit -> unit of the total, the field it multiplies and, for seed, what one unit of each
# quantity is worth in it. A pair not listed (a dose by weight of a number of seeds) has no total.
_DIRECT_TOTALS = {f'{name.lower()}/{per}': (name, field, worth) for name in ('L', 'kg') for per, field, worth in (
    ('m3', 'volumen_m3', None), ('m2', 'superficie_m2', None),
    ('kg', 'cantidad_tratada', {'kg': Decimal(1), 't': Decimal(1000)}),
    ('t', 'cantidad_tratada', {'kg': Decimal('0.001'), 't': Decimal(1)}),
    ('1000 seeds', 'cantidad_tratada', {'semillas': Decimal('0.001')}))}


def total_used(legal: dict) -> Tuple[Optional[float], Optional[str]]:
    """Kilograms or litres used in the whole treatment; (None, None) when the dose and the quantity do not multiply."""
    dose_unit = str(legal.get('unidad_dosis') or '').strip().lower()
    if legal.get('tipo') in (DIRECT_SEED, DIRECT_SPACE):
        unit, field, worth = _DIRECT_TOTALS.get(dose_unit, (None, None, None))
        factor = Decimal(1) if worth is None else worth.get(legal.get('unidad_cantidad'))
        dose, quantity = legal.get('dosis'), legal.get(field) if field else None
        if unit is None or factor is None or not dose or not quantity:
            return None, None
        return float(Decimal(str(dose)) * Decimal(str(quantity)) * factor), unit
    unit, divisor = _TOTAL_UNITS.get(dose_unit, (None, 1))
    dose, area = legal.get('dosis'), legal.get('superficie_tratada_ha')
    if unit is None or not dose or not area:
        return None, None
    return float(Decimal(str(dose)) * Decimal(str(area)) / divisor), unit


def _snap(snapshot: dict, name: str) -> Any:
    attr = (snapshot or {}).get(name)
    if isinstance(attr, dict):
        return attr.get('object', attr.get('value'))
    return attr


def _seed_text(seed: dict) -> str:
    number = seed.get('numero_registro')
    return f"{seed.get('producto') or ''} ({number})" if number else (seed.get('producto') or '')


def _export_row(r: dict) -> dict:
    legal = r['campos_legales']
    snap = r['snapshot'] or {}
    detail = r['validacion_detalle'] or {}
    row = dict.fromkeys(EXPORT_COLUMNS)
    row.update({
        'registro_id': r['urn'], 'operacion_id': r['operation_urn'], 'version': r['version'],
        'estado_registro': r['estado'], 'validacion_estado': r['validacion_estado'],
        'validacion_causa': detail.get('causa'), 'parcela_id': _snap(snap, 'hasAgriParcel'),
        # Rule ids only (stable, translatable); the long messages stay in the ledger.
        'validacion_motivos': [m.get('rule') for m in detail.get('motivos') or [] if isinstance(m, dict)] or None,
        'validacion_avisos': [a.get('rule') for a in detail.get('avisos') or [] if isinstance(a, dict)] or None,
        'cosecha_no_antes_de': next((a.get('cosecha_no_antes_de') for a in detail.get('avisos') or []
                                     if isinstance(a, dict) and a.get('rule') == 'plazo_seguridad_pendiente'), None),
    })
    baja = detail.get('baja') if r['estado'] == 'anulado' else None
    if isinstance(baja, dict):
        row.update({'baja_motivo': baja.get('motivo'), 'baja_fecha': baja.get('en')})
    if not legal:
        # Written by a cue without the legal copy: only what the broker record held.
        subtype = _snap(snap, 'subtype') or {}
        row.update({'copia_legal': 'ausente', 'fecha': _snap(snap, 'dt'), 'producto': _snap(snap, 'name'),
                    'numero_registro': subtype.get('code') if isinstance(subtype, dict) else None,
                    'dosis': _snap(snap, 'dose'), 'unidad_dosis': _snap(snap, 'measure'),
                    'superficie_tratada_ha': _snap(snap, 'surface'), 'plaga': _snap(snap, 'infection'),
                    'observaciones': _snap(snap, 'detail'), 'tipo_registro': 'tratamiento'})
        return row
    applicator = legal.get('aplicador') or {}
    row.update({k: legal.get(k) for k in (
        'hora_inicio', 'zona_horaria', 'parcela_nombre', 'recintos_sigpac', 'cultivo_eppo', 'cultivo_nombre', 'cultivo_fuente',
        'situacion_tierra', 'bbch', 'producto', 'numero_registro', 'dosis', 'unidad_dosis',
        'superficie_tratada_ha', 'plaga', 'aplicador_declarado', 'equipo_roma', 'eficacia', 'observaciones',
        'faltan')})
    candidates = legal.get('recintos_parcela') or []
    row.update({
        'recintos_parcela': [c.get('referencia') for c in candidates] or None,
        'recintos_confirmado_en': legal.get('recintos_confirmado_en'),
        'recintos_avisos': ['superficie_mayor_que_recintos'] if legal_copy.exceeds_enclosures(legal) else None,
        # JSON only (not a column): what the screen shows to choose the treated ones.
        'recintos_parcela_detalle': candidates,
        # JSON only, for the notebook's workbook: what the broker record was written with.
        'volumen_caldo_l_ha': _snap(snap, 'soup'), 'producto_lote': _snap(snap, 'batch'),
        'avisos_registro': legal_copy.notices(legal) or None,
    })
    row.update({'copia_legal': 'presente' if legal.get('version') == r['version'] else 'desfasada',
                'fecha': legal.get('dia'), 'aplicador_nombre': applicator.get('nombre'),
                'aplicador_carne_ropo': applicator.get('numero_carne_ropo'),
                'aplicador_nif': applicator.get('nif'), 'cultivo_variedad': legal.get('cultivo_variedad')})
    row['cantidad_total'], row['cantidad_total_unidad'] = total_used(legal)
    if legal.get('tipo') in (DIRECT_SEED, DIRECT_SPACE):
        facility = legal.get('instalacion') or {}
        row.update({'tipo_registro': legal['tipo'], 'semilla_lote': legal.get('lote'),
                    'cantidad_tratada': legal.get('cantidad_tratada'),
                    'cantidad_tratada_unidad': legal.get('unidad_cantidad'),
                    'volumen_m3': legal.get('volumen_m3'), 'superficie_m2': legal.get('superficie_m2'),
                    'instalacion_id': facility.get('id'), 'instalacion_tipo': facility.get('tipo'),
                    'instalacion_nombre': facility.get('nombre'),
                    'instalacion_direccion': place_text(facility) or None,
                    'explotacion_nombre': (legal.get('explotacion') or {}).get('nombre'),
                    'explotacion_direccion': place_text(legal.get('explotacion')) or None,
                    'equipo_descripcion': legal.get('equipo_descripcion')})
    elif is_seed_use_copy(legal):
        row.update({'tipo_registro': legal_copy.SEED_USE, 'siembra_id': legal.get('siembra_id'),
                    'semilla_lote': legal.get('lote'), 'semilla_kg': legal.get('cantidad_semilla_kg'),
                    'semilla_numero_en_catalogo': legal.get('numero_en_catalogo')})
    else:
        row['tipo_registro'] = 'tratamiento'
        row['semilla_tratada'] = [_seed_text(s) for s in legal.get('semilla_tratada') or []] or None
    adviser = legal.get('asesor') or {}
    row.update({'asesor_nombre': adviser.get('nombre'), 'asesor_nif': adviser.get('nif'),
                'asesor_carne_ropo': adviser.get('numero_carne_ropo'),
                'asesor_validado_el': legal.get('asesor_validado_el')})
    return row


def export_register(tenant: str, desde: date, hasta: date) -> List[dict]:
    """Phytosanitary register rows of a tenant between two local days, withdrawn ones with their state.

    Reads only cue's ledger: the legal copy as it was fixed, never the broker.
    """
    if hasta < desde:
        raise RecordError(400, 'export_range_invalid')
    if (hasta - desde).days + 1 > EXPORT_MAX_DAYS:
        raise RecordError(413, 'export_range_too_large', max_days=EXPORT_MAX_DAYS)
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT urn, operation_urn, version, estado, validacion_estado, validacion_detalle, "
                "campos_legales, snapshot, "
                "COALESCE(campos_legales->>'dia', snapshot->'dt'->>'value') AS dia "
                "FROM cue_registro_siex WHERE tenant_id = %s AND entity_type = 'AgriPhytosanitary' "
                "AND COALESCE(campos_legales->>'dia', snapshot->'dt'->>'value') BETWEEN %s AND %s "
                "ORDER BY dia, urn",
                (tenant, desde.isoformat(), hasta.isoformat()),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    return [_export_row(r) for r in rows]


USED_PRODUCTS_DAYS = 730
USED_PRODUCTS_LIMIT = 50


def used_products(tenant: str, today: date) -> List[dict]:
    """The products of the tenant's current records of the last two years, the latest first: one per registry
    number, or per name where the record has none. Reads only cue's ledger."""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT campos_legales->>'producto' AS producto, campos_legales->>'numero_registro' AS numero, "
                "campos_legales->>'dia' AS dia FROM cue_registro_siex "
                "WHERE tenant_id = %s AND entity_type = 'AgriPhytosanitary' AND estado = 'vigente' "
                "AND campos_legales->>'dia' >= %s ORDER BY dia DESC, urn",
                (tenant, (today - timedelta(days=USED_PRODUCTS_DAYS)).isoformat()),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    used: Dict[str, dict] = {}
    for r in rows:
        name, number = (r['producto'] or '').strip(), (r['numero'] or '').strip()
        if name:
            used.setdefault(number or name.casefold(), {'numero': number or None, 'nombre': name, 'ultimo_dia': r['dia']})
    return list(used.values())[:USED_PRODUCTS_LIMIT]


# A spraying in one of these has not been done yet, is being done, or never will be. Any other status
# but `completed` (the phone closes a session as `ended`) is work that finished without being completed.
_OPEN_STATUSES = frozenset({'planned', 'issued', 'incomplete', 'in_progress', 'paused', 'cancelled'})


def unregistered(tenant: str, desde: date, hasta: date) -> Dict[str, List[dict]]:
    """Sprayings and uses of treated seed of the period the register does not hold: ``sin_registrar``
    (completed, never recorded) and ``sin_completar`` (finished without completing). One without a day is
    listed in any period. A bare ``pesticide`` (not linked to a sowing) is not a use: never listed.

    SourceReadError when the broker or the ledger cannot be read: never a list that looks complete.
    """
    completed, unfinished = [], []
    ops = query_all(OPERATION_TYPE, tenant, {'q': f'operationType=="spraying"|operationType=="{legal_copy.SEED_USE_OPERATION}"'})
    for op in ops:
        if (_unwrap(op.get('operationType')) or '') != 'spraying' and not legal_copy.is_seed_use(op):
            continue
        status = _unwrap(op.get('status')) or ''
        if not status or status in _OPEN_STATUSES or _unwrap(op.get('isTemplate')) is True:
            continue
        day = _op_date(op)
        if status != 'completed':
            day = str(_unwrap(op.get('endDate')) or '')[:10] or day
        if day and not desde.isoformat() <= day <= hasta.isoformat():
            continue
        (completed if status == 'completed' else unfinished).append((day, status, op))
    recorded = _fetch_record_states(tenant, 'AgriPhytosanitary', [op['id'] for _, _, op in completed])
    pending = [entry for entry in completed if entry[2]['id'] not in recorded]
    names = {}
    if pending or unfinished:
        names = {p.get('id'): _unwrap(p.get('name')) for p in query_all('AgriParcel', tenant)}

    def rows(entries: list) -> List[dict]:
        out = []
        for day, status, op in sorted(entries, key=lambda e: (e[0], e[2]['id'])):
            parcel = _operation_parcel(op)
            seed_use = legal_copy.is_seed_use(op)
            out.append({'operacion_id': op['id'], 'fecha': day or None, 'estado': status,
                        'parcela_id': parcel or None, 'parcela_nombre': names.get(parcel) or None,
                        'producto': _unwrap(op.get('productName')) or None,
                        'tipo': legal_copy.SEED_USE if seed_use else 'tratamiento',
                        'siembra_id': legal_copy.relationship(op, 'hasSowingOperation') if seed_use else None})
        return out
    return {'sin_registrar': rows(pending), 'sin_completar': rows(unfinished)}


_FORMULA_START = ('=', '+', '-', '@', '\t', '\r')


# The register file is read by an inspector: the grades as the screens show them. A free text stays as it is.
_EFFICACY_TEXT = {'good': 'Buena', 'fair': 'Regular', 'poor': 'Mala'}


def csv_row(row: dict) -> List[str]:
    """The cells of one register row, in the order of ``EXPORT_COLUMNS``."""
    shown = dict(row, eficacia=_EFFICACY_TEXT.get(row.get('eficacia'), row.get('eficacia')))
    return [csv_cell(shown[c]) for c in EXPORT_COLUMNS]


def csv_cell(value: Any) -> str:
    """Text of one CSV cell; text that a spreadsheet would run as a formula is quoted with '."""
    if value is None:
        return ''
    if isinstance(value, list):
        value = '|'.join(str(v) for v in value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        value = str(value)
        if value.startswith(_FORMULA_START):
            return "'" + value
        return value
    return str(value)


def withdrawn_snapshots(tenant: str, record_type: str, parcel_urn: str = '') -> list:
    """Withdrawn records of a type (optionally of one parcel), for listings that ask for them."""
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
    out = []
    for r in rows:
        snap = r['snapshot'] or {}
        if parcel_urn and (snap.get('hasAgriParcel') or {}).get('object') != parcel_urn:
            continue
        out.append({'id': r['urn'], 'type': record_type, 'estado': 'anulado', 'version': r['version'], **snap})
    return out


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
