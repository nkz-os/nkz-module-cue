#!/usr/bin/env python3
"""Campaign CUE Notebook Aggregator (single-source-of-truth reader).

Builds an official RD 1054/2022 + RD 1051/2022 Cuaderno de Explotación for a
tenant and campaign year by reading:
  - Core Orion-LD: AgriFarm, AgriParcel
  - field-operations (Orion-LD): completed AgriParcelOperation entities
  - FaST Navigator (internal API): signed fertilization plans + advisor + SHA-256
  - CUE PostgreSQL: legal masters (ROMA equipment, ROPO applicators/advisors)

Zero operational data duplication: CUE never asks the user to re-enter field work.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

import psycopg2
from psycopg2.extras import RealDictCursor
import requests

from .farm_routes import HolderStoreError, load_holders
from .common.db import get_postgres_url
from .orion_client import ACTIVE_Q, SourceReadError, query_all
from .rules.engine import validate_fertilizacion_campanya

logger = logging.getLogger(__name__)

FAST_API_URL = os.getenv('FAST_API_URL', 'http://fast-navigator-service:8000')
ZVN_ORGANIC_N_LIMIT_KG_HA = 170.0


def _unwrap(val: Any) -> Any:
    if isinstance(val, dict):
        if '@value' in val:
            return val['@value']
        if 'value' in val:
            return _unwrap(val['value'])
        if 'object' in val:
            return val['object']
    return val


def _op_date(op: dict) -> str:
    for key in ('endedAt', 'startedAt', 'dateObserved', 'dateCreated'):
        raw = _unwrap(op.get(key))
        if raw:
            s = str(raw)
            if len(s) >= 10:
                return s[:10]
    return ''


def _in_campaign(op_day: str, campaign: int) -> bool:
    if not op_day:
        return False
    try:
        return int(op_day[:4]) == campaign
    except ValueError:
        return False


def _float_or_none(val: Any) -> Optional[float]:
    v = _unwrap(val)
    if v in (None, ''):
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None



def machine_id(raw: Any) -> str:
    """The equipment identifier of an official ``machine`` attribute: a list of objects as written, or the
    single object the broker returns for a one-item list (PND-617), or a bare identifier. '' when it names none."""
    value = _unwrap(raw)
    if isinstance(value, str):
        return value.strip()
    items = [value] if isinstance(value, dict) else value if isinstance(value, list) else []
    first = items[0] if items and isinstance(items[0], dict) else {}
    return str(first.get('idmachine') or first.get('id') or '').strip()


def spraying_fields(op: dict) -> dict:
    """Fields of a spraying AgriParcelOperation, as the notebook and the SIEX record read them."""
    return {
        'producto': _unwrap(op.get('productName')) or '',
        'numero_registro': _unwrap(op.get('productRegistryRef')) or '',
        'dosis': _float_or_none(op.get('productRate')),
        # Never a default: an operation without a unit has none in the register either.
        'unidad_dosis': _unwrap(op.get('productRateUnit')) or None,
        'plaga_objeto': _unwrap(op.get('target')) or _unwrap(op.get('targetPest')) or '',
        'superficie_tratada_ha': _float_or_none(op.get('treatedAreaHa')),
        'volumen_caldo_l_ha': _float_or_none(op.get('sprayVolumeLHa')),
        # `machine` (official Agrifood term) is what field-ops writes; the other two names are legacy.
        'equipo_roma': machine_id(op.get('machine')) or _unwrap(op.get('equipmentRoma')) or _unwrap(op.get('equipmentRef')) or '',
        # `operator` is the user who recorded the operation, not the applicator: never read as one.
        'aplicador_ropo': _unwrap(op.get('applicatorRopo')) or '',
        'asesor_gip': _unwrap(op.get('advisorRopo')) or '',
        'justificacion_gip': _unwrap(op.get('gipJustification')) or '',
        'lote': _unwrap(op.get('batchNumber')) or '',
        'eficacia': _unwrap(op.get('efficacy')) or '',
        'notas': _unwrap(op.get('notes')) or '',
    }


def fertilization_fields(op: dict) -> dict:
    """Fields of a fertilization AgriParcelOperation, as the notebook and the SIEX record read them."""
    rate = _float_or_none(op.get('fertilizerRate')) or 0.0
    n_pct = _float_or_none(op.get('nitrogenContent')) or 0.0
    p_pct = _float_or_none(op.get('phosphorusPentoxideContent')) or 0.0
    k_pct = _float_or_none(op.get('potassiumOxideContent')) or 0.0
    return {
        'producto': _unwrap(op.get('fertilizerType')) or '',
        'numero_registro': _unwrap(op.get('fertilizerRegistryRef')) or '',
        'organico': bool(_unwrap(op.get('organicFertilizer'))),
        'forma_n': _unwrap(op.get('nitrogenForm')) or '',
        'dosis_kg_ha': round(rate, 3),
        'contenido_n_pct': n_pct,
        'contenido_p2o5_pct': p_pct,
        'contenido_k2o_pct': k_pct,
        'n_aplicado_kg_ha': round(rate * n_pct / 100.0, 2),
        'p2o5_aplicado_kg_ha': round(rate * p_pct / 100.0, 2),
        'k2o_aplicado_kg_ha': round(rate * k_pct / 100.0, 2),
        'metodo_incorporacion': _unwrap(op.get('incorporationMethod')) or '',
        'horas_incorporacion': _float_or_none(op.get('incorporationHours')),
        'origen_organico_rega': _unwrap(op.get('organicOriginRega')) or '',
        'notas': _unwrap(op.get('notes')) or '',
    }

def fetch_fast_plan_summary(
    tenant_id: str,
    parcel_urn: str,
    campaign: int,
    timeout: int = 5,
) -> Optional[dict]:
    """Read signed fertilization plan summary from FaST (fail-open)."""
    secret = os.getenv('INTERNAL_SERVICE_SECRET', '')
    if not secret or not parcel_urn:
        return None
    url = f"{FAST_API_URL.rstrip('/')}/internal/plans/summary"
    try:
        r = requests.get(
            url,
            params={'tenant_id': tenant_id, 'parcel_id': parcel_urn, 'campaign': campaign},
            headers={'X-Internal-Service-Secret': secret},
            timeout=timeout,
        )
        if r.status_code == 200:
            return r.json()
        return None
    except requests.RequestException as exc:
        logger.warning("FaST plan summary unavailable for %s/%s: %s", tenant_id, parcel_urn, exc)
        return None


def _fetch_record_states(tenant_id: str, entity_type: str, operation_urns: List[str]) -> Dict[str, str]:
    """SIEX record state (vigente | anulado) per operation URN, from cue's ledger.

    Only current records are submitted to SIEX, so the notebook shows which
    operations are still unregistered. A failed read aborts like the masters.
    """
    if not operation_urns:
        return {}
    conn = cur = None
    try:
        conn = psycopg2.connect(get_postgres_url())
        conn.cursor_factory = RealDictCursor
        cur = conn.cursor()
        cur.execute(
            "SELECT operation_urn, estado FROM cue_registro_siex "
            "WHERE tenant_id = %s AND entity_type = %s AND operation_urn = ANY(%s)",
            (tenant_id, entity_type, operation_urns),
        )
        return {r['operation_urn']: r['estado'] for r in cur.fetchall()}
    except Exception as exc:
        logger.error("Could not load SIEX record states for %s: %s", tenant_id, exc)
        err = SourceReadError(f"SIEX record ledger unavailable: {exc}")
        err.entity_type = 'cue_registro_siex'
        raise err from exc
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


def _read_register(tenant_id: str, campaign: int) -> tuple[List[dict], Dict[str, List[dict]]]:
    """The campaign's phytosanitary register and what it does not hold, read as the CSV and JSON export read them:
    every output of a campaign has the same rows. A failed read aborts, like the masters."""
    from . import siex_records  # siex_records imports this module
    first, last = date(campaign, 1, 1), date(campaign, 12, 31)
    try:
        rows = siex_records.export_register(tenant_id, first, last)
    except Exception as exc:
        logger.error("Could not read the phytosanitary register of %s: %s", tenant_id, exc)
        err = SourceReadError(f"SIEX record ledger unavailable: {exc}")
        err.entity_type = 'cue_registro_siex'
        raise err from exc
    return rows, siex_records.unregistered(tenant_id, first, last)


# Records made in cue without a field operation (PND-747/748; Reg. (UE) 2023/564 annex rows 3 and 2). Read by
# the legal copy's ``tipo`` (the names live in direct_records, which imports this module through siex_records).
DIRECT_SEED = 'tratamiento_semilla'
DIRECT_SPACE = 'espacio_cerrado'
SEED_USE = 'uso_semilla_tratada'
_FACILITY_TEXT = {'Building': 'almacén', 'AgriGreenhouse': 'invernadero'}
_ENCLOSURES_TEXT = {'sin_indicar': 'recintos sin indicar', 'no_disponible': 'SIGPAC no disponible'}


def _enclosures_text(value: Any) -> str:
    """The SIGPAC enclosures treated; why there are none when the record says so."""
    if isinstance(value, list):
        return ', '.join(str(v) for v in value)
    return _ENCLOSURES_TEXT.get(value, '')


def _row_crop(row: dict) -> str:
    return crop_text(row.get('cultivo_nombre'), row.get('cultivo_eppo'), row.get('cultivo_variedad'))


def _row_applicator(row: dict) -> str:
    return adviser_text({'nombre': row.get('aplicador_nombre'), 'nif': row.get('aplicador_nif'),
                         'numero_carne_ropo': row.get('aplicador_carne_ropo')})


def _parcel_name(row: dict, parcels: Dict[str, dict]) -> str:
    """As the record fixed it; a record without its legal copy has only the parcel's id."""
    parcel = row.get('parcela_id') or ''
    return row.get('parcela_nombre') or (parcels.get(parcel) or {}).get('nombre') or parcel.split(':')[-1]


