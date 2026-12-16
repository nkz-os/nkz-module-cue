"""Reads of the MAPA phytosanitary catalogue for the API (listing, detail, verdict, state).

Same rows and the same crop rules as the treatment engine (rules/engine.py): only rows loaded
from the MAPA (``version_catalogo`` not null), crops mapped by EPPO code then name, uses on a
crop group apply to its crops. Source: MAPA, Registro de Productos Fitosanitarios.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from .etl.mapa_catalog import norm_registro
from .rules import engine

FUENTE = 'MAPA — Registro de Productos Fitosanitarios'
MAX_LIMIT = 200

_PRODUCT_COLS = ('numero_registro', 'nombre_comercial', 'ingrediente_activo', 'tipo', 'estado', 'titular',
                 'formulado', 'dosis_maxima', 'unidad_dosis', 'plazo_seguridad_dias', 'fecha_registro',
                 'fecha_caducidad', 'fecha_limite_venta', 'usos_cargados', 'version_catalogo',
                 'fecha_inicio_validez', 'fecha_fin_validez')
_USE_COLS = ('codigo_cultivo', 'cultivo', 'codigo_agente', 'plaga', 'dosis_minima', 'dosis_maxima',
             'unidad_dosis', 'plazo_seguridad_texto', 'aplicaciones_texto', 'intervalo_texto',
             'volumen_caldo_texto', 'bbch', 'condicionamiento', 'tipo_usuario', 'ambito', 'sistema_cultivo',
             'metodo_aplicacion')
_OPEN = 'fecha_fin_validez IS NULL AND version_catalogo IS NOT NULL'


def _json(value):
    if isinstance(value, date):  # also datetime
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _rows(cur, cols) -> list[dict]:
    return [{c: _json(v) for c, v in zip(cols, r)} for r in cur.fetchall()]


def _coverage(use_codes: set[str], codes: list[str]) -> Optional[str]:
    """`cultivo` when the engine could judge the crop on these uses, `ambigua` when it could not, None if unrelated."""
    applicable = any(engine._covers(u, c) for u in use_codes for c in codes)
    if not applicable:
        return 'ambigua' if any(engine._covers(c, u) for u in use_codes for c in codes) else None
    leaves = [c for c in codes if not any(o != c and engine._covers(c, o) for o in codes)]
    return 'cultivo' if all(any(engine._covers(u, c) for u in use_codes) for c in leaves) else 'ambigua'


def _crop_coverage(cur, codes: list[str]) -> dict[str, str]:
    """Registry number -> `cultivo` | `ambigua`, for the products with open uses related to the crop."""
    cur.execute(f'SELECT numero_registro, array_agg(DISTINCT codigo_cultivo) FROM cue_producto_ropo_uso '
                f'WHERE {_OPEN} AND codigo_cultivo IS NOT NULL GROUP BY 1')
    found = {numero: _coverage(set(use_codes), codes) for numero, use_codes in cur.fetchall()}
    return {numero: cov for numero, cov in found.items() if cov}


def list_products(q: Optional[str] = None, cultivo: Optional[str] = None, cultivo_eppo: Optional[str] = None,
                  estado: Optional[str] = 'autorizado', page: int = 1, limit: int = MAX_LIMIT,
                  ambiguos: bool = False) -> list[dict]:
    """Open catalogue products, by name, active substance or number, and by crop (with its groups).

    By crop, only products the engine would judge on that crop (``cobertura`` = cultivo): readers
    take every row as authorised. ``ambiguos`` adds the ones it could not judge (for a picker).
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = (max(1, int(page)) - 1) * limit
    conn = engine._get_pg_conn()
    try:
        cur = conn.cursor()
        where, args = [_OPEN], []
        coverage: dict[str, str] = {}
        if (cultivo or '').strip() or (cultivo_eppo or '').strip():
            codes = engine._crop_codes(cur, cultivo_eppo, cultivo)
            if not codes:
                return []
            coverage = {n: cov for n, cov in _crop_coverage(cur, codes).items() if cov == 'cultivo' or ambiguos}
            if not coverage:
                return []
            where.append('numero_registro = ANY(%s)')
            args.append(sorted(coverage))
        if estado:
            where.append('estado = %s')
            args.append(estado)
        if (q or '').strip():
            term = q.strip()
            where.append('(nombre_comercial ILIKE %s OR ingrediente_activo ILIKE %s OR numero_registro ILIKE %s '
                         'OR numero_registro = %s)')
            args += [f'%{term}%', f'%{term}%', f'%{term}%', norm_registro(term)]
        cur.execute(f"SELECT {', '.join(_PRODUCT_COLS)} FROM cue_producto_ropo WHERE {' AND '.join(where)} "
                    'ORDER BY nombre_comercial, numero_registro LIMIT %s OFFSET %s', args + [limit, offset])
        products = _rows(cur, _PRODUCT_COLS)
        if products:
            cur.execute(f'SELECT numero_registro, array_agg(DISTINCT cultivo ORDER BY cultivo), '
                        f'array_agg(DISTINCT plaga ORDER BY plaga) FROM cue_producto_ropo_uso '
                        f'WHERE {_OPEN} AND numero_registro = ANY(%s) GROUP BY 1',
                        ([p['numero_registro'] for p in products],))
            uses = {n: (c, p) for n, c, p in cur.fetchall()}
            for p in products:
                crops, pests = uses.get(p['numero_registro'], ([], []))
                # Kept for older readers: the names of the crops and agents of the open uses.
                p['cultivos_autorizados'], p['plagas_autorizadas'] = crops, pests
                if coverage:
                    p['cobertura'] = coverage[p['numero_registro']]
        return products
    finally:
        conn.close()


