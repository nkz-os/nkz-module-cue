"""Phytosanitary catalogue from the MAPA product registry (Registro de Productos Fitosanitarios).

Three public exports of the registry web application, refreshed weekly by MAPA:

* ``ExportJsonProductosAutorizados`` (CEX): the products usable in the farm notebook, each with
  its authorised uses (crop or crop group x agent, dose, safety interval...). Its ``Fecha`` is
  the date of the data and is the catalogue version.
* ``ExportJsonProductos``: the full registry (also older cancelled products), state and dates.
* ``ExportJsonCultivos``: the crops, with their hierarchical 16-digit code and EPPO codes.

Source: MAPA, Registro de Productos Fitosanitarios (reuse allowed citing the source, Ley 37/2007).

The load is all or nothing: an export that fails validation, or that shrinks against the
previous load, aborts without touching the catalogue. Products and use sets are SCD Type 2 on
the catalogue version, so a treatment is always judged against the catalogue of its date.

Usage: ``python -m app.etl.mapa_catalog [--from-dir DIR] [--dry-run]``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Base URL of the registry web application (its ``/regfiweb`` root), set in the deployment
# configuration. Empty means not configured: downloading fails loudly, ``--from-dir`` still works.
MAPA_REGFIWEB_URL = os.getenv('MAPA_REGFIWEB_URL', '')

EXPORTS = {
    'autorizados': ('Exportaciones/ExportJsonProductosAutorizados',
                    {'tipoExportacion': 'ProductosAutorizados', 'dataDto': '{}'}),
    'productos': ('Exportaciones/ExportJsonProductos', {}),
    'cultivos': ('Exportaciones/ExportJsonCultivos', {}),
}

ESTADOS = {'vigente': 'autorizado', 'cancelado': 'cancelado', 'suspendido': 'suspendido'}

# Minimums of a plausible export, and the largest drop accepted against the previous load.
MIN_VIGENTES = 1500
MIN_USOS = 40000
MIN_CULTIVOS = 400
MAX_DROP = 0.10

_EPPO = re.compile(r'^[0-9A-Z]{5,6}$')
_CROP_CODE = re.compile(r'^\d{16}$')
_ADVISORY_LOCK = 5790011  # PND-579, migration 011


class CatalogueInvalid(Exception):
    """The exports do not look like a complete registry: nothing is loaded."""


@dataclass(frozen=True)
class Catalogue:
    version: date
    productos: dict = field(default_factory=dict)   # numero_registro -> product row
    usos: dict = field(default_factory=dict)        # numero_registro -> [use row]
    cultivos: dict = field(default_factory=dict)    # codigo_cultivo -> crop row
    hashes: dict = field(default_factory=dict)

    def conteos(self) -> dict:
        return {
            'productos': len(self.productos),
            'vigentes': sum(1 for p in self.productos.values() if p['estado'] == 'autorizado'),
            'con_usos': sum(1 for p in self.productos.values() if p['usos_cargados']),
            'usos': sum(len(u) for u in self.usos.values()),
            'cultivos': len(self.cultivos),
        }


# --- download ---------------------------------------------------------------------------------

def fetch_exports(post: Optional[Callable] = None, base_url: Optional[str] = None,
                  attempts: int = 3, pause_s: float = 2.0) -> dict:
    """Raw bytes of the three exports. ``post`` is ``requests.post``-like (replaceable in tests)."""
    base_url = base_url if base_url is not None else MAPA_REGFIWEB_URL
    if not base_url:
        raise RuntimeError('MAPA_REGFIWEB_URL is not set: cannot download the MAPA exports')
    if post is None:
        import requests
        post = requests.post
    raw = {}
    for name, (path, form) in EXPORTS.items():
        url = f"{base_url.rstrip('/')}/{path}"
        for attempt in range(1, attempts + 1):
            try:
                resp = post(url, data=form, timeout=300,
                            headers={'User-Agent': 'nkz-cue-catalogue-loader'})
                resp.raise_for_status()
                raw[name] = resp.content
                logger.info('MAPA export downloaded',
                            extra={'export': name, 'bytes': len(resp.content), 'attempt': attempt})
                break
            except Exception as e:
                logger.warning('MAPA export download failed',
                               extra={'export': name, 'attempt': attempt, 'error': str(e)})
                if attempt == attempts:
                    raise
                time.sleep(pause_s * attempt)
        time.sleep(pause_s)
    return raw


def read_dir(path: str) -> dict:
    """Raw bytes of the three exports saved as ``<name>.json`` in a directory."""
    raw = {}
    for name in EXPORTS:
        with open(os.path.join(path, f'{name}.json'), 'rb') as f:
            raw[name] = f.read()
    return raw


# --- parse and validate (pure) ----------------------------------------------------------------

def _envelope(raw: bytes, name: str) -> tuple[dict, object]:
    """MAPA answers a JSON string holding ``{"Contenido": "<json>", "Fecha": ...}``."""
    try:
        outer = json.loads(raw)
        if isinstance(outer, str):
            outer = json.loads(outer)
        content = outer['Contenido']
        return outer, json.loads(content) if isinstance(content, str) else content
    except (ValueError, KeyError, TypeError) as e:
        raise CatalogueInvalid(f'{name}: not a MAPA export envelope ({e})') from e


def norm_registro(value: object) -> str:
    """Registry number as MAPA writes it: ``ES-00849`` or plain digits (``25454``)."""
    text = re.sub(r'\s+', '', str(value or '')).upper()
    m = re.fullmatch(r'ES-?(\d+)', text)
    return f'ES-{m.group(1)}' if m else text


def _date(value: object) -> Optional[date]:
    text = str(value or '').strip()
    if not text:
        return None
    for fmt in ('%Y/%m/%d', '%d-%m-%Y', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:19] if 'T' in text else text, fmt).date()
        except ValueError:
            continue
    raise CatalogueInvalid(f'unreadable date {text!r}')


def _int(value: object) -> Optional[int]:
    text = str(value or '').strip()
    return int(text) if text.isdigit() else None


def _text(value: object) -> Optional[str]:
    text = str(value).strip() if value is not None else ''
    return text or None


def _sha(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def eppo_codes(value: object) -> list[str]:
    """EPPO codes of a MAPA crop: comma separated; free text that is not a code is dropped."""
    codes = []
    for part in str(value or '').split(','):
        code = part.strip().upper()
        if _EPPO.match(code) and code not in codes:
            codes.append(code)
    return codes


def _uso_row(u: dict) -> dict:
    plazo = _text(u.get('Plazo Seguridad'))
    unidad_vol = (_text(u.get('Unidades Volumen')) or '').lower().replace(' ', '')
    return {
        'codigo_cultivo': str(u.get('CodigoCultivo') or '').strip(),
        'cultivo': (_text(u.get('Cultivo')) or ''),
        'codigo_agente': _text(u.get('CodigoAgente')),
        'plaga': (_text(u.get('Agente')) or ''),
        'dosis_minima': u.get('Dosis_Min'),
        'dosis_maxima': u.get('Dosis_Max'),
        'unidad_dosis': _text(u.get('Unidad Medida dosis')),
        'plazo_seguridad_dias': _int(plazo),
        'plazo_seguridad_texto': plazo,
        'max_aplicaciones': _int(u.get('Aplicaciones')),
        'aplicaciones_texto': _text(u.get('Aplicaciones')),
        'intervalo_texto': _text(u.get('IntervaloAplicaciones')),
        'volumen_caldo_texto': _text(u.get('Volumen Caldo')),
        'volumen_caldo_min_l_ha': u.get('Volumen_Min') if unidad_vol == 'l/ha' else None,
        'volumen_caldo_max_l_ha': u.get('VolumenMax') if unidad_vol == 'l/ha' else None,
        'bbch': _text(u.get('Bbch')),
        'condicionamiento': _text(u.get('CondicionamientoEspecifico')),
        'tipo_usuario': _text(u.get('TipoUsuario')),
        'ambito': _text(u.get('Ambito')),
        'sistema_cultivo': _text(u.get('SistemaCultivo')),
        'metodo_aplicacion': _text(u.get('MetodoAplicacion')),
    }


def parse(raw: dict, min_vigentes: int = MIN_VIGENTES, min_usos: int = MIN_USOS,
          min_cultivos: int = MIN_CULTIVOS) -> Catalogue:
    """Validated catalogue from the raw exports, or CatalogueInvalid."""
    missing = [n for n in EXPORTS if n not in raw]
    if missing:
        raise CatalogueInvalid(f'missing exports: {missing}')
    hashes = {n: hashlib.sha256(raw[n]).hexdigest() for n in EXPORTS}

    env, cex = _envelope(raw['autorizados'], 'autorizados')
    if env.get('Tipo') not in (None, 'CEX'):
        raise CatalogueInvalid(f"autorizados: unexpected Tipo {env.get('Tipo')!r}")
    version = _date(env.get('Fecha'))
    if version is None:
        raise CatalogueInvalid('autorizados: no Fecha')
    cex_products = cex.get('Productos') if isinstance(cex, dict) else None
    _, registry = _envelope(raw['productos'], 'productos')
    _, crops = _envelope(raw['cultivos'], 'cultivos')
    if not isinstance(cex_products, list) or not isinstance(registry, list) or not isinstance(crops, list):
        raise CatalogueInvalid('unexpected export shape')

    cultivos = {}
    for c in crops:
        code = str(c.get('CodigoCultivo') or '').strip()
        if not _CROP_CODE.match(code) or code in cultivos:
            raise CatalogueInvalid(f'cultivos: bad or repeated code {code!r}')
        cultivos[code] = {'codigo_cultivo': code, 'nombre': (_text(c.get('NombreComun')) or code),
                          'nombre_latin': _text(c.get('NombreLatin')), 'tipo': _text(c.get('TipoCultivo')),
                          'eppo': eppo_codes(c.get('CodigoEppo'))}

    productos, usos = {}, {}
    for p in registry:
        num = norm_registro(p.get('NumRegistro'))
        estado = ESTADOS.get(str(p.get('Estado') or '').strip().lower())
        if not num or estado is None or num in productos:
            raise CatalogueInvalid(f'productos: bad, unknown-state or repeated product {num!r}')
        productos[num] = {
            'numero_registro': num, 'nombre_comercial': _text(p.get('Nombre')) or num,
            'titular': _text(p.get('Titular')), 'formulado': _text(p.get('Formulado')),
            'ingrediente_activo': None, 'estado': estado,
            'fecha_registro': _date(p.get('StrFechaInscripcion')),
            'fecha_caducidad': _date(p.get('StrFechaCaducidad')),
            'fecha_cancelacion': None,
            'fecha_limite_venta': _date(p.get('StrFechaLimiteVenta')),
            'fecha_modificacion_mapa': _date(p.get('StrFechaModificacion')),
            'id_producto_mapa': p.get('IdProducto'), 'usos_cargados': False,
        }

    for p in cex_products:
        d = p.get('DATOSPRODUCTO') or {}
        num = norm_registro(d.get('Num_Registro'))
        estado = ESTADOS.get(str(d.get('Estado') or '').strip().lower())
        if not num or estado is None:
            raise CatalogueInvalid(f'autorizados: bad product {num!r}')
        if num in usos:
            raise CatalogueInvalid(f'autorizados: repeated product {num!r}')
        base = productos.get(num, {})
        rows = [_uso_row(u) for u in (p.get('USOS') or [])]
        unknown = {r['codigo_cultivo'] for r in rows} - set(cultivos)
        if unknown:
            raise CatalogueInvalid(f'autorizados: {num} uses unknown crops {sorted(unknown)[:3]}')
        sustancias = [_text(s.get('Nombre Sustancia')) for s in (p.get('COMPOSICION') or [])]
        productos[num] = {
            **base,
            'numero_registro': num, 'nombre_comercial': _text(d.get('Nombre')) or num,
            'titular': _text(d.get('Titular')), 'formulado': _text(d.get('Formulado')),
            'ingrediente_activo': ', '.join(s for s in sustancias if s) or None, 'estado': estado,
            'fecha_registro': _date(d.get('Fecha_Registro')),
            'fecha_caducidad': _date(d.get('Fecha_Caducidad')),
            'fecha_cancelacion': _date(d.get('Fecha_Cancelacion')),
            'fecha_limite_venta': _date(d.get('Fecha_LimiteVenta')),
            'fecha_modificacion_mapa': base.get('fecha_modificacion_mapa'),
            'id_producto_mapa': d.get('IdProducto'), 'usos_cargados': bool(rows),
        }
        usos[num] = rows

    cat = Catalogue(version=version, productos=productos, usos=usos, cultivos=cultivos, hashes=hashes)
    n = cat.conteos()
    if n['vigentes'] < min_vigentes or n['usos'] < min_usos or n['cultivos'] < min_cultivos:
        raise CatalogueInvalid(f'export below minimums: {n}')
    # The registry export is live while the CEX is dated: a product authorised after the CEX date
    # is kept without uses (judged `usos_no_cargados`). Many of them means a broken CEX.
    sin_cex = [k for k, p in productos.items() if p['estado'] == 'autorizado' and k not in usos]
    if len(sin_cex) > MAX_DROP * n['vigentes']:
        raise CatalogueInvalid(f'{len(sin_cex)} authorised products missing from the CEX export')
    if sin_cex:
        logger.warning('authorised products without CEX uses', extra={'count': len(sin_cex), 'sample': sin_cex[:5]})
    # The picker finds a product by its digits alone: two numbers sharing them would both be offered.
    digits: dict = {}
    for num in productos:
        digits.setdefault(re.sub(r'\D', '', num).lstrip('0'), []).append(num)
    shared = [nums for nums in digits.values() if len(nums) > 1]
    if shared:
        logger.warning('registry numbers that share their digits', extra={'count': len(shared), 'sample': shared[:5]})
    return cat


# --- load (SCD Type 2 on the catalogue version) -----------------------------------------------

_PRODUCT_COLS = ('numero_registro', 'nombre_comercial', 'ingrediente_activo', 'titular', 'formulado',
                 'estado', 'fecha_registro', 'fecha_caducidad', 'fecha_cancelacion', 'fecha_limite_venta',
                 'fecha_modificacion_mapa', 'id_producto_mapa', 'usos_cargados')
_USO_COLS = ('codigo_cultivo', 'cultivo', 'codigo_agente', 'plaga', 'dosis_minima', 'dosis_maxima',
             'unidad_dosis', 'plazo_seguridad_dias', 'plazo_seguridad_texto', 'max_aplicaciones',
             'aplicaciones_texto', 'intervalo_texto', 'volumen_caldo_texto', 'volumen_caldo_min_l_ha',
             'volumen_caldo_max_l_ha', 'bbch', 'condicionamiento', 'tipo_usuario', 'ambito',
             'sistema_cultivo', 'metodo_aplicacion')


def _product_hash(p: dict, usos_hash: str) -> str:
    return _sha({**{k: (v.isoformat() if isinstance(v, date) else v) for k, v in p.items()},
                 'usos_hash': usos_hash})


def _previous_ok(cur) -> Optional[tuple]:
    cur.execute("SELECT fecha_mapa, conteos FROM cue_catalogo_carga WHERE resultado = 'ok' "
                "ORDER BY fecha_mapa DESC, id DESC LIMIT 1")
    return cur.fetchone()


def _check_against_previous(cat: Catalogue, previous: Optional[tuple], max_drop: float) -> None:
    if not previous:
        return
    prev_version, prev_counts = previous
    if cat.version < prev_version:
        raise CatalogueInvalid(f'export {cat.version} older than the loaded catalogue {prev_version}')
    now = cat.conteos()
    for key in ('vigentes', 'usos', 'cultivos'):
        before = int((prev_counts or {}).get(key) or 0)
        if before and now[key] < before * (1 - max_drop):
            raise CatalogueInvalid(f'{key} dropped from {before} to {now[key]} (> {max_drop:.0%})')


def load(conn, cat: Catalogue, max_drop: float = MAX_DROP) -> dict:
    """Load a validated catalogue in one transaction. Returns the change counts.

    The attempt is recorded in cue_catalogo_carga in its own transaction, so a failed load leaves
    its trace and an unchanged catalogue.
    """
    from psycopg2.extras import Json, execute_values

    with conn.cursor() as cur:
        cur.execute("INSERT INTO cue_catalogo_carga (fecha_mapa, hashes, conteos) VALUES (%s, %s, %s) "
                    "RETURNING id", (cat.version, Json(cat.hashes), Json(cat.conteos())))
        load_id = cur.fetchone()[0]
    conn.commit()
    logger.info('catalogue load started', extra={'load_id': load_id, 'version': str(cat.version),
                                                  **cat.conteos()})
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(%s)', (_ADVISORY_LOCK,))
            _check_against_previous(cat, _previous_ok(cur), max_drop)
            changes = _apply(cur, cat, Json, execute_values)
            cur.execute("UPDATE cue_catalogo_carga SET resultado = 'ok', terminada_en = NOW(), "
                        "conteos = conteos || %s WHERE id = %s", (Json({'cambios': changes}), load_id))
        conn.commit()
    except Exception as e:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("UPDATE cue_catalogo_carga SET resultado = 'fallida', terminada_en = NOW(), "
                        "error = %s WHERE id = %s", (f'{type(e).__name__}: {e}'[:2000], load_id))
        conn.commit()
        logger.error('catalogue load failed: catalogue unchanged',
                     extra={'load_id': load_id, 'version': str(cat.version), 'error': str(e)})
        raise
    logger.info('catalogue load done', extra={'load_id': load_id, 'version': str(cat.version), **changes})
    return changes


def _apply(cur, cat: Catalogue, Json, execute_values) -> dict:
    v = cat.version
    execute_values(cur, (
        "INSERT INTO cue_cultivo_mapa (codigo_cultivo, nombre, nombre_latin, tipo, eppo, version_catalogo) "
        "VALUES %s ON CONFLICT (codigo_cultivo) DO UPDATE SET nombre = EXCLUDED.nombre, "
        "nombre_latin = EXCLUDED.nombre_latin, tipo = EXCLUDED.tipo, eppo = EXCLUDED.eppo, "
        "version_catalogo = EXCLUDED.version_catalogo, updated_at = NOW()"),
        [(c['codigo_cultivo'], c['nombre'], c['nombre_latin'], c['tipo'], c['eppo'], v)
         for c in cat.cultivos.values()])

    cur.execute('SELECT numero_registro, fuente_hash, usos_hash FROM cue_producto_ropo '
                'WHERE fecha_fin_validez IS NULL')
    open_rows = {r[0]: (r[1], r[2]) for r in cur.fetchall()}

    new_products, changed_products, closing_uses, new_use_sets = [], [], [], {}
    for num, p in cat.productos.items():
        usos_hash = _sha(cat.usos[num]) if p['usos_cargados'] else None
        h = _product_hash(p, usos_hash or '')
        old_hash, old_usos_hash = open_rows.get(num, (None, None))
        if num not in open_rows:
            new_products.append((p, usos_hash, h))
        elif old_hash != h:
            changed_products.append((p, usos_hash, h))
        if usos_hash != old_usos_hash:
            if old_usos_hash:
                closing_uses.append(num)
            if usos_hash:
                new_use_sets[num] = usos_hash
    gone = sorted(set(open_rows) - set(cat.productos))
    closing_uses += [n for n in gone if open_rows[n][1]]

    closing = [p['numero_registro'] for p, _, _ in changed_products] + gone
    if closing:
        cur.execute('UPDATE cue_producto_ropo SET fecha_fin_validez = %s '
                    'WHERE fecha_fin_validez IS NULL AND numero_registro = ANY(%s)', (v, closing))
    if closing_uses:
        cur.execute('UPDATE cue_producto_ropo_uso SET fecha_fin_validez = %s '
                    'WHERE fecha_fin_validez IS NULL AND numero_registro = ANY(%s)', (v, closing_uses))

    inserts = new_products + changed_products
    if inserts:
        execute_values(cur, (
            f"INSERT INTO cue_producto_ropo ({', '.join(_PRODUCT_COLS)}, unidad_dosis, usos_hash, "
            "fuente_hash, version_catalogo, fecha_inicio_validez) VALUES %s"),
            [tuple(p[c] for c in _PRODUCT_COLS) + (None, uh, h, v, v) for p, uh, h in inserts])
    use_rows = [(num,) + tuple(u[c] for c in _USO_COLS) + (usos_hash, v, v)
                for num, usos_hash in new_use_sets.items()
                for u in cat.usos[num]]
    if use_rows:
        execute_values(cur, (
            f"INSERT INTO cue_producto_ropo_uso (numero_registro, {', '.join(_USO_COLS)}, fuente_hash, "
            "version_catalogo, fecha_inicio_validez) VALUES %s"), use_rows, page_size=1000)
    return {'productos_nuevos': len(new_products), 'productos_cambiados': len(changed_products),
            'productos_retirados': len(gone), 'conjuntos_usos_cerrados': len(closing_uses),
            'conjuntos_usos_nuevos': len(new_use_sets),
            'usos_insertados': len(use_rows)}


# --- CLI --------------------------------------------------------------------------------------

def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description='Load the MAPA phytosanitary catalogue.')
    parser.add_argument('--from-dir', help='read autorizados.json, productos.json, cultivos.json from here')
    parser.add_argument('--dry-run', action='store_true', help='download/read and validate only')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')

    raw = read_dir(args.from_dir) if args.from_dir else fetch_exports()
    try:
        cat = parse(raw)
    except CatalogueInvalid as e:
        logger.error('MAPA exports rejected: catalogue unchanged', extra={'error': str(e)})
        return 2
    logger.info('MAPA exports valid', extra={'version': str(cat.version), **cat.conteos()})
    if args.dry_run:
        print(json.dumps({'version': cat.version.isoformat(), **cat.conteos()}))
        return 0

    import psycopg2
    from ..common.db import get_postgres_url
    conn = psycopg2.connect(get_postgres_url())
    try:
        changes = load(conn, cat)
    except CatalogueInvalid as e:
        logger.error('catalogue load rejected', extra={'error': str(e)})
        return 2
    finally:
        conn.close()
    print(json.dumps({'version': cat.version.isoformat(), **cat.conteos(), **changes}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