def treatment_rows(register: List[dict], parcels: Dict[str, dict]) -> List[dict]:
    """The current treatments of parcels, as the register holds them. What it does not hold stays empty: the
    parcel's area is never the treated one."""
    out = []
    for r in register:
        if r['estado_registro'] != 'vigente' or r.get('tipo_registro') != 'tratamiento':
            continue
        efficacy = r.get('eficacia') or ''
        out.append({
            'registro_id': r['registro_id'],
            'operation_id': r.get('operacion_id') or '',
            'fecha': r.get('fecha') or '',
            'hora': r.get('hora_inicio') or '',
            'parcela_id': r.get('parcela_id') or '',
            'parcela_nombre': _parcel_name(r, parcels),
            'recintos': _enclosures_text(r.get('recintos_sigpac')),
            'cultivo': _row_crop(r),
            'situacion': r.get('situacion_tierra') or '',
            'bbch': r.get('bbch') or '',
            'producto': r.get('producto') or '',
            'numero_registro': r.get('numero_registro') or '',
            'dosis': r.get('dosis'),
            'unidad_dosis': r.get('unidad_dosis'),
            'cantidad_total': r.get('cantidad_total'),
            'cantidad_total_unidad': r.get('cantidad_total_unidad'),
            'superficie_tratada_ha': r.get('superficie_tratada_ha'),
            'plaga_objeto': r.get('plaga') or '',
            'volumen_caldo_l_ha': r.get('volumen_caldo_l_ha'),
            'lote': r.get('producto_lote') or '',
            'equipo_roma': r.get('equipo_roma') or '',
            'aplicador_nombre': r.get('aplicador_nombre') or '',
            'aplicador_nif': r.get('aplicador_nif') or '',
            'aplicador_ropo': r.get('aplicador_carne_ropo') or r.get('aplicador_declarado') or '',
            'aplicador': _row_applicator(r) or r.get('aplicador_declarado') or '',
            'eficacia': EFFICACY_TEXT.get(efficacy, efficacy),
            'observaciones': r.get('observaciones') or '',
            'asesor': adviser_text({'nombre': r.get('asesor_nombre'), 'nif': r.get('asesor_nif'),
                                    'numero_carne_ropo': r.get('asesor_carne_ropo')}),
            'faltan': (r.get('faltan') or []) + (r.get('avisos_registro') or []),
            'copia_legal': r.get('copia_legal'),
            'registro_siex': 'vigente',
        })
    return out


