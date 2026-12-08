#!/usr/bin/env python3
# =============================================================================
# CUE Business Rules Engine — SIEX Validation
# =============================================================================
# A recorded phytosanitary treatment is judged against the MAPA catalogue (migration 011,
# loaded by app.etl.mapa_catalog) as it stood on the treatment date. Contract: phase A v3,
# frozen 2026-12-06 with four adjustments (internal docs).
#
# Golden rule: `valido` only when every rule was judged; `no_valido` only with positive
# proof; anything else is `no_validado` with its cause.

import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional

import psycopg2

from ..common.db import get_postgres_url
from ..etl.mapa_catalog import norm_registro

logger = logging.getLogger(__name__)


class RulesUnavailable(Exception):
    """The product masters could not be read. Never a verdict on the treatment."""


def _get_pg_conn():
    return psycopg2.connect(get_postgres_url())


def plazo_registro(
    fecha_aplicacion: date, fecha_registro: Optional[date] = None
) -> tuple[bool, str]:
    """Registration window: a warning (never an error) past 30 days; SIEX allows rectification."""
    if not fecha_registro:
        fecha_registro = date.today()

    dias_transcurridos = (fecha_registro - fecha_aplicacion).days
    if dias_transcurridos > 30:
        return True, (
            f'Advertencia: Han transcurrido {dias_transcurridos} días desde la aplicación. '
            f'El plazo legal es de 30 días. Se permite el registro con versionado.'
        )
    return True, ''


def validate_fertilizacion_campanya(
    fertilizaciones: list,
    vulnerable_zone: bool = False,
    signed_plan_parcels: Optional[set] = None,
) -> dict:
    """Validate campaign fertilization records against RD 1051/2022 rules.

    Checks:
      1. ZVN organic nitrogen limit (170 kg N orgánico / ha·año per parcel).
      2. Organic fertilizer incorporation method/timing (Annex V).
      3. Signed FaST fertilization plan coverage per fertilized parcel.
    """
    errors = []
    warnings = []
    organic_n_by_parcel: dict[str, float] = {}
    parcel_names: dict[str, str] = {}

    for f in fertilizaciones:
        pid = f.get('parcela_id') or 'sin_parcela'
        parcel_names[pid] = f.get('parcela_nombre') or pid
        if f.get('organico'):
            n_kg = float(f.get('n_aplicado_kg_ha') or 0.0)
            organic_n_by_parcel[pid] = organic_n_by_parcel.get(pid, 0.0) + n_kg
            if not f.get('metodo_incorporacion'):
                warnings.append({
                    'codigo': 'INCORPORACION_ORGANICO_SIN_REGISTRAR',
                    'parcela_id': pid,
                    'mensaje': f"Abonado orgánico del {f.get('fecha', '')} en {parcel_names[pid]} sin método de incorporación (RD 1051/2022 Anexo V).",
                })

    if vulnerable_zone:
        for pid, total_n in organic_n_by_parcel.items():
            if total_n > 170.0:
                errors.append({
                    'codigo': 'ZVN_LIMITE_N_ORGANICO_EXCEDIDO',
                    'parcela_id': pid,
                    'mensaje': f"Parcela {parcel_names[pid]}: {round(total_n, 2)} kg N orgánico/ha·año supera el límite legal de 170 kg N/ha en ZVN.",
                })

    if signed_plan_parcels is not None:
        fertilized_parcels = {f.get('parcela_id') for f in fertilizaciones if f.get('parcela_id')}
        for pid in sorted(fertilized_parcels - signed_plan_parcels):
            warnings.append({
                'codigo': 'SIN_PLAN_ABONADO_FIRMADO',
                'parcela_id': pid,
                'mensaje': f"Parcela {parcel_names.get(pid, pid)} tiene fertilizaciones registradas pero no consta Plan de Abonado firmado en FaST.",
            })

    return {
        'valid': len(errors) == 0,
        'errors': errors,
        'warnings': warnings,
    }


# --- phytosanitary treatments ----------------------------------------------------------------

# «No procede» = no safety interval applies (distinct from an unknown one).
_PLAZO_NO_APLICA = frozenset({'NO PROCEDE', 'NP', 'N.P.'})
_PLAZO_DIAS = re.compile(r'^(\d{1,4})$')
_EPPO = re.compile(r'^[0-9A-Z]{5,6}$')
# Months a cancelled product may still be used after its sale limit (Reg. (CE) 1107/2009 art. 46).
# ASSUMPTION: 12 months after FechaLimiteVenta (art. 46 allows at most 18 months from the withdrawal
# for sale and use together); pending confirmation.
GRACIA_USO_MESES = 12

