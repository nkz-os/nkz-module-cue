"""Loading the MAPA catalogue into a real PostgreSQL (migrations 001-011), as the module role.

Skipped unless CUE_TEST_POSTGRES_URL (module role) and CUE_TEST_POSTGRES_ADMIN_URL (to clean the
catalogue between tests) are set: local containers only, never a shared or production service.
"""

import os
from datetime import date

import psycopg2
import pytest

from app.etl import mapa_catalog as mc
from tests.mapa_fixtures import GARLIC, SMALL, WHEAT, cex_product, exports, registry_product, uso

PG = os.getenv('CUE_TEST_POSTGRES_URL')
ADMIN = os.getenv('CUE_TEST_POSTGRES_ADMIN_URL')
pytestmark = pytest.mark.skipif(not (PG and ADMIN), reason='live PostgreSQL not configured')

V1, V2 = '2026-12-04T00:00:00', '2026-12-11T00:00:00'


@pytest.fixture
def conn():
    admin = psycopg2.connect(ADMIN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('TRUNCATE cue_producto_ropo, cue_producto_ropo_uso, cue_cultivo_mapa, cue_catalogo_carga')
    admin.close()
    c = psycopg2.connect(PG)
    yield c
    c.close()


def _q(conn, sql, *args):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        rows = cur.fetchall()
    conn.commit()
    return rows


def _uses_on(conn, num, day):
    """The uses of a product that were valid on a given day (how the rules read them)."""
    return sorted(r[0] for r in _q(
        conn, 'SELECT cultivo FROM cue_producto_ropo_uso WHERE numero_registro = %s '
              'AND fecha_inicio_validez <= %s AND (fecha_fin_validez IS NULL OR fecha_fin_validez > %s)',
        num, day, day))


def _load(conn, raw, **kw):
    return mc.load(conn, mc.parse(raw, **SMALL), **kw)


def test_the_first_load_writes_the_catalogue_and_its_load_row(conn):
    changes = _load(conn, exports(V1))
    assert changes['productos_nuevos'] == 3 and changes['usos_insertados'] == 3
    assert _q(conn, 'SELECT count(*) FROM cue_producto_ropo WHERE fecha_fin_validez IS NULL')[0][0] == 3
    assert _q(conn, "SELECT numero_registro, usos_cargados, fecha_inicio_validez FROM cue_producto_ropo "
                    "WHERE numero_registro = 'ES-00001'") == [('ES-00001', True, date(2026, 12, 4))]
    assert _q(conn, 'SELECT eppo FROM cue_cultivo_mapa WHERE codigo_cultivo = %s', WHEAT) == [(['TRZAX', 'TRZDU'],)]
    assert _q(conn, 'SELECT fecha_mapa, resultado FROM cue_catalogo_carga') == [(date(2026, 12, 4), 'ok')]


def test_loading_the_same_export_twice_changes_nothing(conn):
    _load(conn, exports(V1))
    changes = _load(conn, exports(V1))
    assert set(changes.values()) == {0}
    assert _q(conn, 'SELECT count(*) FROM cue_producto_ropo')[0][0] == 3
    assert _q(conn, 'SELECT count(*) FROM cue_producto_ropo_uso')[0][0] == 3


def test_a_treatment_between_two_versions_is_read_against_the_older_uses(conn):
    _load(conn, exports(V1))
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso()]),  # the garlic use is withdrawn in v2
           cex_product('12345', 'PRODUCTO B', [uso('0102020000000000', 'Cereales de invierno / primavera',
                                                    'Dicotiledóneas', 1.25, 0.0, 'l/ha', 'NO PROCEDE')])]
    changes = _load(conn, exports(V2, cex=cex), max_drop=0.5)
    assert (changes['productos_cambiados'], changes['conjuntos_usos_nuevos']) == (1, 1)
    assert _uses_on(conn, 'ES-00001', date(2026, 12, 8)) == ['Ajo', 'Trigo']
    assert _uses_on(conn, 'ES-00001', date(2026, 12, 12)) == ['Trigo']
    # the product whose uses did not change keeps its first version
    assert _q(conn, "SELECT fecha_inicio_validez, fecha_fin_validez FROM cue_producto_ropo_uso "
                    "WHERE numero_registro = '12345'") == [(date(2026, 12, 4), None)]


def test_an_export_that_shrinks_is_rejected_and_the_catalogue_is_unchanged(conn):
    _load(conn, exports(V1))
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso()]),
           cex_product('12345', 'PRODUCTO B', [uso()])]  # 3 uses -> 2: more than a 10 % drop
    raw = exports(V2, cex=cex)
    with pytest.raises(mc.CatalogueInvalid, match='usos dropped'):
        _load(conn, raw)
    assert _uses_on(conn, 'ES-00001', date(2026, 12, 12)) == ['Ajo', 'Trigo']
    assert _q(conn, 'SELECT resultado FROM cue_catalogo_carga ORDER BY id') == [('ok',), ('fallida',)]


def test_an_export_older_than_the_loaded_catalogue_is_rejected(conn):
    _load(conn, exports(V2))
    with pytest.raises(mc.CatalogueInvalid, match='older'):
        _load(conn, exports(V1))


def test_a_product_that_loses_its_uses_closes_them(conn):
    _load(conn, exports(V1))
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso(), uso(GARLIC, 'Ajo', plazo='NP')])]
    registry = [registry_product('ES-00001', 'PRODUCTO A'),
                registry_product('12345', 'PRODUCTO B', 'Cancelado', limite='01-01-2027'),
                registry_product('11111', 'PRODUCTO C', 'Cancelado', limite='30-04-2018')]
    _load(conn, exports(V2, cex=cex, registry=registry), max_drop=0.5)
    assert _uses_on(conn, '12345', date(2026, 12, 12)) == []
    assert _q(conn, "SELECT estado, usos_cargados FROM cue_producto_ropo "
                    "WHERE numero_registro = '12345' AND fecha_fin_validez IS NULL") == [('cancelado', False)]


def test_the_module_role_cannot_delete_catalogue_rows(conn):
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        _q(conn, 'DELETE FROM cue_producto_ropo')
    conn.rollback()