# What a record lacks, as the notebook prints it.
_LACKS_TEXT = {
    'numero_registro': 'número de registro', 'dosis': 'dosis', 'unidad_dosis': 'unidad de la dosis',
    'superficie_tratada_ha': 'superficie tratada', 'cultivo_o_situacion': 'cultivo o situación',
    'recintos_tratados': 'recintos tratados', 'aplicador': 'aplicador', 'equipo': 'equipo', 'plaga': 'plaga',
    'cultivo_sin_eppo': 'código EPPO del cultivo', 'lote': 'lote', 'cantidad_semilla_kg': 'kilogramos de semilla',
    'cultivo': 'cultivo',
}


def lacks_text(fields: List[str]) -> str:
    return ', '.join(_LACKS_TEXT.get(f, f) for f in fields)


def _flag_treatments(rows: List[dict], incidencias: List[Dict[str, Any]]) -> None:
    for row in rows:
        where = f"Tratamiento {row['fecha']} en {row['parcela_nombre']}"
        if row['faltan']:
            incidencias.append({
                'severidad': 'warning', 'bloque': 'tratamientos_fitosanitarios', 'codigo': 'CAMPOS_LEGALES_INCOMPLETOS',
                'operation_id': row['operation_id'], 'mensaje': f"{where} sin: {lacks_text(row['faltan'])}.",
            })
        if row['copia_legal'] != 'presente':
            incidencias.append({
                'severidad': 'warning', 'bloque': 'tratamientos_fitosanitarios',
                'codigo': f"COPIA_LEGAL_{str(row['copia_legal']).upper()}", 'operation_id': row['operation_id'],
                'mensaje': f"{where}: el registro no tiene una copia legal al día.",
            })


