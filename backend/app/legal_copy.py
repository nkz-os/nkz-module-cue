"""Legal copy of a phytosanitary record (Reg. (UE) 2023/564, annex), fixed when the record is made.

The broker holds the official AgriPhytosanitary; the facts the annex asks for and SDM has no
attribute for (local day and start hour, the crop of that day, BBCH, SIGPAC enclosures) are
frozen here, in cue's ledger, so the register never changes when the operation or the crop do.
Contract v2.2 (internal docs), §2.1, §2.3, §3.1, §3.5.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, List, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .notebook_aggregator import DIRECT_SEED, DIRECT_SPACE, SEED_USE, spraying_fields

logger = logging.getLogger(__name__)

USER_TIME = 'user'
NOT_AVAILABLE = 'no_disponible'
# The parcel touches several SIGPAC enclosures and nobody has said which ones were treated.
NOT_STATED = 'sin_indicar'
# TRANSITION: same rule as nkz-platform-sdk ``crops.eppo_of`` (cue does not depend on the SDK yet).
_EPPO_APP_SUFFIX = ':eppo-gd'
_EPPO_CODE = re.compile(r'^[A-Z0-9]{5,6}$')

# Required by the annex; hour and BBCH are "where relevant", SIGPAC "when available".
REQUIRED = ('numero_registro', 'dosis', 'superficie_tratada_ha', 'cultivo_o_situacion')

# A use of treated seed (``SEED_USE``; RD 1311/2012 annex III I.B.e): one per product, linked to its sowing.
SEED_USE_OPERATION = 'pesticide'
# Required for a use: the product's number, the seed lot, the kilograms sown and the crop.
SEED_USE_REQUIRED = ('numero_registro', 'lote', 'cantidad_semilla_kg', 'cultivo')
# The MAPA register of plant protection products, as the platform SDK names its AgriApp.
_MAPA_APP_SUFFIX = ':mapa-rpf'
_CROP_PROTECTION = 'cropProtection'


class LegalCopyError(Exception):
    """A source of the legal copy could not be read: no copy is made from a partial read."""

    def __init__(self, code: str, status: int = 503, **extra: Any):
        super().__init__(code)
        self.code, self.status, self.extra = code, status, extra


# --- tolerant readers (any spelling; a value or a one-element list) ---------------

def local_name(key: str) -> str:
    return key.rsplit('/', 1)[-1].rsplit('#', 1)[-1].rsplit(':', 1)[-1]


def _attr(entity: dict, *terms: str) -> Any:
    for term in terms:
        if term in entity:
            return entity[term]
    for key, value in entity.items():
        if isinstance(key, str) and local_name(key) in terms:
            return value
    return None


def _plain(node: Any) -> Any:
    """Value of an attribute node (normalized or keyValues, ``@value`` typed literals)."""
    if isinstance(node, list) and len(node) == 1:
        node = node[0]
    if isinstance(node, dict):
        if '@value' in node:
            return node['@value']
        if 'value' in node:
            return _plain(node['value'])
        if 'object' in node:
            return _plain(node['object'])
    return node


def _text(node: Any) -> Optional[str]:
    value = _plain(node)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def relationship(entity: dict, *terms: str) -> Optional[str]:
    """Object of a relationship; None when absent. Several objects are ambiguous: None, logged."""
    raw = _attr(entity, *terms)
    if raw is None:
        return None
    value = _plain(raw)
    if isinstance(value, list):
        objects = [o for o in (_plain(v) for v in value) if isinstance(o, str) and o]
        if len(objects) != 1:
            logger.warning('relationship with several objects ignored', extra={'terms': terms, 'n': len(objects)})
            return None
        value = objects[0]
    return value if isinstance(value, str) and value else None


def eppo_of(crop: dict) -> Optional[str]:
    """EPPO code from ``relatedSource`` (one object or a list), never from the entity id."""
    source = _attr(crop, 'relatedSource')
    if isinstance(source, dict) and 'value' in source and 'applicationEntityId' not in source:
        source = source['value']
    for item in source if isinstance(source, list) else [source]:
        if isinstance(item, dict) and 'value' in item and 'applicationEntityId' not in item:
            item = item['value']
        if not isinstance(item, dict):
            continue
        app = _text(item.get('application'))
        if app is not None and not app.endswith(_EPPO_APP_SUFFIX):
            continue
        code = _text(item.get('applicationEntityId'))
        if code and '://' not in code and _EPPO_CODE.match(code.upper()):
            return code.upper()
    return None


# --- day and hour --------------------------------------------------------------------

_TZ_TERMS = ('timeZone',)


def parcel_zone(parcel: Optional[dict]) -> Optional[ZoneInfo]:
    """The parcel's IANA zone, or None when it is missing or unusable (then the hour is unknown)."""
    if not parcel:
        return None
    name = _text(_attr(parcel, *_TZ_TERMS))
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning('parcel time zone not usable', extra={'parcel': parcel.get('id'), 'zone': name})
        return None