_PRODUCT_SQL = (
    'SELECT numero_registro, nombre_comercial, estado, fecha_registro, fecha_limite_venta, usos_cargados, '
    'version_catalogo FROM cue_producto_ropo WHERE numero_registro = %s AND version_catalogo IS NOT NULL ')
_USES_SQL = (
    'SELECT codigo_cultivo, cultivo, plaga, dosis_minima, dosis_maxima, unidad_dosis, plazo_seguridad_texto, '
    'aplicaciones_texto, intervalo_texto, bbch, condicionamiento FROM cue_producto_ropo_uso '
    'WHERE numero_registro = %s AND version_catalogo IS NOT NULL AND codigo_cultivo IS NOT NULL ')
_AT_DAY = 'AND fecha_inicio_validez <= %s AND (fecha_fin_validez IS NULL OR fecha_fin_validez > %s)'
_OPEN = 'AND fecha_fin_validez IS NULL'


@dataclass(frozen=True)
class _Request:
    numero_registro: str
    dosis: Optional[Decimal]
    unidad_dosis: Optional[str]
    cultivo_eppo: Optional[str]
    cultivo_nombre: Optional[str]
    plaga: Optional[str]
    fecha: date
    fecha_cosecha: Optional[date]


def _verdict(estado, causa=None, motivos=(), avisos=(), version=None):
    return {'estado': estado, 'causa': causa, 'motivos': list(motivos), 'avisos': list(avisos),
            'version_catalogo': version.isoformat() if version else None}


def _fold(text: Optional[str]) -> str:
    """Case, accents and spacing do not make two names different."""
    plain = unicodedata.normalize('NFKD', text or '')
    plain = ''.join(ch for ch in plain if not unicodedata.combining(ch))
    return ' '.join(plain.casefold().split())


def _unit(text: Optional[str]) -> str:
    return ''.join((text or '').split()).casefold()


def _decimal(value) -> Optional[Decimal]:
    if value is None or value == '':
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _num(value: Decimal) -> str:
    """1.25, 11.5, 2 — never the column scale (11.5000)."""
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _stem(code: str) -> str:
    """A MAPA crop code without its trailing 00 pairs: its place in the crop tree."""
    while code.endswith('00'):
        code = code[:-2]
    return code


def _covers(use_code: str, crop_code: str) -> bool:
    """A use on a crop or on any group above it applies to the crop."""
    return _stem(crop_code).startswith(_stem(use_code))


def _add_months(day: date, months: int) -> date:
    year, month = divmod(day.month - 1 + months, 12)
    year += day.year
    month += 1
    for d in (day.day, 30, 29, 28):
        try:
            return day.replace(year=year, month=month, day=d)
        except ValueError:
            continue
    raise ValueError(day)


def _loads(cur) -> tuple[Optional[date], Optional[date]]:
    """(first, last) MAPA date of the catalogue loads that succeeded."""
    cur.execute("SELECT min(fecha_mapa), max(fecha_mapa) FROM cue_catalogo_carga WHERE resultado = 'ok'")
    return cur.fetchone()


def _version_of(cur, day: Optional[date]) -> Optional[date]:
    if day is None:
        cur.execute("SELECT max(fecha_mapa) FROM cue_catalogo_carga WHERE resultado = 'ok'")
    else:
        cur.execute("SELECT max(fecha_mapa) FROM cue_catalogo_carga WHERE resultado = 'ok' AND fecha_mapa <= %s",
                    (day,))
    return cur.fetchone()[0]


def _product(cur, numero: str, at: Optional[date]):
    if at is None:
        cur.execute(_PRODUCT_SQL + _OPEN, (numero,))
    else:
        cur.execute(_PRODUCT_SQL + _AT_DAY, (numero, at, at))
    rows = cur.fetchall()
    if len(rows) > 1:  # the loader keeps one open version per product (unique index): never guess
        raise RulesUnavailable(f'cue_producto_ropo: {len(rows)} versions of {numero} on {at}')
    return rows[0] if rows else None