def unregistered_rows(pending: Dict[str, List[dict]], incidencias: List[Dict[str, Any]]) -> List[dict]:
    """Finished work the register does not hold: a list of its own, never among the treatments."""
    out = []
    for key, state in (('sin_registrar', 'Completado, sin registrar'), ('sin_completar', 'Terminado, sin completar')):
        found = pending.get(key) or []
        out += [{'operation_id': p['operacion_id'], 'fecha': p.get('fecha') or '',
                 'parcela_nombre': p.get('parcela_nombre') or (p.get('parcela_id') or '').split(':')[-1],
                 'producto': p.get('producto') or '', 'tipo': p.get('tipo'), 'siembra_id': p.get('siembra_id'),
                 'motivo': key, 'estado': state} for p in found]
        for kind, bloque, text in (('tratamiento', 'tratamientos_fitosanitarios', 'operaciones'),
                                   (SEED_USE, 'siembras_y_labores', 'usos de semilla tratada')):
            count = sum(1 for p in found if p.get('tipo') == kind)
            if count:
                verb = 'sin registrar en el CUE' if key == 'sin_registrar' else 'terminadas sin completar'
                incidencias.append({
                    'severidad': 'warning', 'bloque': bloque,
                    'codigo': 'PENDIENTE_REGISTRAR' if key == 'sin_registrar' else 'PENDIENTE_COMPLETAR',
                    'mensaje': f"{count} {text} {verb}: no figuran en el registro.",
                })
    return out


def seed_use_rows(register: List[dict], parcels: Dict[str, dict]) -> List[dict]:
    """The current uses of treated seed, as the register holds them (Orden APA/204/2023 annex II §II.3)."""
    return [{
        'registro_id': r['registro_id'],
        'operation_id': r.get('operacion_id') or '',
        'siembra_id': r.get('siembra_id'),
        'fecha': r.get('fecha') or '',
        'parcela_nombre': _parcel_name(r, parcels),
        'cultivo': _row_crop(r),
        'producto': r.get('producto'),
        'numero_registro': r.get('numero_registro'),
        'lote': r.get('semilla_lote'),
        'cantidad_kg': r.get('semilla_kg'),
        'faltan': r.get('faltan') or [],
        'registro_siex': 'vigente',
    } for r in register if r['estado_registro'] == 'vigente' and r.get('tipo_registro') == SEED_USE]


def _attach_seed_uses(sowings: List[dict], uses: List[dict], pending: List[dict],
                      incidencias: List[Dict[str, Any]]) -> None:
    """Put each use of treated seed under its sowing: the recorded ones and those still to be recorded."""
    by_sowing = {}
    for row in sowings:
        if row['tipo'] == 'sowing':
            row['semilla_tratada'] = []
            by_sowing[row['operation_id']] = row
    orphan = 0
    waiting = [{'operation_id': p['operation_id'], 'siembra_id': p.get('siembra_id'), 'registro_siex': 'pendiente'}
               for p in pending if p.get('tipo') == SEED_USE and p.get('motivo') == 'sin_registrar']
    for use in uses + waiting:
        sowing = by_sowing.get(use.get('siembra_id'))
        if sowing is None:
            orphan += 1
        else:
            sowing['semilla_tratada'].append(use)
    if orphan:
        incidencias.append({
            'severidad': 'warning', 'bloque': 'siembras_y_labores', 'codigo': 'USO_SEMILLA_SIN_SIEMBRA',
            'mensaje': f"{orphan} usos de semilla tratada cuya siembra no está en la campaña.",
        })


def _amount(value: Any, unit: Optional[str]) -> str:
    if value is None:
        return ''
    # Exactly as recorded: never rounded nor in exponent form (5e+06 would misprint a legal quantity).
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = format(Decimal(str(value)).normalize(), 'f')
    else:
        number = str(value)
    return f'{number} {unit}' if unit else number


def direct_record_rows(register: List[dict]) -> tuple[List[dict], List[dict]]:
    """The current treatments of seed and of closed spaces, as the register holds them."""
    seed: List[dict] = []
    spaces: List[dict] = []
    for r in register:
        kind = r.get('tipo_registro')
        if r['estado_registro'] != 'vigente' or kind not in (DIRECT_SEED, DIRECT_SPACE):
            continue
        common = {
            'id': r['registro_id'],
            'fecha': r.get('fecha') or '',
            'cultivo': _row_crop(r),
            'producto': r.get('producto') or '',
            'numero_registro': r.get('numero_registro') or '',
            'dosis': _amount(r.get('dosis'), r.get('unidad_dosis')),
            'plaga': r.get('plaga') or '',
            'total': _amount(r.get('cantidad_total'), r.get('cantidad_total_unidad')),
            'equipo': r.get('equipo_roma') or (f"{r['equipo_descripcion']} (sin ROMA)" if r.get('equipo_descripcion') else ''),
            'eficacia': EFFICACY_TEXT.get(r.get('eficacia'), r.get('eficacia') or ''),
            'aplicador': _row_applicator(r),
            'observaciones': r.get('observaciones') or '',
            'faltan': r.get('faltan') or [],
        }
        if kind == DIRECT_SEED:
            seed.append(dict(common, explotacion=r.get('explotacion_nombre') or '',
                             direccion=r.get('explotacion_direccion') or '',
                             cantidad_tratada=_amount(r.get('cantidad_tratada'), r.get('cantidad_tratada_unidad')),
                             lote=r.get('semilla_lote') or ''))
        else:
            facility = _FACILITY_TEXT.get(r.get('instalacion_tipo'), '')
            name = r.get('instalacion_nombre') or ''
            dimension = (_amount(r.get('volumen_m3'), 'm³') if r.get('volumen_m3') is not None
                         else _amount(r.get('superficie_m2'), 'm²'))
            spaces.append(dict(common, instalacion=f'{name} ({facility})' if facility else name, dimension=dimension,
                               direccion=r.get('instalacion_direccion') or '',
                               cultivo=common['cultivo'] or r.get('situacion_tierra') or '',
                               bbch=r.get('bbch') or ''))
    return seed, spaces