def _instant(raw: Any) -> Optional[datetime]:
    text = _text(raw)
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def is_user_time(op: dict) -> bool:
    return _text(_attr(op, 'timeSource')) == USER_TIME


def day_and_hour(op: dict, zone: Optional[ZoneInfo]) -> tuple[Optional[str], Optional[str]]:
    """(local day, local start hour HH:MM or None) — the rule of field-ops ``spray_time.operation_day``.

    With ``timeSource = "user"`` and the parcel zone: the local date and hour of startedAt.
    Otherwise the day is the date of endedAt, then of startedAt, and the hour is unknown.
    """
    if zone is not None and is_user_time(op):
        started = _instant(_attr(op, 'startedAt'))
        if started is not None:
            local = started.astimezone(zone)
            return local.date().isoformat(), local.strftime('%H:%M')
    for term in ('endedAt', 'startedAt'):
        stamp = _text(_attr(op, term))
        if stamp and len(stamp) >= 10:
            return stamp[:10], None
    return None, None


# --- SIGPAC enclosures -----------------------------------------------------------------

def parcel_enclosures(enclosures: Optional[Iterable[dict]], parcel: Optional[dict]) -> List[dict]:
    """The SIGPAC enclosures of the parcel, one per reference: never a statement of which were treated.

    Sources, first one that gives any: the declared ``SigpacEnclosure`` entities, the parcel's
    ``sigpacReference``, the parcel's ``sigpacEnclosures`` (computed from its geometry).
    """
    refs = [_text(_attr(e, 'sigpacReference')) for e in (enclosures or [])]
    if not any(refs) and parcel:
        raw = _plain(_attr(parcel, 'sigpacReference'))
        refs = [_text(v) for v in (raw if isinstance(raw, list) else [raw])]
    if any(refs):
        return [{'referencia': r} for r in sorted({r for r in refs if r})]
    raw = _plain(_attr(parcel, 'sigpacEnclosures')) if parcel else None
    found = {}
    for item in raw if isinstance(raw, list) else [raw]:
        if not isinstance(item, dict):
            continue
        ref = _text(_attr(item, 'reference'))
        if ref:
            found.setdefault(ref, {
                'referencia': ref,
                'solape_ha': _plain(_attr(item, 'overlapAreaHa')),
                'uso': _text(_attr(item, 'sigpacUse')),
                'consultado': _text(_attr(item, 'retrievedAt')),
            })
    return [found[r] for r in sorted(found)]


def treated_enclosures(candidates: List[dict], confirmed: Optional[Iterable[str]] = None) -> Any:
    """The treated enclosures: the only one, the confirmed ones, or why they are not known."""
    refs = [c['referencia'] for c in candidates]
    if not refs:
        return NOT_AVAILABLE
    if len(refs) == 1:
        return refs
    chosen = sorted(set(confirmed or ()))
    # A confirmation that names an enclosure the parcel no longer has says nothing about this parcel.
    return chosen if chosen and set(chosen) <= set(refs) else NOT_STATED


def confirmed_enclosures(copy: dict, parcel_id: Optional[str]) -> Optional[List[str]]:
    """The selection the user confirmed on an earlier version of this record, for the same parcel."""
    refs = copy.get('recintos_sigpac')
    if copy.get('recintos_confirmado_en') and copy.get('parcela_id') == parcel_id and isinstance(refs, list):
        return refs
    return None


def exceeds_enclosures(copy: dict) -> bool:
    """More hectares treated than the treated enclosures cover of the parcel (when all are known)."""
    refs, area = copy.get('recintos_sigpac'), copy.get('superficie_tratada_ha')
    if not isinstance(refs, list) or not isinstance(area, (int, float)):
        return False
    overlap = {c['referencia']: c.get('solape_ha') for c in copy.get('recintos_parcela') or []}
    areas = [overlap.get(r) for r in refs]
    if not areas or not all(isinstance(a, (int, float)) for a in areas):
        return False
    return area > sum(areas) + 0.01  # hectares are shown with two decimals


# --- the copy ----------------------------------------------------------------------------

# Records made in cue without an operation (PND-747/748): their own list (``direct_records`` builds them).
DIRECT_TYPES = (DIRECT_SEED, DIRECT_SPACE)