def _uses(cur, numero: str, at: Optional[date]) -> list[dict]:
    if at is None:
        cur.execute(_USES_SQL + _OPEN, (numero,))
    else:
        cur.execute(_USES_SQL + _AT_DAY, (numero, at, at))
    cols = ('codigo_cultivo', 'cultivo', 'plaga', 'dosis_minima', 'dosis_maxima', 'unidad_dosis', 'plazo',
            'aplicaciones', 'intervalo', 'bbch', 'condicionamiento')
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _crop_codes(cur, eppo: Optional[str], nombre: Optional[str]) -> list[str]:
    """MAPA crop codes of the treated crop: by EPPO code first, by name only without an EPPO match.

    The MAPA lists one species as a growing crop (tipo Vegetal) and as a harvested product (Producto):
    ASSUMPTION: a treatment recorded on a parcel is on the growing crop, so when a Vegetal crop
    matches, only the Vegetal ones count.
    """
    found: list[tuple[str, str]] = []
    code = (eppo or '').strip().upper()
    if _EPPO.match(code):
        cur.execute('SELECT codigo_cultivo, tipo FROM cue_cultivo_mapa WHERE %s = ANY(eppo) ORDER BY 1', (code,))
        found = cur.fetchall()
    if not found and (nombre or '').strip():
        cur.execute('SELECT codigo_cultivo, tipo, nombre FROM cue_cultivo_mapa ORDER BY 1')
        wanted = _fold(nombre)
        found = [(c, t) for c, t, n in cur.fetchall() if _fold(n) == wanted]
    growing = [c for c, t in found if _fold(t) == 'vegetal']
    return growing or [c for c, _ in found]


def _maxima(use: dict) -> Optional[list[Decimal]]:
    """Candidate legal maxima of one use row, or None when the row gives none.

    MAPA writes a single dose as Min > 0 with Max = 0 (the maximum is Min). Min > Max > 0 is an
    error in the source: both values may be the maximum.
    """
    lo, hi = _decimal(use['dosis_minima']), _decimal(use['dosis_maxima'])
    if hi is not None and hi > 0:
        return [hi, lo] if lo is not None and lo > hi else [hi]
    if lo is not None and lo > 0:
        return [lo]
    return None


def _plazo(text: Optional[str]) -> tuple[str, Optional[int]]:
    """('no_aplica', None) | ('dias', n) | ('otro', None) for a MAPA safety-interval text."""
    t = ' '.join((text or '').upper().split())
    if t in _PLAZO_NO_APLICA:
        return 'no_aplica', None
    m = _PLAZO_DIAS.match(t)
    if m:
        return 'dias', int(m.group(1))
    return 'otro', None


def _conditions(uses: list[dict]) -> list[str]:
    return sorted({u['condicionamiento'] for u in uses if u['condicionamiento']})


def _dose_rule(req: _Request, uses: list[dict]) -> tuple[Optional[str], Optional[str], list, list]:
    """(estado, causa, motivos, avisos) of the dose against every row of the use (adjustment 3)."""
    if req.dosis is None or req.dosis <= 0:
        return 'no_validado', 'sin_dosis', [], []
    pool, unknown, incomparable = [], 0, 0
    for u in uses:
        maxima = _maxima(u)
        if maxima is None:
            unknown += 1
        elif not _unit(u['unidad_dosis']) or _unit(u['unidad_dosis']) != _unit(req.unidad_dosis):
            # An empty unit on either side proves nothing about the dose.
            incomparable += 1
        else:
            pool.extend(maxima)
    if incomparable:
        units = sorted({u['unidad_dosis'] or '' for u in uses})
        return 'no_validado', 'unidad_no_comparable', [], [
            {'rule': 'dosis_unidades', 'unidades': units,
             'message': f"Unidades de la dosis máxima autorizada: {', '.join(units)}"}]
    if unknown:
        return 'no_validado', 'dosis_maxima_desconocida', [], []
    low, high = min(pool), max(pool)
    unit = req.unidad_dosis
    if req.dosis <= low:
        return None, None, [], []
    if req.dosis > high:
        return 'no_valido', None, [{
            'rule': 'dosis_legal', 'dosis_maxima': float(high), 'unidad': unit,
            'message': f'La dosis aplicada ({_num(req.dosis)} {unit}) supera la dosis máxima autorizada ({_num(high)} {unit})'}], []
    return 'no_validado', 'uso_ambiguo', [], [{
        'rule': 'dosis_segun_condiciones', 'dosis_minima_de_maximos': float(low), 'dosis_maxima_de_maximos': float(high),
        'unidad': unit, 'condicionamientos': _conditions(uses),
        'message': f'La dosis máxima depende de las condiciones del uso: entre {_num(low)} y {_num(high)} {unit}'}]