def _mark_registration(tenant_id: str, rows: List[dict], entity_type: str, bloque: str,
                       incidencias: List[Dict[str, Any]]) -> None:
    """Add `registro_siex` to each row; flag operations that were never recorded."""
    states = _fetch_record_states(tenant_id, entity_type,
                                  [r['operation_id'] for r in rows if r.get('operation_id')])
    pending = 0
    for row in rows:
        state = states.get(row.get('operation_id'))
        row['registro_siex'] = state or 'pendiente'
        if state is None:  # a withdrawn record was recorded: nothing is pending
            pending += 1
    if pending:
        incidencias.append({
            'severidad': 'warning',
            'bloque': bloque,
            'codigo': 'PENDIENTE_REGISTRAR',
            'mensaje': f"{pending} operaciones sin registrar en el CUE: no figuran en el registro.",
        })


# The notebook is read by an inspector: the grades as the screens show them. A free text stays as it is.
EFFICACY_TEXT = {'good': 'Buena', 'fair': 'Regular', 'poor': 'Mala'}


def adviser_text(adviser: Optional[dict]) -> str:
    """The adviser a record names, as printed: name, NIF and ROPO card (what the record holds of them)."""
    if not isinstance(adviser, dict):
        return ''
    parts = [adviser.get('nombre') or '']
    if adviser.get('nif'):
        parts.append(f"NIF {adviser['nif']}")
    if adviser.get('numero_carne_ropo'):
        parts.append(f"ROPO {adviser['numero_carne_ropo']}")
    return ' · '.join(p for p in parts if p)


def crop_text(name: Optional[str], eppo: Optional[str], variety: Optional[str]) -> str:
    """The crop as the notebook prints it: «name (EPPO)», the name or the code alone, then « · variety»."""
    head = f'{name} ({eppo})' if name and eppo else (name or eppo or '')
    return ' · '.join(part for part in (head, variety) if part)


def _crop_entity_text(crop: Optional[dict]) -> str:
    """An AgriCrop as the legal copy reads it (PND-768): the EPPO code from ``relatedSource`` or ``species``, its
    name, else a species that is not a code, and its variety. Empty without a crop."""
    from .legal_copy import _attr, _text, crop_code  # legal_copy imports this module
    if not crop:
        return ''
    eppo, _source = crop_code(crop)
    name = _text(_attr(crop, 'name')) or (None if eppo else _text(_attr(crop, 'species')))
    return crop_text(name, eppo, _text(_attr(crop, 'variety')))


def _linked_crop_text(entity: dict, crops: Dict[str, dict]) -> str:
    """The crop an entity links (``hasAgriCrop``, legacy ``refAgriCrop``); empty without a link or a crop."""
    from .legal_copy import relationship  # legal_copy imports this module
    return _crop_entity_text(crops.get(relationship(entity, 'hasAgriCrop', 'refAgriCrop') or ''))


def _sigpac_text(parcel: dict) -> str:
    """The parcel's SIGPAC references (PND-770), read as the legal copy reads them; empty when it has none."""
    from .legal_copy import parcel_enclosures  # legal_copy imports this module
    return ', '.join(e['referencia'] for e in parcel_enclosures(None, parcel))


def _address_text(address: Any) -> str:
    """«street, postcode town (province)» from an SDM address object; a plain string as it is."""
    address = _unwrap(address)
    if not isinstance(address, dict):
        return str(address or '')
    town = ' '.join(p for p in (address.get('postalCode'), address.get('addressLocality')) if p)
    text = ', '.join(p for p in (address.get('streetAddress'), town) if p)
    region = address.get('addressRegion')
    return f'{text} ({region})' if text and region else (text or region or '')


def place_text(place: Optional[dict]) -> str:
    """Where a facility or farm is, as its record froze it: the address, else the coordinates of its point."""
    address = _address_text((place or {}).get('direccion'))
    if address:
        return address
    location = (place or {}).get('ubicacion') or {}
    point = location.get('coordinates') if location.get('type') == 'Point' else None
    return f'{point[1]}, {point[0]}' if isinstance(point, list) and len(point) >= 2 else ''