def missing_direct(copy: dict) -> List[str]:
    """What a treatment of seed or of a closed space lacks to be sent: a warning, never a block to record."""
    out = [] if copy.get('numero_registro') else ['numero_registro']
    if not copy.get('aplicador'):
        out.append('aplicador')
    return out


def missing(copy: dict) -> List[str]:
    if copy.get('tipo') == SEED_USE:
        return missing_seed_use(copy)
    if copy.get('tipo') in DIRECT_TYPES:
        return missing_direct(copy)
    out = []
    if not copy.get('numero_registro'):
        out.append('numero_registro')
    if copy.get('dosis') in (None, 0, 0.0):
        out.append('dosis')
    elif not copy.get('unidad_dosis'):
        out.append('unidad_dosis')  # a dose without its unit is not the annex's kg or l per hectare
    if copy.get('superficie_tratada_ha') in (None, 0, 0.0):
        out.append('superficie_tratada_ha')
    if not (copy.get('cultivo_eppo') or copy.get('cultivo_nombre') or copy.get('situacion_tierra')):
        out.append('cultivo_o_situacion')
    if copy.get('recintos_sigpac') == NOT_STATED:
        out.append('recintos_tratados')
    # Orden APA/204/2023 annex II §II.3: who applied it (a row of the applicator master, which holds the
    # ROPO card) and with which equipment. A declared free-text applicator is not enough to send.
    if not copy.get('aplicador'):
        out.append('aplicador')
    if not copy.get('equipo_roma'):
        out.append('equipo')
    return out


def notices(copy: dict) -> List[str]:
    """What a record should state and does not, worked out when it is read: never stored, never in ``faltan`` (which
    holds back a SIEX submission and is part of the stored copy)."""
    out = []
    if copy.get('tipo') != SEED_USE and not copy.get('plaga'):
        out.append('plaga')  # RD 1311/2012 annex III I.B.c
    # RD 1311/2012 annex III I.B.h: on a parcel treatment it is in ``faltan`` already.
    if copy.get('tipo') in DIRECT_TYPES and not (copy.get('equipo_roma') or copy.get('equipo_descripcion')):
        out.append('equipo')
    if copy.get('cultivo_nombre') and not copy.get('cultivo_eppo'):
        out.append('cultivo_sin_eppo')  # Reg. (UE) 2023/564 annex: EPPO codes where applicable
    return out


def crop_code(crop: Optional[dict]) -> tuple:
    """The EPPO code of a crop and where it came from: its ``relatedSource``, else its ``species`` when that
    is a code (field-ops stores the EPPO code there). ``(None, None)`` without a crop or a code."""
    if not crop:
        return None, None
    eppo = eppo_of(crop)
    if eppo:
        return eppo, 'relatedSource'
    species = _text(_attr(crop, 'species'))
    # Case-sensitive: field-ops stores the EPPO code in upper case; a lower-case name is not a code.
    if species and _EPPO_CODE.match(species):
        return species, 'species'
    return None, None


def build(
    op: dict,
    *,
    parcel: Optional[dict],
    crop: Optional[dict],
    crop_ref: Optional[str],
    enclosures: Optional[Iterable[dict]],
    applicator: Optional[dict],
    version: int,
    land_situation: Optional[str] = None,
    previous: Optional[dict] = None,
) -> dict:
    """The legal copy of one spraying operation. Inputs are already read (no I/O here).

    ``enclosures`` None = SIGPAC not available for the parcel. ``land_situation`` is kept only
    while the operation has no crop: once it has one, the crop rules. ``previous`` is the copy this one
    replaces: the enclosures confirmed on it stay confirmed while the parcel still has them, and so
    does the adviser named on it.
    """
    f = spraying_fields(op)
    zone = parcel_zone(parcel)
    day, hour = day_and_hour(op, zone)
    eppo, crop_source = crop_code(crop)
    parcel_id = (parcel or {}).get('id') or relationship(op, 'hasAgriParcel', 'refAgriParcel')
    candidates = parcel_enclosures(enclosures, parcel)
    kept = confirmed_enclosures(previous or {}, parcel_id)
    treated = treated_enclosures(candidates, kept)
    copy = {
        'version': version,
        'dia': day,
        'hora_inicio': hour,
        'zona_horaria': zone.key if zone is not None else None,
        'producto': f['producto'] or None,
        'numero_registro': f['numero_registro'] or None,
        'dosis': f['dosis'],
        'unidad_dosis': f['unidad_dosis'] if f['dosis'] is not None else None,
        'superficie_tratada_ha': f['superficie_tratada_ha'],
        # Without SIGPAC, art. 1.2 allows the parcel's id and name instead.
        'parcela_id': parcel_id,
        'parcela_nombre': _text(_attr(parcel, 'name')) if parcel else None,
        'recintos_sigpac': treated,
        'recintos_parcela': candidates,
        'recintos_confirmado_en': previous['recintos_confirmado_en'] if kept and treated == kept else None,
        'cultivo_ref': crop_ref if crop else None,
        'cultivo_eppo': eppo,
        'cultivo_nombre': (_text(_attr(crop, 'name')) if crop else None),
        'cultivo_variedad': (_text(_attr(crop, 'variety')) if crop else None),
        'cultivo_fuente': crop_source,
        'situacion_tierra': None if crop else (land_situation or None),
        'bbch': _text(_attr(op, 'phenologicalStage')),
        'plaga': f['plaga_objeto'] or None,
        'aplicador': applicator,
        'aplicador_declarado': f['aplicador_ropo'] or None,
        'equipo_roma': f['equipo_roma'] or None,
        'eficacia': f['eficacia'] or None,
        'observaciones': f['notas'] or None,
        # Named on the record, not on the operation: kept from the copy this one replaces.
        'asesor': (previous or {}).get('asesor'),
        'asesor_validado_el': (previous or {}).get('asesor_validado_el'),
    }
    copy['faltan'] = missing(copy)
    return copy