def _safety_rule(req: _Request, uses: list[dict]) -> tuple[Optional[str], Optional[str], list, list]:
    """(estado, causa, motivos, avisos) of the safety interval (adjustment 2: without harvest, a warning)."""
    kinds = [_plazo(u['plazo']) for u in uses]
    days = [n for k, n in kinds if k == 'dias']
    others = sorted({u['plazo'] or '' for u, (k, _) in zip(uses, kinds) if k == 'otro'})
    if req.fecha_cosecha is None:
        avisos = []
        if days:
            longest = max(days)
            avisos.append({'rule': 'plazo_seguridad_pendiente', 'plazo_dias': longest,
                           'cosecha_no_antes_de': (req.fecha + timedelta(days=longest)).isoformat(),
                           'message': f'Plazo de seguridad: {longest} días; cosechar a partir del '
                                      f'{(req.fecha + timedelta(days=longest)).isoformat()}'})
        if others:
            avisos.append({'rule': 'plazo_seguridad_texto', 'textos': others,
                           'message': f"Plazo de seguridad según el registro: {'; '.join(others)}"})
        return None, None, [], avisos
    if others:
        # ASSUMPTION: a safety interval written as free text is not judged by the engine.
        return 'no_validado', 'plazo_no_interpretable', [], [
            {'rule': 'plazo_seguridad_texto', 'textos': others,
             'message': f"Plazo de seguridad según el registro: {'; '.join(others)}"}]
    elapsed = (req.fecha_cosecha - req.fecha).days
    needed = [n if k == 'dias' else 0 for k, n in kinds]
    if elapsed >= max(needed):
        return None, None, [], []
    if elapsed == 0:
        # ASSUMPTION: a harvest on the treatment day may have been before it (hours not compared).
        return 'no_validado', 'cosecha_mismo_dia', [], []
    if elapsed < min(needed):
        return 'no_valido', None, [{
            'rule': 'plazo_seguridad', 'plazo_dias': min(needed), 'dias_hasta_cosecha': elapsed,
            'message': f'Plazo de seguridad de {min(needed)} días; la cosecha fue a los {elapsed} días'}], []
    return 'no_validado', 'uso_ambiguo', [], [{
        'rule': 'plazo_segun_condiciones', 'plazos_dias': sorted(set(needed)), 'condicionamientos': _conditions(uses),
        'message': f'El plazo de seguridad depende de las condiciones del uso: entre {min(needed)} y {max(needed)} días'}]


def _use_warnings(uses: list[dict]) -> list[dict]:
    """What the engine does not judge (needs the campaign or free text): shown as warnings."""
    out = []
    for key, rule in (('aplicaciones', 'aplicaciones'), ('intervalo', 'intervalo_aplicaciones'), ('bbch', 'bbch')):
        values = sorted({u[key] for u in uses if u[key]})
        if values:
            out.append({'rule': rule, 'valores': values, 'message': '; '.join(values)})
    conditions = _conditions(uses)
    if conditions:
        out.append({'rule': 'condicionamiento', 'valores': conditions, 'message': '; '.join(conditions)})
    return out


def _accepted_pests(applicable: list[dict], leaves: list[str]) -> list[dict]:
    """The pests the engine accepts for this product and crop, as a warning listing their MAPA names.

    A pest is offered only when its uses cover every leaf crop, the same test the verdict applies, so
    a name taken from the list never comes back ``plaga_no_mapeada`` or ``cultivo_ambiguo``. One name per
    folded form (the first in sort order); empty list = no warning.
    """
    by_fold: dict[str, list[dict]] = {}
    for u in applicable:
        if (u['plaga'] or '').strip():
            by_fold.setdefault(_fold(u['plaga']), []).append(u)
    names = sorted(min(u['plaga'].strip() for u in uses) for uses in by_fold.values()
                   if all(any(_covers(u['codigo_cultivo'], c) for u in uses) for c in leaves))
    if not names:
        return []
    return [{'rule': 'plagas_cultivo', 'valores': names,
             'message': f"Plagas o agentes autorizados en el cultivo: {', '.join(names)}"}]


