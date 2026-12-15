"""Records made in cue without a field operation (Reg. (UE) 2023/564, annex rows 2 and 3).

Contract PND-747/748 (internal docs, 2026-12-14), approach A:
- Row 3, treatment of seed on the farm (``semilla``), and row 2, treatment of a closed space (``espacio``: a store,
  an empty grain store or a permanent greenhouse, Reg. (CE) 1107/2009 art. 3.27). Neither happens on a parcel, so
  neither is an AgriParcelOperation: cue writes the official AgriPhytosanitary and its ledger row itself
  (``origen='directo'``, no operation; migration 013).
- The broker gets only official attributes the platform context already maps, with the meaning they have today.
  The quantity treated, the volume or surface treated and the greenhouse have no official term: they live in the
  legal copy only, as the kilograms of a use of treated seed do (``build_seed_use_attrs``).
- The caller sends a key (``clave``, a UUID made when the form opens): the record id derives from it, so a retry
  maps to the same record. The same key with another body is a conflict, never a second record.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psycopg2.extras

from . import legal_copy
from . import siex_records as sr
from .notebook_aggregator import DIRECT_SEED, DIRECT_SPACE
from .orion_client import OrionReadError, _property, _relationship, get_entity_by_uri, query_all

logger = logging.getLogger(__name__)

RECORD_TYPE = 'AgriPhytosanitary'
SEED = 'semilla'
SPACE = 'espacio'
# The legal copy's ``tipo`` and the record id's prefix, per kind.
COPY_TYPE = {SEED: DIRECT_SEED, SPACE: DIRECT_SPACE}
ID_PREFIX = {SEED: 'seedtreat', SPACE: 'space'}
COPY_TYPES = frozenset(COPY_TYPE.values())

# Dose units (annex: kg or l of product per m3 or m2; per kg, t or number of seeds).
SPACE_UNITS_VOLUME = ('L/m3', 'kg/m3')
SPACE_UNITS_SURFACE = ('L/m2', 'kg/m2')
SEED_UNITS = ('L/kg', 'kg/kg', 'L/t', 'kg/t', 'L/1000 seeds', 'kg/1000 seeds')
SEED_QUANTITY_UNITS = ('kg', 't', 'semillas')

FACILITY_TYPES = ('Building', 'AgriGreenhouse')
TEXT_MAX = 200
_DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')
# ASSUMPTION: no treatment recorded today happened before 2000; an earlier day is a typing mistake.
EARLIEST_DAY = date(2000, 1, 1)
EFFICACY = ('good', 'fair', 'poor')  # as field operations states it on a spraying
# The fields and the completion this backend takes: a screen published before it offers none of them, since an
# older backend ignores without a word what it does not know.
FORM_FIELDS = ('plaga', 'equipo_roma', 'equipo_descripcion', 'eficacia', 'completar')
COMPLETION_REASON = 'completado'  # a fixed reason, translated by the screen
# What a request carries that is not the record itself: never part of its fingerprint.
_REQUEST_ONLY = ('reemplazar', 'motivo', 'usuario')


def is_direct_copy(legal: Optional[dict]) -> bool:
    return (legal or {}).get('tipo') in COPY_TYPES


# --- validation --------------------------------------------------------------------------------

def _err(code: str, status: int = 422, **extra) -> sr.RecordError:
    return sr.RecordError(status, code, **extra)


def _text(body: dict, field: str, *, required: bool = False, code: Optional[str] = None) -> Optional[str]:
    raw = body.get(field)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if required:
            raise _err(code or f'{field}_required')
        return None
    if not isinstance(raw, str) or len(raw.strip()) > TEXT_MAX:
        raise _err(f'{field}_invalid', max_length=TEXT_MAX)
    return raw.strip()


def _positive(body: dict, field: str, *, required: bool = True) -> Optional[float]:
    raw = body.get(field)
    if raw is None and not required:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not (0 < raw <= 1e9):
        raise _err(f'{field}_invalid')
    return raw


def _efficacy(body: dict) -> Optional[str]:
    value = _text(body, 'eficacia')
    if value is not None and value not in EFFICACY:
        raise _err('eficacia_invalid', allowed=list(EFFICACY))
    return value


def _equipment(body: dict) -> dict:
    """The ROMA number, or a description for equipment without one: never a description passed off as a number."""
    roma, described = _text(body, 'equipo_roma'), _text(body, 'equipo_descripcion')
    if roma and described:
        raise _err('equipo_roma_o_descripcion')
    return {'equipo_roma': roma, 'equipo_descripcion': described}


def _key(body: dict) -> str:
    """The caller's key: a UUID in its canonical text form, nothing else."""
    raw = body.get('clave')
    try:
        key = str(uuid.UUID(raw)) if isinstance(raw, str) else None
    except ValueError:
        key = None
    if key is None or key != raw.lower():
        raise _err('clave_invalid', 400)
    return key