# --- treated seed ----------------------------------------------------------------------

def is_seed_use(op: dict) -> bool:
    """A use of treated seed: a ``pesticide`` operation linked to its sowing. A bare ``pesticide`` is not one."""
    return _text(_attr(op, 'operationType')) == SEED_USE_OPERATION and \
        relationship(op, 'hasSowingOperation') is not None


def _items(node: Any) -> list:
    """The items of a list attribute; the broker returns a one-item list as the item alone."""
    value = _plain(node) if not isinstance(node, list) else node
    if isinstance(value, dict) and 'value' in value and 'applicationEntityId' not in value:
        value = value['value']
    return value if isinstance(value, list) else ([] if value is None else [value])


def is_crop_protection(product: dict) -> bool:
    return any(_plain(c) == _CROP_PROTECTION for c in _items(_attr(product, 'category')))


def registry_number(product: dict) -> Optional[str]:
    """The MAPA registry number of a plant protection product, from ``relatedSource``, never from its id."""
    for item in _items(_attr(product, 'relatedSource')):
        if isinstance(item, dict) and 'value' in item and 'applicationEntityId' not in item:
            item = item['value']
        if not isinstance(item, dict):
            continue
        app = _text(item.get('application'))
        if app is None or not app.endswith(_MAPA_APP_SUFFIX):
            continue
        code = _text(item.get('applicationEntityId'))
        if code and '://' not in code:
            return code
    return None


def _number(node: Any) -> Optional[float]:
    value = _plain(node)
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float('inf'), float('-inf')) else None


# UN/CEFACT mass units a sowing's `quantity` may state, as kilograms.
_KG_PER_UNIT = {'KGM': 1.0, 'GRM': 0.001, 'TNE': 1000.0}


def seed_kilograms(node: Any) -> Optional[float]:
    """Kilograms of a sowing's ``quantity``: no unit = kilograms (the writer's contract); a mass unit is
    converted; any other unit is not kilograms of seed and reads as missing, never guessed."""
    if isinstance(node, list) and len(node) == 1:
        node = node[0]
    unit = node.get('unitCode') if isinstance(node, dict) else None
    number = _number(node)
    if number is None or number <= 0:
        return None
    if unit in (None, ''):
        return number
    factor = _KG_PER_UNIT.get(str(unit).strip().upper())
    return number * factor if factor is not None else None


def missing_seed_use(copy: dict) -> List[str]:
    """What a use lacks: a warning in the register, a block only to send (as for a spraying)."""
    out = [f for f in ('numero_registro', 'lote') if not copy.get(f)]
    if copy.get('cantidad_semilla_kg') in (None, 0, 0.0):
        out.append('cantidad_semilla_kg')
    if not (copy.get('cultivo_eppo') or copy.get('cultivo_nombre')):
        out.append('cultivo')
    return out