def _judge(cur, req: _Request, at: Optional[date]) -> dict:
    """Verdict against the catalogue of day ``at`` (None = the catalogue loaded now)."""
    version = _version_of(cur, at)
    prod = _product(cur, req.numero_registro, at)
    if prod is None:
        return _verdict('no_validado', 'registro_no_encontrado', version=version)
    _, nombre, estado, fecha_registro, limite_venta, usos_cargados, _ = prod
    d = req.fecha
    if fecha_registro and d < fecha_registro:
        return _verdict('no_valido', motivos=[{
            'rule': 'producto_autorizado', 'fecha_registro': fecha_registro.isoformat(),
            'message': f'"{nombre}" se inscribió en el registro el {fecha_registro.isoformat()}, '
                       f'después del tratamiento'}], version=version)
    if estado == 'cancelado':
        if limite_venta is None:
            return _verdict('no_validado', 'fecha_limite_venta_ausente', version=version)
        fin_uso = _add_months(limite_venta, GRACIA_USO_MESES)
        if d > fin_uso:
            return _verdict('no_valido', motivos=[{
                'rule': 'producto_autorizado', 'fecha_limite_venta': limite_venta.isoformat(),
                'fecha_fin_uso': fin_uso.isoformat(),
                'message': f'"{nombre}" está cancelado: venta hasta el {limite_venta.isoformat()} y uso '
                           f'hasta el {fin_uso.isoformat()}'}], version=version)
        if d > limite_venta:
            return _verdict('no_validado', 'periodo_gracia_uso', avisos=[{
                'rule': 'periodo_gracia_uso', 'fecha_limite_venta': limite_venta.isoformat(),
                'message': f'"{nombre}" está cancelado; venta hasta el {limite_venta.isoformat()}'}],
                version=version)
    elif estado == 'suspendido':
        return _verdict('no_validado', 'producto_suspendido', version=version)
    elif estado != 'autorizado':
        return _verdict('no_validado', 'estado_desconocido', version=version)
    if not usos_cargados:
        return _verdict('no_validado', 'usos_no_cargados', version=version)
    if not ((req.cultivo_eppo or '').strip() or (req.cultivo_nombre or '').strip()):
        return _verdict('no_validado', 'sin_cultivo', version=version)
    codes = _crop_codes(cur, req.cultivo_eppo, req.cultivo_nombre)
    if not codes:
        return _verdict('no_validado', 'cultivo_no_mapeado', version=version)

    uses = _uses(cur, req.numero_registro, at)
    applicable = [u for u in uses if any(_covers(u['codigo_cultivo'], c) for c in codes)]
    if not applicable:
        if any(_covers(c, u['codigo_cultivo']) for u in uses for c in codes):
            # Uses only on a more specific crop: the record does not say which one.
            return _verdict('no_validado', 'cultivo_ambiguo', version=version)
        return _verdict('no_valido', motivos=[{
            'rule': 'producto_autorizado_cultivo', 'codigos_cultivo': codes,
            'message': f'"{nombre}" no tiene ningún uso autorizado para ese cultivo ni para sus grupos'}],
            version=version)
    # One EPPO code (or name) may name several MAPA crops. A group above another mapped crop adds
    # nothing; siblings (e.g. a crop and its forage form) must all be covered, or the use is unproven.
    leaves = [c for c in codes if not any(o != c and _covers(c, o) for o in codes)]
    if not all(any(_covers(u['codigo_cultivo'], c) for u in uses) for c in leaves):
        return _verdict('no_validado', 'cultivo_ambiguo', version=version)
    accepted = _accepted_pests(applicable, leaves)
    if not (req.plaga or '').strip():
        maxima = sorted({f"{_num(m)} {u['unidad_dosis'] or ''}".strip()
                         for u in applicable for m in (_maxima(u) or [])})
        avisos = [{'rule': 'dosis_maxima_cultivo', 'valores': maxima,
                   'message': f"Dosis máximas autorizadas en el cultivo: {', '.join(maxima)}"}] if maxima else []
        return _verdict('no_validado', 'sin_plaga', avisos=avisos + accepted, version=version)
    wanted = _fold(req.plaga)
    matched = [u for u in applicable if _fold(u['plaga']) == wanted]
    if not matched:
        return _verdict('no_validado', 'plaga_no_mapeada', avisos=accepted, version=version)
    # Every sibling crop must hold the use for THIS pest, or the treated one may lack it.
    if not all(any(_covers(u['codigo_cultivo'], c) for u in matched) for c in leaves):
        return _verdict('no_validado', 'cultivo_ambiguo', version=version)

    results = [_dose_rule(req, matched), _safety_rule(req, matched)]
    motivos = [m for _, _, ms, _ in results for m in ms]
    avisos = [a for _, _, _, av in results for a in av] + _use_warnings(matched)
    if motivos:
        return _verdict('no_valido', motivos=motivos, avisos=avisos, version=version)
    causa = next((c for e, c, _, _ in results if e == 'no_validado'), None)
    if causa:
        return _verdict('no_validado', causa, avisos=avisos, version=version)
    return _verdict('valido', avisos=avisos, version=version)


