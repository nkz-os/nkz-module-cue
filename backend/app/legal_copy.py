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

from .notebook_aggregator import spraying_fields

logger = logging.getLogger(__name__)

USER_TIME = 'user'
NOT_AVAILABLE = 'no_disponible'
# TRANSITION: same rule as nkz-platform-sdk ``crops.eppo_of`` (cue does not depend on the SDK yet).
_EPPO_APP_SUFFIX = ':eppo-gd'
_EPPO_CODE = re.compile(r'^[A-Z0-9]{5,6}$')

# Required by the annex; hour and BBCH are "where relevant", SIGPAC "when available".
REQUIRED = ('numero_registro', 'dosis', 'superficie_tratada_ha', 'cultivo_o_situacion')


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


# --- the copy ----------------------------------------------------------------------------

def missing(copy: dict) -> List[str]:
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
    # Orden APA/204/2023 annex II §II.3: who applied it (a row of the applicator master, which holds the
    # ROPO card) and with which equipment. A declared free-text applicator is not enough to send.
    if not copy.get('aplicador'):
        out.append('aplicador')
    if not copy.get('equipo_roma'):
        out.append('equipo')
    return out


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
) -> dict:
    """The legal copy of one spraying operation. Inputs are already read (no I/O here).

    ``enclosures`` None = SIGPAC not available for the parcel. ``land_situation`` is kept only
    while the operation has no crop: once it has one, the crop rules.
    """
    f = spraying_fields(op)
    zone = parcel_zone(parcel)
    day, hour = day_and_hour(op, zone)
    eppo = eppo_of(crop) if crop else None
    species = _text(_attr(crop, 'species')) if crop else None
    # Case-sensitive: field-ops stores the EPPO code in upper case; a lower-case name is not a code.
    if not eppo and species and _EPPO_CODE.match(species):
        eppo, crop_source = species, 'species'
    else:
        crop_source = 'relatedSource' if eppo else None
    refs = sorted({r for r in (_text(_attr(e, 'sigpacReference')) for e in (enclosures or [])) if r})
    if not refs and parcel:
        # No enclosure: the parcel's own SIGPAC reference (contract §2.2).
        raw = _plain(_attr(parcel, 'sigpacReference'))
        refs = sorted({r for r in (_text(v) for v in (raw if isinstance(raw, list) else [raw])) if r})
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
        'parcela_id': (parcel or {}).get('id') or relationship(op, 'hasAgriParcel', 'refAgriParcel'),
        'parcela_nombre': _text(_attr(parcel, 'name')) if parcel else None,
        'recintos_sigpac': refs if refs else NOT_AVAILABLE,
        'cultivo_ref': crop_ref if crop else None,
        'cultivo_eppo': eppo,
        'cultivo_nombre': (_text(_attr(crop, 'name')) if crop else None),
        'cultivo_fuente': crop_source,
        'situacion_tierra': None if crop else (land_situation or None),
        'bbch': _text(_attr(op, 'phenologicalStage')),
        'plaga': f['plaga_objeto'] or None,
        'aplicador': applicator,
        'aplicador_declarado': f['aplicador_ropo'] or None,
        'equipo_roma': f['equipo_roma'] or None,
        'eficacia': f['eficacia'] or None,
        'observaciones': f['notas'] or None,
    }
    copy['faltan'] = missing(copy)
    return copy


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