def build_seed_use(
    op: dict,
    *,
    parcel: Optional[dict],
    crop: Optional[dict],
    crop_ref: Optional[str],
    sowing: dict,
    product: dict,
    enclosures: Optional[Iterable[dict]],
    version: int,
    in_catalogue: Optional[bool],
    previous: Optional[dict] = None,
) -> dict:
    """The legal copy of one use of treated seed. Lot and kilograms are the sowing's (data of the seed).

    ``in_catalogue``: whether the registry number is in the MAPA catalogue (None without a number).
    """
    zone = parcel_zone(parcel)
    day, hour = day_and_hour(op, zone)
    eppo, crop_source = crop_code(crop)
    parcel_id = (parcel or {}).get('id') or relationship(op, 'hasAgriParcel', 'refAgriParcel')
    candidates = parcel_enclosures(enclosures, parcel)
    kept = confirmed_enclosures(previous or {}, parcel_id)
    treated = treated_enclosures(candidates, kept)
    copy = {
        'tipo': SEED_USE,
        'version': version,
        'dia': day,
        'hora_inicio': hour,
        'zona_horaria': zone.key if zone is not None else None,
        'siembra_id': sowing.get('id') or relationship(op, 'hasSowingOperation'),
        'producto_ref': product.get('id') or relationship(op, 'hasAgriProductType'),
        'producto': _text(_attr(product, 'name')),
        'numero_registro': registry_number(product),
        'numero_en_catalogo': in_catalogue,
        'lote': _text(_attr(sowing, 'batch')),
        'cantidad_semilla_kg': seed_kilograms(_attr(sowing, 'quantity')),
        'parcela_id': parcel_id,
        'parcela_nombre': _text(_attr(parcel, 'name')) if parcel else None,
        'recintos_sigpac': treated,
        'recintos_parcela': candidates,
        'recintos_confirmado_en': previous['recintos_confirmado_en'] if kept and treated == kept else None,
        'cultivo_ref': crop_ref if crop else None,
        'cultivo_eppo': eppo,
        'cultivo_nombre': _text(_attr(crop, 'name')) if crop else None,
        'cultivo_variedad': _text(_attr(crop, 'variety')) if crop else None,
        'cultivo_fuente': crop_source,
    }
    copy['faltan'] = missing(copy)
    return copy


def _read_linked(tenant: str, get_entity: Callable[[str, str], tuple], urn: Optional[str], what: str) -> dict:
    """An entity the copy cannot be made without: absent = 422, unreadable = 503."""
    if not urn:
        raise LegalCopyError(f'{what}_missing', status=422)
    status, body = get_entity(tenant, urn)
    if status == 404:
        raise LegalCopyError(f'{what}_not_found', status=422)
    if status != 200 or not isinstance(body, dict):
        raise LegalCopyError(f'{what}_unreadable', broker_status=status)
    return body


def read_seed_use_sources(tenant: str, op: dict, get_entity: Callable[[str, str], tuple]) -> dict:
    """The sowing and the product of a use; fail closed on a read error or a product that is not one."""
    sowing = _read_linked(tenant, get_entity, relationship(op, 'hasSowingOperation'), 'sowing')
    product = _read_linked(tenant, get_entity, relationship(op, 'hasAgriProductType'), 'product')
    if not is_crop_protection(product):
        raise LegalCopyError('product_not_crop_protection', status=422)
    if not _text(_attr(product, 'name')):
        raise LegalCopyError('product_name_missing', status=422)
    return {'sowing': sowing, 'product': product}


def read_sources(
    tenant: str,
    op: dict,
    get_entity: Callable[[str, str], tuple],
    fetch_enclosures: Callable[[str, list], list],
) -> dict:
    """Read the parcel, the crop of the operation and the SIGPAC enclosures; fail closed on a read error."""
    parcel_urn = relationship(op, 'hasAgriParcel', 'refAgriParcel')
    parcel = None
    if parcel_urn:
        status, body = get_entity(tenant, parcel_urn)
        if status == 404:
            raise LegalCopyError('parcel_not_found', status=422)
        if status != 200 or not isinstance(body, dict):
            raise LegalCopyError('parcel_unreadable', broker_status=status)
        parcel = body
    crop_ref = relationship(op, 'hasAgriCrop', 'refAgriCrop')
    crop = None
    if crop_ref:
        status, body = get_entity(tenant, crop_ref)
        if status == 200 and isinstance(body, dict):
            crop = body
        elif status == 404:
            logger.warning('operation crop not found', extra={'tenant': tenant, 'crop': crop_ref, 'operation': op.get('id')})
        else:
            raise LegalCopyError('crop_unreadable', broker_status=status)
    enclosures = None
    if parcel is not None:
        found = fetch_enclosures(tenant, [parcel])
        enclosures = found or None
    return {'parcel': parcel, 'crop': crop, 'crop_ref': crop_ref, 'enclosures': enclosures}