def _day(body: dict) -> str:
    raw = body.get('dia')
    if not isinstance(raw, str) or not _DAY.match(raw):
        raise _err('dia_invalid')
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        raise _err('dia_invalid')
    # A day of margin: the day at the farm may already be the next one in UTC (as complete_adviser).
    if day < EARLIEST_DAY or day > datetime.now(timezone.utc).date() + timedelta(days=1):
        raise _err('dia_invalid', earliest=EARLIEST_DAY.isoformat())
    return raw


def fingerprint(body: dict) -> str:
    """sha256 of the request as the record (sorted keys; request-only fields and empty values left out)."""
    kept = {k: v for k, v in body.items() if k not in _REQUEST_ONLY and v not in (None, '')}
    return hashlib.sha256(json.dumps(kept, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --- sources -------------------------------------------------------------------------------------

def _read(tenant: str, urn: Any, missing: str) -> dict:
    """An entity of the tenant by URN: absent = 422 ``missing``, unreadable = 503."""
    if not isinstance(urn, str) or not urn.startswith('urn:ngsi-ld:'):
        raise _err(missing)
    status, entity = get_entity_by_uri(tenant, urn)
    if status == 404:
        raise _err(missing)
    if status != 200 or not isinstance(entity, dict):
        raise OrionReadError(urn.split(':')[2] if urn.count(':') >= 3 else 'entity', status, entity)
    return entity


def _place(entity: dict) -> dict:
    """Name, address and point of a facility or farm, frozen (art. 1.2: how the place is determined)."""
    address = legal_copy._plain(legal_copy._attr(entity, 'address'))
    location = legal_copy._plain(legal_copy._attr(entity, 'location'))
    return {'id': entity.get('id'), 'tipo': entity.get('type'),
            'nombre': legal_copy._text(legal_copy._attr(entity, 'name')),
            'direccion': address if isinstance(address, dict) else None,
            'ubicacion': location if isinstance(location, dict) else None}


def _facility(tenant: str, urn: Any) -> dict:
    entity = _read(tenant, urn, 'instalacion_not_found')
    if entity.get('type') not in FACILITY_TYPES:
        raise _err('instalacion_invalid', allowed=list(FACILITY_TYPES))
    place = _place(entity)
    category = legal_copy._plain(legal_copy._attr(entity, 'category'))
    place['categoria'] = category if isinstance(category, list) else ([category] if category else None)
    area = legal_copy._plain(legal_copy._attr(entity, 'area'))
    place['area_m2'] = area if isinstance(area, (int, float)) and not isinstance(area, bool) else None
    return place


def _mapa_crops(code: Optional[str] = None) -> List[dict]:
    """Crops of the MAPA catalogue (name and EPPO codes); one code, or all of them by name."""
    conn = sr._conn()
    try:
        with conn.cursor() as cur:
            if code is None:
                cur.execute('SELECT codigo_cultivo, nombre, tipo, eppo FROM cue_cultivo_mapa ORDER BY nombre, codigo_cultivo')
            else:
                cur.execute('SELECT codigo_cultivo, nombre, tipo, eppo FROM cue_cultivo_mapa WHERE codigo_cultivo = %s',
                            (code,))
            return [dict(r) for r in cur.fetchall()]
    except psycopg2.Error as exc:
        logger.exception('MAPA crop read failed')
        raise sr.RecordError(503, 'ledger_unavailable') from exc
    finally:
        conn.close()


def _crop(tenant: str, body: dict) -> dict:
    """The crop: one of the MAPA catalogue (its name and the EPPO code chosen), an AgriCrop of the tenant
    (linked), or a name (free text, flagged without a code)."""
    code = body.get('cultivo_mapa')
    if code not in (None, ''):
        found = _mapa_crops(code) if isinstance(code, str) else []
        eppo = body.get('cultivo_eppo')
        codes = (found[0]['eppo'] or []) if found else []
        if not found or (eppo not in (None, '') and eppo not in codes) or (eppo in (None, '') and len(codes) > 1):
            raise _err('cultivo_not_found')
        chosen = eppo if eppo not in (None, '') else (codes[0] if codes else None)
        return {'cultivo_ref': None, 'cultivo_eppo': chosen, 'cultivo_fuente': 'catalogo_mapa',
                'cultivo_codigo_mapa': code, 'cultivo_nombre': found[0]['nombre']}
    ref = body.get('cultivo_ref')
    if ref not in (None, ''):
        crop = _read(tenant, ref, 'cultivo_not_found')
        if crop.get('type') != 'AgriCrop':
            raise _err('cultivo_not_found')
        eppo, source = legal_copy.crop_code(crop)
        return {'cultivo_ref': ref, 'cultivo_eppo': eppo, 'cultivo_fuente': source,
                'cultivo_nombre': legal_copy._text(legal_copy._attr(crop, 'name'))}
    return {'cultivo_ref': None, 'cultivo_eppo': None, 'cultivo_fuente': None,
            'cultivo_nombre': _text(body, 'cultivo_nombre')}


# --- legal copy -------------------------------------------------------------------------------

def _copy(cur, tenant: str, kind: str, key: str, body: dict, version: int, previous: Optional[dict]) -> dict:
    number = _text(body, 'numero_registro')
    copy: Dict[str, Any] = {
        'tipo': COPY_TYPE[kind],
        'version': version,
        'dia': _day(body),
        'producto': _text(body, 'producto', required=True),
        'numero_registro': number,
        'numero_en_catalogo': sr._in_catalogue(cur, number),
        'dosis': _positive(body, 'dosis'),
        'unidad_dosis': body.get('unidad_dosis'),
        'plaga': _text(body, 'plaga'),
        **_equipment(body),
        'eficacia': _efficacy(body),
        'observaciones': _text(body, 'observaciones'),
        # Kept from the first request through every version: a retry of it is recognised.
        'clave_alta': key,
        'huella_alta': (previous or {}).get('huella_alta') or fingerprint(body),
    }
    # As in a spraying's copy: the applicator master row (its ROPO card), frozen.
    copy['aplicador'] = sr._applicator(cur, tenant, sr._check_applicator(cur, tenant, body.get('aplicador_id')))

    if kind == SEED:
        if copy['unidad_dosis'] not in SEED_UNITS:
            raise _err('unidad_dosis_invalid', allowed=list(SEED_UNITS))
        copy['cantidad_tratada'] = _positive(body, 'cantidad_tratada')
        if body.get('unidad_cantidad') not in SEED_QUANTITY_UNITS:
            raise _err('unidad_cantidad_invalid', allowed=list(SEED_QUANTITY_UNITS))
        copy['unidad_cantidad'] = body['unidad_cantidad']
        copy['lote'] = _text(body, 'lote')
        crop = _crop(tenant, body)
        if not (crop['cultivo_ref'] or crop['cultivo_nombre']):
            raise _err('cultivo_required')
        copy.update(crop)
        if body.get('explotacion_id') in (None, ''):
            raise _err('explotacion_required')
        farm = _read(tenant, body['explotacion_id'], 'explotacion_not_found')
        if farm.get('type') != 'AgriFarm':
            raise _err('explotacion_not_found')
        copy['explotacion'] = _place(farm)
    else:
        volume = _positive(body, 'volumen_m3', required=False)
        surface = _positive(body, 'superficie_m2', required=False)
        if (volume is None) == (surface is None):
            raise _err('volumen_o_superficie')
        allowed = SPACE_UNITS_VOLUME if volume is not None else SPACE_UNITS_SURFACE
        if copy['unidad_dosis'] not in allowed:
            raise _err('unidad_dosis_invalid', allowed=list(allowed))
        copy['volumen_m3'], copy['superficie_m2'] = volume, surface
        crop = _crop(tenant, body)
        copy.update(crop)
        copy['situacion_tierra'] = _text(body, 'situacion_tierra')
        if not (crop['cultivo_ref'] or crop['cultivo_nombre'] or copy['situacion_tierra']):
            raise _err('cultivo_o_situacion_required')
        copy['bbch'] = _text(body, 'bbch')
        copy['instalacion'] = _facility(tenant, body.get('instalacion_id'))
    copy['faltan'] = legal_copy.missing(copy)
    return copy


def build_attrs(copy: dict) -> dict:
    """The official record: only attributes the platform context maps to their official IRI, meaning what they
    mean on the other AgriPhytosanitary records (``surface`` is hectares there: not used)."""
    attrs: dict = {}
    sr._put(attrs, 'name', copy['producto'])
    sr._put(attrs, 'subtype', sr._subtype({'numero_registro': copy['numero_registro'], 'producto': copy['producto']}))
    sr._put(attrs, 'dose', sr._num_text(copy['dosis']))
    sr._put(attrs, 'measure', copy['unidad_dosis'])
    sr._put(attrs, 'dt', copy['dia'])
    sr._put(attrs, 'batch', copy.get('lote'))
    sr._put(attrs, 'infection', copy.get('plaga'))
    if copy.get('equipo_roma'):
        attrs['machine'] = _property([{'idmachine': copy['equipo_roma']}])
    attrs.update(sr._assessment_attrs({'eficacia': copy.get('eficacia'), 'notas': copy.get('observaciones')}))
    if copy.get('cultivo_ref'):
        attrs['hasAgriCrop'] = _relationship(copy['cultivo_ref'])
    facility = copy.get('instalacion') or {}
    if facility.get('tipo') == 'Building':
        attrs['hasBuilding'] = _relationship(facility['id'])
    return attrs


# --- service -----------------------------------------------------------------------------------

def register_direct(tenant: str, body: Any, usuario: Optional[str]) -> tuple[int, dict]:
    """Record one treatment of seed or of a closed space; with ``reemplazar`` and ``motivo``, replace it."""
    if not isinstance(body, dict):
        raise _err('body_invalid', 400)
    key = _key(body)
    kind = body.get('tipo')
    if not isinstance(kind, str) or kind not in COPY_TYPE:
        raise _err('tipo_invalid', 400, allowed=list(COPY_TYPE))
    entity_id = f'{ID_PREFIX[kind]}-{key}'
    urn = sr.record_urn(RECORD_TYPE, tenant, entity_id)
    replace = body.get('reemplazar') is True
    correction = sr._movement(body.get('motivo'), usuario) if replace else None

    conn = sr._conn()
    try:
        with conn:
            with conn.cursor() as cur:
                # FOR UPDATE locks nothing while the row does not exist yet: two identical requests at once
                # would both reach the INSERT. One lock per key, released at commit, puts them in line.
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (urn,))
                row = sr._ledger_row(cur, urn, tenant)
                if row and row['estado'] == 'anulado':
                    raise sr.RecordError(410, 'record_withdrawn', id=urn, estado='anulado')
                held = (row or {}).get('campos_legales') or {}
                if row and not replace:
                    if held.get('huella_alta') != fingerprint(body):
                        raise sr.RecordError(409, 'record_key_conflict', id=urn)
                    return 200, {'id': urn, 'estado': row['estado'], 'version': row['version'], 'created': False,
                                 'faltan': held.get('faltan', [])}
                if replace and not row:
                    raise sr.RecordError(404, 'record_not_found', id=urn)
                if row:
                    locked = sr._locking_submission(cur, urn)
                    if locked:
                        raise sr.RecordError(409, 'record_in_submission', id=urn, estado_envio=locked)

                # Every read and check happens before the first write.
                version = (row['version'] + 1) if row else 1
                legal = _copy(cur, tenant, kind, key, body, version, held if row else None)
                attrs = build_attrs(legal)
                aplicador_id = (legal.get('aplicador') or {}).get('id')

                if row:
                    if sr._unchanged(row, attrs, legal, aplicador_id):
                        return 200, {'id': urn, 'estado': 'vigente', 'version': row['version'], 'created': False,
                                     'sin_cambios': True, 'faltan': held.get('faltan', [])}
                    replaced = dict(row, validacion_detalle=dict(row.get('validacion_detalle') or {},
                                                                 sustituida_por=correction))
                    sr._save_version(cur, replaced, 'reemplazo')
                    cur.execute(
                        'UPDATE cue_registro_siex SET snapshot = %s, aplicador_id = %s, version = version + 1, '
                        'campos_legales = %s WHERE urn = %s RETURNING version',
                        (psycopg2.extras.Json(attrs), aplicador_id, sr._json(legal), urn),
                    )
                    version = cur.fetchone()['version']
                    sr._broker_overwrite(RECORD_TYPE, tenant, entity_id, attrs, set(row['snapshot'] or {}) - set(attrs))
                    logger.info('direct record replaced', extra={'tenant': tenant, 'urn': urn, 'version': version,
                                                                 'user': usuario})
                    return 200, {'id': urn, 'estado': 'vigente', 'version': version, 'created': False,
                                 'faltan': legal['faltan']}

                # The ledger row first, the broker second, one transaction: a broker failure leaves no row,
                # and a retry with the same key overwrites a broker entity left by a failed commit.
                cur.execute(
                    'INSERT INTO cue_registro_siex (urn, tenant_id, entity_type, operation_urn, origen, aplicador_id, '
                    'snapshot, campos_legales) VALUES (%s, %s, %s, NULL, %s, %s, %s, %s) ON CONFLICT (urn) DO NOTHING',
                    (urn, tenant, RECORD_TYPE, 'directo', aplicador_id, psycopg2.extras.Json(attrs), sr._json(legal)),
                )
                if cur.rowcount == 0:
                    raise sr.RecordError(409, 'record_key_conflict', id=urn)  # a concurrent request took the key
                outcome = sr._broker_create(RECORD_TYPE, tenant, entity_id, attrs)
                logger.info('direct record created', extra={'tenant': tenant, 'urn': urn, 'tipo': legal['tipo'],
                                                            'broker': outcome, 'user': usuario})
                return 201, {'id': urn, 'estado': 'vigente', 'version': 1, 'created': True, 'faltan': legal['faltan']}
    finally:
        conn.close()


def _named_applicator(tenant: str, raw: Any) -> dict:
    """A row of the tenant's applicator master, frozen. Active or not: who treated may have left since."""
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise _err('aplicador_id_invalid', 400)
    conn = sr._conn()
    try:
        with conn.cursor() as cur:
            found = sr._applicator(cur, tenant, raw)
    finally:
        conn.close()
    if not found:
        raise _err('aplicador_not_found')
    return found


def complete_direct(tenant: str, entity_id: str, body: Any, usuario: Optional[str]) -> tuple[int, dict]:
    """Fill what a record made in cue lacks: applicator, pest, equipment; and its efficacy, known later.

    Only gaps: a stated applicator, pest or equipment is changed by withdrawing the record and making it again.
    The efficacy may be corrected. ``version`` is the one the caller saw: a record changed since is a conflict."""
    if not isinstance(body, dict):
        raise _err('body_invalid', 400)
    seen = body.get('version')
    if isinstance(seen, bool) or not isinstance(seen, int):
        raise _err('version_invalid', 400)
    changes: Dict[str, Any] = {k: v for k, v in (('plaga', _text(body, 'plaga')), ('eficacia', _efficacy(body)),
                                                 *_equipment(body).items()) if v}
    if body.get('aplicador_id') not in (None, ''):
        changes['aplicador'] = _named_applicator(tenant, body['aplicador_id'])
    if not changes:
        raise _err('nothing_to_complete', 400)

    def change(legal: dict, urn: str) -> Optional[dict]:
        if not is_direct_copy(legal):
            raise _err('not_a_direct_record', id=urn)
        new = {k: v for k, v in changes.items()
               if ((legal.get(k) or {}).get('id') != v['id'] if k == 'aplicador' else legal.get(k) != v)}
        stated = [k for k in new if k != 'eficacia' and legal.get(k)]
        if any(k.startswith('equipo_') for k in new) and (legal.get('equipo_roma') or legal.get('equipo_descripcion')):
            stated.append('equipo')
        if stated:
            raise _err('field_already_stated', 409, id=urn, campos=sorted(set(stated)))
        return new or None

    return sr._complete(tenant, entity_id, change, 'direct', trace=sr._movement(COMPLETION_REASON, usuario),
                        seen=seen, attrs_of=build_attrs)


# --- what the form offers ----------------------------------------------------------------------

def _summary_place(entity: dict) -> dict:
    place = _place(entity)
    category = legal_copy._plain(legal_copy._attr(entity, 'category'))
    return {'id': place['id'], 'tipo': place['tipo'], 'nombre': place['nombre'],
            'categoria': category if isinstance(category, list) else ([category] if category else [])}


def options(tenant: str) -> tuple[int, dict]:
    """The tenant's facilities and farms, and its catalogue crops (one per species, not those of a parcel)."""
    facilities = [_summary_place(e) for t in FACILITY_TYPES for e in query_all(t, tenant) if isinstance(e, dict)]
    farms = [{'id': e.get('id'), 'nombre': legal_copy._text(legal_copy._attr(e, 'name'))}
             for e in query_all('AgriFarm', tenant) if isinstance(e, dict)]
    # The MAPA crop list (the one the authorisations name), one entry per EPPO code: a parcel's AgriCrop is a
    # season of one parcel, never the crop of a seed lot or of a store.
    crops = [{'codigo': c['codigo_cultivo'], 'nombre': c['nombre'], 'tipo': c['tipo'], 'eppo': eppo}
             for c in _mapa_crops() for eppo in (c['eppo'] or [None])]
    by_name = lambda item: (item.get('nombre') or '').lower()  # noqa: E731
    return 200, {'campos': list(FORM_FIELDS), 'instalaciones': sorted(facilities, key=by_name), 'explotaciones': sorted(farms, key=by_name),
                 'cultivos': sorted(crops, key=by_name),
                 'unidades': {'semilla': {'dosis': list(SEED_UNITS), 'cantidad': list(SEED_QUANTITY_UNITS)},
                              'espacio': {'volumen': list(SPACE_UNITS_VOLUME),
                                          'superficie': list(SPACE_UNITS_SURFACE)}}}