def _farm_row(farm: dict, holder: dict) -> Dict[str, Any]:
    """Block 1 (RD 1311/2012 annex III part I.A.1): the farm's name, address and registry code; its holder."""
    represented = ' '.join(p for p in (holder.get('representante_nombre'), holder.get('representante_nif')) if p)
    return {
        'id': farm.get('id', ''),
        'nombre': _unwrap(farm.get('name')) or '',
        'regepa': _unwrap(farm.get('regepa')) or '',
        'direccion': _address_text(farm.get('address')),
        'titular': ' '.join(p for p in (holder.get('nombre_o_razon_social'), holder.get('apellidos')) if p),
        'nif_titular': holder.get('nif') or '',
        'representante': represented,
        'cif_entidad_habilitada': _unwrap(farm.get('cifEntidadHabilitada')) or '',
    }


def _fetch_legal_masters(tenant_id: str) -> tuple[list[dict], list[dict]]:
    """Load active ROMA equipment and ROPO applicators/advisors (a treatment's own are frozen in its record)."""
    conn = cur = None
    equipos, aplicadores = [], []
    try:
        conn = psycopg2.connect(get_postgres_url())
        conn.cursor_factory = RealDictCursor
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM cue_equipo_aplicacion WHERE tenant_id = %s AND activo = true ORDER BY nombre",
            (tenant_id,),
        )
        equipos = [dict(r) for r in cur.fetchall()]
        cur.execute(
            "SELECT * FROM cue_aplicador_ropo WHERE tenant_id = %s AND activo = true ORDER BY nombre",
            (tenant_id,),
        )
        aplicadores = [dict(r) for r in cur.fetchall()]
    except Exception as exc:
        # ROMA equipment and ROPO cards are legal content of the notebook: a missing
        # read must abort, not print an empty register.
        logger.error("Could not load CUE legal masters for %s: %s", tenant_id, exc)
        err = SourceReadError(f"CUE legal masters unavailable: {exc}")
        err.entity_type = 'maestros'
        raise err from exc
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()
    return equipos, aplicadores


def _serialize_dates(row: dict) -> dict:
    out = dict(row)
    for k, v in list(out.items()):
        if hasattr(v, 'isoformat'):
            out[k] = v.isoformat()
    return out