def assess_tratamiento(
    numero_registro: str,
    dosis: Optional[float],
    cultivo_eppo: Optional[str],
    cultivo_nombre: Optional[str],
    plaga: Optional[str],
    fecha_aplicacion: date,
    fecha_cosecha: Optional[date] = None,
    fecha_registro: Optional[date] = None,
    unidad_dosis: Optional[str] = None,
) -> dict:
    """Qualify a recorded treatment: the record is kept whatever the verdict (contract v2.2, §1).

    Returns ``{'estado': 'valido'|'no_valido'|'no_validado', 'causa', 'motivos', 'avisos',
    'version_catalogo'}``. Raises RulesUnavailable when the catalogue cannot be read: no verdict
    is made up.
    """
    numero = norm_registro(numero_registro)
    if not numero:
        return _verdict('no_validado', 'sin_numero_registro')
    if fecha_cosecha is not None and fecha_cosecha < fecha_aplicacion:
        fecha_cosecha = None  # a harvest before the treatment belongs to an earlier crop: no harvest yet
    req = _Request(numero, _decimal(dosis), unidad_dosis, cultivo_eppo, cultivo_nombre, plaga,
                   fecha_aplicacion, fecha_cosecha)
    window = []
    _, aviso = plazo_registro(fecha_aplicacion, fecha_registro)
    if aviso:
        window.append({'rule': 'plazo_registro', 'message': aviso})
    conn = cur = None
    try:
        conn = _get_pg_conn()
        cur = conn.cursor()
        first, _ = _loads(cur)
        if first is None:
            return _verdict('no_validado', 'catalogo_vacio', avisos=window)
        if fecha_aplicacion < first:
            # The catalogue says nothing about days before its first load; what it says today is a hint.
            today = _judge(cur, req, None)
            hint = {'rule': 'catalogo_actual', 'estado': today['estado'], 'causa': today['causa'],
                    'motivos': [m['rule'] for m in today['motivos']],
                    'message': 'Juicio con el catálogo actual, solo orientativo'}
            return _verdict('no_validado', 'catalogo_posterior', avisos=[hint] + window,
                            version=_version_of(cur, None))
        verdict = _judge(cur, req, fecha_aplicacion)
        verdict['avisos'] += window
        return verdict
    except RulesUnavailable:
        raise
    except Exception as e:
        logger.error('phytosanitary catalogue unreadable: no verdict',
                     extra={'numero_registro': numero, 'error': str(e)})
        raise RulesUnavailable('catalogo') from e
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


def validate_tratamiento(
    numero_registro: str,
    dosis: Optional[float],
    cultivo: str,
    plaga: str,
    fecha_aplicacion: date,
    fecha_cosecha: Optional[date] = None,
    fecha_registro: Optional[date] = None,
    unidad_dosis: Optional[str] = None,
) -> dict:
    """The same verdict as assess_tratamiento, for the pre-check route: ``valid`` only when `valido`.

    ``cultivo`` is an EPPO code or a crop name.
    """
    try:
        # A short crop name looks like an EPPO code: the engine tries it as a code, then as a name.
        v = assess_tratamiento(numero_registro, dosis, cultivo, cultivo, plaga, fecha_aplicacion,
                               fecha_cosecha=fecha_cosecha, fecha_registro=fecha_registro,
                               unidad_dosis=unidad_dosis)
    except RulesUnavailable as e:
        logger.error(f"Product masters unavailable, treatment not validated: {e}")
        return {'valid': False, 'estado': None, 'causa': 'maestros_no_disponibles',
                'errors': [{'rule': 'maestros_no_disponibles',
                            'message': 'No se pudieron leer los maestros de productos'}],
                'warnings': []}
    return {'valid': v['estado'] == 'valido', 'estado': v['estado'], 'causa': v['causa'],
            'errors': v['motivos'], 'warnings': v['avisos'], 'version_catalogo': v['version_catalogo']}