def product_detail(numero_registro: str) -> Optional[dict]:
    """The open version of one product, with its open uses (None if the catalogue does not have it)."""
    numero = norm_registro(numero_registro)
    conn = engine._get_pg_conn()
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT {', '.join(_PRODUCT_COLS)} FROM cue_producto_ropo "
                    f'WHERE numero_registro = %s AND {_OPEN}', (numero,))
        rows = _rows(cur, _PRODUCT_COLS)
        if not rows:
            return None
        product = rows[0]
        cur.execute(f"SELECT {', '.join(_USE_COLS)} FROM cue_producto_ropo_uso "
                    f'WHERE numero_registro = %s AND {_OPEN} ORDER BY cultivo, plaga, id', (numero,))
        product['usos'] = _rows(cur, _USE_COLS)
        product['cultivos_autorizados'] = sorted({u['cultivo'] for u in product['usos'] if u['cultivo']})
        product['plagas_autorizadas'] = sorted({u['plaga'] for u in product['usos'] if u['plaga']})
        return product
    finally:
        conn.close()


# The on-device picker: shape of a compact row. Adding, removing or reordering a column is a new format.
COMPACT_FORMAT = 1
_COMPACT_COLS = ('numero_registro', 'nombre_comercial', 'ingrediente_activo', 'estado', 'fecha_registro',
                 'fecha_limite_venta')


class CatalogueEmpty(Exception):
    """No catalogue has been loaded: never answered as a catalogue without products."""


def _snapshot():
    """A connection whose reads all see one moment: the version named is the version of the rows."""
    conn = engine._get_pg_conn()
    conn.set_session(isolation_level='REPEATABLE READ', readonly=True)
    return conn


def _version(cur) -> tuple[str, str]:
    """(version, MAPA date) of the catalogue loaded now. The load id tells apart two loads of one MAPA date."""
    cur.execute("SELECT id, fecha_mapa FROM cue_catalogo_carga WHERE resultado = 'ok' ORDER BY id DESC LIMIT 1")
    row = cur.fetchone()
    if row is None:
        raise CatalogueEmpty()
    return f'{row[1].isoformat()}.{row[0]}', row[1].isoformat()


def compact(known: Optional[str] = None) -> dict:
    """Every product of the catalogue, whatever its state, to search on the device.

    ``known`` is the version the device has: when it is this one, only that is said. Raises CatalogueEmpty.
    """
    conn = _snapshot()
    try:
        cur = conn.cursor()
        version, fecha = _version(cur)
        if known and known == version:
            return {'formato': COMPACT_FORMAT, 'version': version, 'sin_cambios': True}
        cur.execute(f"SELECT {', '.join(_COMPACT_COLS)} FROM cue_producto_ropo WHERE {_OPEN} "
                    'ORDER BY nombre_comercial, numero_registro')
        rows = [[_json(v) for v in r] for r in cur.fetchall()]
    finally:
        conn.close()
    return {'formato': COMPACT_FORMAT, 'version': version, 'fecha_mapa': fecha, 'fuente': FUENTE, 'productos': rows}


def crop_coverage(cultivo: Optional[str] = None, cultivo_eppo: Optional[str] = None) -> dict:
    """The authorised products the engine would judge on a crop (``autorizados``) and those it could not
    (``dudosos``). ``cultivo_reconocido`` false: the MAPA crops do not hold it, so nothing is known of any
    product. ``version`` names the catalogue it comes from. Raises CatalogueEmpty."""
    conn = _snapshot()
    try:
        cur = conn.cursor()
        version, _ = _version(cur)
        codes = engine._crop_codes(cur, cultivo_eppo, cultivo)
        found: dict[str, list[str]] = {'cultivo': [], 'ambigua': []}
        if codes:
            coverage = _crop_coverage(cur, codes)
            cur.execute(f"SELECT numero_registro FROM cue_producto_ropo WHERE {_OPEN} AND estado = 'autorizado' "
                        'AND numero_registro = ANY(%s) ORDER BY 1', (sorted(coverage),))
            for (numero,) in cur.fetchall():
                found[coverage[numero]].append(numero)
    finally:
        conn.close()
    return {'version': version, 'cultivo_reconocido': bool(codes), 'autorizados': found['cultivo'],
            'dudosos': found['ambigua']}


def state() -> dict:
    """What the catalogue holds: the MAPA date of the last good load, the last attempt and the counts."""
    conn = engine._get_pg_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT min(fecha_mapa), max(fecha_mapa) FROM cue_catalogo_carga WHERE resultado = 'ok'")
        first, last = cur.fetchone()
        cur.execute('SELECT id, fecha_mapa, iniciada_en, terminada_en, resultado FROM cue_catalogo_carga '
                    'ORDER BY id DESC LIMIT 1')
        attempt = cur.fetchone()
        cur.execute(f"SELECT count(*), count(*) FILTER (WHERE estado = 'autorizado') FROM cue_producto_ropo "
                    f'WHERE {_OPEN}')
        productos, vigentes = cur.fetchone()
        cur.execute(f'SELECT count(*) FROM cue_producto_ropo_uso WHERE {_OPEN}')
        usos = cur.fetchone()[0]
        cur.execute('SELECT count(*) FROM cue_cultivo_mapa')
        cultivos = cur.fetchone()[0]
    finally:
        conn.close()
    ultima = None
    if attempt:
        ultima = dict(zip(('id', 'fecha_mapa', 'iniciada_en', 'terminada_en', 'resultado'),
                          (_json(v) for v in attempt)))
    return {'version_catalogo': _json(last), 'primera_version': _json(first), 'ultima_carga': ultima,
            'conteos': {'productos': productos, 'vigentes': vigentes, 'usos': usos, 'cultivos': cultivos},
            'fuente': FUENTE}