def build_campaign_notebook(
    tenant_id: str,
    campaign: int,
    vulnerable_zone: bool = False,
) -> Dict[str, Any]:
    """Assemble the complete campaign CUE notebook from platform sources."""
    today = date.today()
    incidencias: List[Dict[str, Any]] = []

    # 1. Core entities: AgriFarm & AgriParcel
    # A failed read raises OrionReadError: a legal notebook is never built from a
    # partial view of the farm.
    farms = query_all('AgriFarm', tenant_id, {'q': ACTIVE_Q})
    # The holder of each farm (PND-773): CUE's holder table, never an entity id. Unreadable = no notebook.
    try:
        holders = load_holders(tenant_id, [f.get('id') for f in farms if isinstance(f, dict)]) if farms else {}
    except HolderStoreError:
        raise SourceReadError('CUE holder table unavailable') from None

    parcels = query_all('AgriParcel', tenant_id, {'q': ACTIVE_Q})
    # The crops parcels and operations link: the annex prints the crop of each parcel and treatment (PND-768).
    crops = {c['id']: c for c in query_all('AgriCrop', tenant_id) if isinstance(c, dict) and c.get('id')}
    parcel_map: Dict[str, dict] = {}
    legacy_crop: Dict[str, str] = {}
    parcel_rows: List[dict] = []
    total_area_ha = 0.0

    for p in parcels:
        if not isinstance(p, dict):
            continue
        pid = p.get('id', '')
        area = _float_or_none(p.get('area')) or 0.0
        total_area_ha += area
        row = {
            'id': pid,
            'nombre': _unwrap(p.get('name')) or pid.split(':')[-1],
            # The parcel's current cycle; a legacy free-text crop only without one.
            'cultivo': _linked_crop_text(p, crops) or _unwrap(p.get('cropType')) or _unwrap(p.get('hasCrop')) or '',
            'superficie_ha': round(area, 4),
            'riego': _unwrap(p.get('irrigation')) or _unwrap(p.get('irrigationSystem')) or '',
            # `category` is the kind of land (arable, vineyard…), never a SIGPAC reference: none is better than a false one.
            # The references as the legal copy reads them: declared ones first, else those computed from the geometry.
            'sigpac': _sigpac_text(p),
        }
        parcel_map[pid] = row
        # An operation without its own crop falls back to the legacy free text only: the parcel's link is its
        # CURRENT cycle, which is not the crop of an operation in a past campaign.
        legacy_crop[pid] = _unwrap(p.get('cropType')) or _unwrap(p.get('hasCrop')) or ''
        parcel_rows.append(row)

    # 2. Legal masters (ROMA + ROPO)
    equipos_raw, aplicadores_raw = _fetch_legal_masters(tenant_id)
    equipos = []
    for eq in equipos_raw:
        prox = eq.get('fecha_proxima_iteaf')
        vigente = (prox >= today) if isinstance(prox, date) else None
        if vigente is False:
            incidencias.append({
                'severidad': 'error',
                'bloque': 'equipos_roma',
                'codigo': 'ITEAF_CADUCADA',
                'mensaje': f"Equipo ROMA {eq.get('numero_roma')} ({eq.get('nombre')}) con ITEAF caducada ({prox.isoformat()}).",
            })
        item = _serialize_dates(eq)
        item['iteaf_vigente'] = vigente
        equipos.append(item)

    aplicadores = []
    for ap in aplicadores_raw:
        cad = ap.get('fecha_caducidad')
        vigente = (cad >= today) if isinstance(cad, date) else None
        if vigente is False:
            incidencias.append({
                'severidad': 'error',
                'bloque': 'personal_ropo',
                'codigo': 'CARNE_ROPO_CADUCADO',
                'mensaje': f"Carné ROPO {ap.get('numero_carne_ropo')} ({ap.get('nombre')}) caducado ({cad.isoformat()}).",
            })
        item = _serialize_dates(ap)
        item['carne_vigente'] = vigente
        aplicadores.append(item)

    # 3. Completed operations from field-operations (AgriParcelOperation). The plant protection ones are read
    # from the register instead (step 6): what was recorded, not what the operation says today.
    ops = query_all('AgriParcelOperation', tenant_id, {'q': 'status=="completed"'})

    fertilizaciones: List[dict] = []
    riegos: List[dict] = []
    siembras_labores: List[dict] = []
    cosechas: List[dict] = []
    observaciones: List[dict] = []
    from .legal_copy import seed_kilograms  # legal_copy imports this module

    for op in ops:
        if not isinstance(op, dict):
            continue
        day = _op_date(op)
        if not _in_campaign(day, campaign):
            continue
        op_type = _unwrap(op.get('operationType')) or ''
        parcel_urn = _unwrap(op.get('hasAgriParcel')) or _unwrap(op.get('refAgriParcel')) or ''
        p_info = parcel_map.get(parcel_urn, {})
        parcel_name = p_info.get('nombre') or parcel_urn.split(':')[-1]

        if op_type == 'fertilization':
            rec = {
                'operation_id': op.get('id', ''),
                'fecha': day,
                'parcela_id': parcel_urn,
                'parcela_nombre': parcel_name,
                'cultivo': _linked_crop_text(op, crops) or legacy_crop.get(parcel_urn, ''),
                **fertilization_fields(op),
            }
            fertilizaciones.append(rec)

        elif op_type == 'irrigation':
            riegos.append({
                'operation_id': op.get('id', ''),
                'fecha': day,
                'parcela_id': parcel_urn,
                'parcela_nombre': parcel_name,
                'volumen_m3_ha': _float_or_none(op.get('waterPerHectare')),
                'procedencia_agua': _unwrap(op.get('waterSource')) or '',
                'sistema_riego': _unwrap(op.get('irrigationSystem')) or p_info.get('riego', ''),
                'origen_dato': _unwrap(op.get('dataSource')) or 'manual',
                'notas': _unwrap(op.get('notes')) or '',
            })

        elif op_type in ('sowing', 'tillage'):
            siembras_labores.append({
                'operation_id': op.get('id', ''),
                'fecha': day,
                'tipo': op_type,
                'parcela_id': parcel_urn,
                'parcela_nombre': parcel_name,
                'detalle': (
                    f"{_unwrap(op.get('cropType')) or ''} {_unwrap(op.get('variety')) or ''}".strip()
                    if op_type == 'sowing'
                    else (_unwrap(op.get('tillageType')) or '')
                ),
                'dosis_siembra': _float_or_none(op.get('seedingRate')) if op_type == 'sowing' else None,
                'metodo_siembra': _unwrap(op.get('sowingMethod')) or '',
                'profundidad_cm': _float_or_none(op.get('tillageDepth')) if op_type == 'tillage' else None,
                # The seed sown: its lot and kilograms (official `batch` and `quantity`).
                'lote_semilla': (_unwrap(op.get('batch')) or '') if op_type == 'sowing' else '',
                'cantidad_semilla_kg': seed_kilograms(op.get('quantity')) if op_type == 'sowing' else None,
                'notas': _unwrap(op.get('notes')) or '',
            })

        elif op_type in ('harvesting', 'haymaking', 'baling'):
            cosechas.append({
                'operation_id': op.get('id', ''),
                'fecha': day,
                'tipo': op_type,
                'parcela_id': parcel_urn,
                'parcela_nombre': parcel_name,
                'cultivo': _linked_crop_text(op, crops) or _unwrap(op.get('cropType')) or legacy_crop.get(parcel_urn, ''),
                'cantidad_kg': _float_or_none(op.get('harvestedWeight')),
                'pacas': _float_or_none(op.get('baleCount')),
                'destino_lote': _unwrap(op.get('harvestBatch')) or _unwrap(op.get('destination')) or '',
                'notas': _unwrap(op.get('notes')) or '',
            })

        elif op_type == 'scouting':
            observaciones.append({
                'operation_id': op.get('id', ''),
                'fecha': day,
                'parcela_id': parcel_urn,
                'parcela_nombre': parcel_name,
                'plataforma': _unwrap(op.get('platformType')) or 'manual',
                'notas': _unwrap(op.get('notes')) or '',
            })

    # 4. FaST signed fertilization plans (read-only per parcel)
    planes_fast: Dict[str, dict] = {}
    fert_parcel_ids = {f['parcela_id'] for f in fertilizaciones if f.get('parcela_id')}
    for pid in sorted(fert_parcel_ids | set(parcel_map.keys())):
        summary = fetch_fast_plan_summary(tenant_id, pid, campaign)
        if summary:
            planes_fast[pid] = summary

    # 5. RD 1051/2022 fertilization campaign compliance
    fert_check = validate_fertilizacion_campanya(
        fertilizaciones,
        vulnerable_zone=vulnerable_zone,
        signed_plan_parcels=set(planes_fast.keys()),
    )
    for err in fert_check.get('errors', []):
        incidencias.append({'severidad': 'error', 'bloque': 'fertilizacion', **err})
    for warn in fert_check.get('warnings', []):
        incidencias.append({'severidad': 'warning', 'bloque': 'fertilizacion', **warn})

    # The limits above look at every completed operation; the table prints only the current records. A withdrawn one
    # is counted, an operation never recorded is listed apart.
    _mark_registration(tenant_id, fertilizaciones, 'AgriFertilize', 'fertilizacion', incidencias)
    fertilizaciones_anuladas = sum(1 for f in fertilizaciones if f['registro_siex'] == 'anulado')
    fert_sin_registrar = [f for f in fertilizaciones if f['registro_siex'] == 'pendiente']
    fertilizaciones = [f for f in fertilizaciones if f['registro_siex'] == 'vigente']

    # 6. The phytosanitary register: the same rows its CSV and JSON export gives for the campaign.
    register, pending = _read_register(tenant_id, campaign)
    tratamientos = treatment_rows(register, parcel_map)
    _flag_treatments(tratamientos, incidencias)
    sin_registrar = unregistered_rows(pending, incidencias) + [
        {'operation_id': f['operation_id'], 'fecha': f['fecha'], 'parcela_nombre': f['parcela_nombre'],
         'producto': f['producto'], 'tipo': 'fertilizacion', 'motivo': 'sin_registrar',
         'estado': 'Completado, sin registrar'} for f in fert_sin_registrar]
    sin_registrar.sort(key=lambda r: (r['fecha'], r['parcela_nombre'], r['operation_id']))
    usos_semilla = seed_use_rows(register, parcel_map)
    _attach_seed_uses(siembras_labores, usos_semilla, sin_registrar, incidencias)
    tratamientos_semilla, tratamientos_espacios = direct_record_rows(register)

    # Sort all operational tables chronologically
    for lst in (tratamientos, fertilizaciones, riegos, siembras_labores, cosechas, observaciones):
        lst.sort(key=lambda r: (r.get('fecha', ''), r.get('parcela_nombre', '')))

    return {
        'campanya': campaign,
        'generado_en': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
        'tenant_id': tenant_id,
        'zona_vulnerable_nitratos': vulnerable_zone,
        'explotaciones': [_farm_row(f, holders.get(f.get('id')) or {}) for f in farms if isinstance(f, dict)],
        'resumen': {
            'total_parcelas': len(parcel_rows),
            'superficie_total_ha': round(total_area_ha, 4),
            'tratamientos': len(tratamientos),
            'operaciones_sin_registrar': len(sin_registrar),
            'fertilizaciones_anuladas': fertilizaciones_anuladas,
            'registros_anulados': sum(1 for r in register if r['estado_registro'] == 'anulado'),
            'fertilizaciones': len(fertilizaciones),
            'riegos': len(riegos),
            'siembras_y_labores': len(siembras_labores),
            'cosechas': len(cosechas),
            'planes_fast_firmados': len(planes_fast),
            'errores_inspeccion': sum(1 for i in incidencias if i.get('severidad') == 'error'),
            'advertencias_inspeccion': sum(1 for i in incidencias if i.get('severidad') == 'warning'),
        },
        'parcelas': parcel_rows,
        'equipos_roma': equipos,
        'personal_ropo': aplicadores,
        'tratamientos_fitosanitarios': tratamientos,
        'sin_registrar': sin_registrar,
        'fertilizaciones': fertilizaciones,
        'planes_abonado_fast': planes_fast,
        'riegos': riegos,
        'siembras_y_labores': siembras_labores,
        'usos_semilla_tratada': usos_semilla,
        'tratamientos_semilla': tratamientos_semilla,
        'tratamientos_espacios_cerrados': tratamientos_espacios,
        'cosechas': cosechas,
        'observaciones': observaciones,
        'incidencias': incidencias,
    }
