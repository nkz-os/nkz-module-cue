"""The catalogue routes against a real MAPA catalogue (migrations 001-011, loaded by the loader).

Skipped unless CUE_TEST_POSTGRES_URL (module role) and CUE_TEST_POSTGRES_ADMIN_URL are set:
local containers only, never a shared or production service.
"""

import json
import os
import uuid
from datetime import date, timedelta

import psycopg2
import pytest

from app import catalogo
from app.cue_api import app
from app.etl import mapa_catalog as mc
from app.rules import engine
from tests.auth_helpers import user_headers
from tests.mapa_fixtures import CROPS, GARLIC, SMALL, WHEAT, cex_product, exports, registry_product, uso

PG = os.getenv('CUE_TEST_POSTGRES_URL')
ADMIN = os.getenv('CUE_TEST_POSTGRES_ADMIN_URL')
pytestmark = pytest.mark.skipif(not (PG and ADMIN), reason='live PostgreSQL not configured')

H = {'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'}
BASE = '/api/modules/cue'
SOFT_WHEAT = '0102020101000000'


@pytest.fixture(autouse=True)
def live(monkeypatch):
    admin = psycopg2.connect(ADMIN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('TRUNCATE cue_producto_ropo, cue_producto_ropo_uso, cue_cultivo_mapa, cue_catalogo_carga')
    admin.close()
    monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
    monkeypatch.setattr(engine, '_get_pg_conn', lambda: psycopg2.connect(PG))
    monkeypatch.setattr(catalogo, '_use_index', None)


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def load(**kw):
    conn = psycopg2.connect(PG)
    try:
        mc.load(conn, mc.parse(exports(**kw), **SMALL))
    finally:
        conn.close()


def get(client, path):
    r = client.get(BASE + path, headers=H)
    return r.status_code, r.get_json()


def numbers(rows):
    return [r['numero_registro'] for r in rows]


def test_an_empty_catalogue_lists_nothing_and_says_so(client):
    assert get(client, '/productos-ropo?cultivo=trigo') == (200, [])
    status, body = get(client, '/catalogo/estado')
    assert status == 200 and body['version_catalogo'] is None and body['conteos']['productos'] == 0


def test_listing_by_crop_name_includes_uses_on_its_groups(client):
    load()
    status, rows = get(client, '/productos-ropo?cultivo=TRIGO')
    assert status == 200 and numbers(rows) == ['ES-00001', '12345']  # A on wheat, B on the cereal group
    assert {r['cobertura'] for r in rows} == {'cultivo'}
    a = rows[0]
    assert a['cultivos_autorizados'] == ['Ajo', 'Trigo'] and a['plagas_autorizadas'] == ['Caracoles']
    assert a['version_catalogo'] == '2026-12-04' and a['usos_cargados'] is True
    # Control: a crop the product has no use for.
    assert numbers(get(client, '/productos-ropo?cultivo=Ajo')[1]) == ['ES-00001']


def test_listing_by_eppo_and_an_unknown_crop(client):
    load()
    assert numbers(get(client, '/productos-ropo?cultivo_eppo=TRZAX')[1]) == ['ES-00001', '12345']
    assert get(client, '/productos-ropo?cultivo=Maíz') == (200, [])


def test_a_crop_more_general_than_the_uses_is_listed_as_ambiguous(client):
    load()
    rows = get(client, '/productos-ropo?cultivo_eppo=NNNGS&ambiguos=true')[1]  # the cereal group
    assert {r['numero_registro']: r['cobertura'] for r in rows} == {'ES-00001': 'ambigua', '12345': 'cultivo'}
    # By default only what the engine would judge on the crop: readers take every row as authorised.
    assert numbers(get(client, '/productos-ropo?cultivo_eppo=NNNGS')[1]) == ['12345']


def test_the_agent_query_shape_never_gets_an_ambiguous_product(client):
    load()
    # The agent asks crop + estado + q and reads any matching row as authorised.
    assert get(client, '/productos-ropo?cultivo=cereales de invierno %2F primavera&estado=autorizado&q=producto a') == (200, [])
    # Control: on the crop the use names, the same query finds it.
    assert numbers(get(client, '/productos-ropo?cultivo=trigo&estado=autorizado&q=producto a')[1]) == ['ES-00001']


def test_search_by_name_number_or_substance_with_the_old_parameter_name(client):
    load()
    assert numbers(get(client, '/productos-ropo?nombre=producto b')[1]) == ['12345']
    assert numbers(get(client, '/productos-ropo?q=ES 00001')[1]) == ['ES-00001']
    assert numbers(get(client, '/productos-ropo?q=sustancia x')[1]) == ['ES-00001', '12345']


def test_state_filter_and_paging(client):
    load()
    assert numbers(get(client, '/productos-ropo?estado=cancelado')[1]) == ['11111']
    assert '11111' not in numbers(get(client, '/productos-ropo?estado=')[1])  # empty is the default
    assert numbers(get(client, '/productos-ropo?limit=1')[1]) == ['ES-00001']
    assert numbers(get(client, '/productos-ropo?limit=1&page=2')[1]) == ['12345']
    assert get(client, '/productos-ropo?limit=1&page=3') == (200, [])


def test_rows_not_loaded_from_the_mapa_are_not_listed(client):
    load()
    admin = psycopg2.connect(ADMIN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("INSERT INTO cue_producto_ropo (numero_registro, nombre_comercial, estado, fecha_inicio_validez) "
                    "VALUES ('ES-77777', 'AAA manual', 'autorizado', '2000-01-01')")
    admin.close()
    assert 'ES-77777' not in numbers(get(client, '/productos-ropo')[1])
    assert get(client, '/productos-ropo/ES-77777')[0] == 404


def test_product_detail_with_its_uses_and_a_normalised_number(client):
    load()
    status, p = get(client, '/productos-ropo/es00001')
    assert status == 200 and p['numero_registro'] == 'ES-00001'
    assert [(u['codigo_cultivo'], u['plaga'], u['dosis_maxima']) for u in p['usos']] == [
        (GARLIC, 'Caracoles', 11.5), (WHEAT, 'Caracoles', 11.5)]
    assert get(client, '/productos-ropo/ES-99999')[0] == 404


def test_the_informative_verdict_is_the_engine_verdict(client):
    load()
    status, v = get(client, '/catalogo/evaluar?numero_registro=ES-00001&cultivo_eppo=TRZAX&plaga=Caracoles'
                            '&dosis=12&unidad=Kg/ha&fecha=2026-12-05')
    assert status == 200 and v['estado'] == 'no_valido' and [m['rule'] for m in v['motivos']] == ['dosis_legal']
    assert v['version_catalogo'] == '2026-12-04' and v['fuente'].startswith('MAPA')
    v = get(client, '/catalogo/evaluar?numero_registro=ES-00001&cultivo=trigo&plaga=Caracoles'
                    '&dosis=11.5&unidad=Kg/ha&fecha=2026-12-05')[1]
    assert v['estado'] == 'valido'  # control
    assert get(client, '/catalogo/evaluar?cultivo=trigo')[0] == 400
    assert get(client, '/catalogo/evaluar?numero_registro=ES-00001&fecha=05-12-2026')[0] == 400
    assert get(client, '/catalogo/evaluar?numero_registro=ES-00001&fecha=2026-12-05&fecha_cosecha=2026-12-01')[0] == 400


def test_the_state_names_the_mapa_date_and_counts(client):
    load()
    status, body = get(client, '/catalogo/estado')
    assert status == 200 and body['version_catalogo'] == '2026-12-04' == body['primera_version']
    assert body['ultima_carga']['resultado'] == 'ok'
    assert body['conteos'] == {'productos': 3, 'vigentes': 2, 'usos': 3, 'cultivos': 3}


def test_an_eppo_on_sibling_crops_lists_a_product_with_one_of_them_as_ambiguous(client):
    crops = CROPS + [{'NombreComun': 'Trigo blando', 'NombreLatin': None, 'TipoCultivo': 'Vegetal',
                      'CodigoEppo': 'XXXSW', 'CodigoCultivo': SOFT_WHEAT},
                     {'NombreComun': 'Trigo duro', 'NombreLatin': None, 'TipoCultivo': 'Vegetal',
                      'CodigoEppo': 'XXXSW', 'CodigoCultivo': '0102020102000000'}]
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso(SOFT_WHEAT, 'Trigo blando')])]
    load(crops=crops, cex=cex, registry=[registry_product('ES-00001', 'PRODUCTO A')])
    assert [r['cobertura'] for r in get(client, '/productos-ropo?cultivo_eppo=XXXSW&ambiguos=1')[1]] == ['ambigua']
    assert get(client, '/productos-ropo?cultivo_eppo=XXXSW') == (200, [])
    assert [r['cobertura'] for r in get(client, '/productos-ropo?cultivo=trigo blando')[1]] == ['cultivo']


# --- the copy searched on the device --------------------------------------------------------------

def test_the_compact_catalogue_holds_every_state_and_its_version(client):
    load()
    status, body = get(client, '/catalogo/compacto')
    assert status == 200 and body['formato'] == 1 and body['fecha_mapa'] == '2026-12-04'
    assert body['version'].startswith('2026-12-04.') and body['fuente'].startswith('MAPA')
    assert body['productos'] == [
        ['ES-00001', 'PRODUCTO A', 'SUSTANCIA X', 'autorizado', '2020-03-30', None],
        ['12345', 'PRODUCTO B', 'SUSTANCIA X', 'autorizado', '2020-03-30', None],
        ['11111', 'PRODUCTO C', None, 'cancelado', '2020-03-30', '2018-04-30']]


def test_the_compact_catalogue_is_sent_again_only_when_it_changed(client):
    load()
    version = get(client, '/catalogo/compacto')[1]['version']
    assert get(client, f'/catalogo/compacto?version={version}') == (
        200, {'formato': 1, 'version': version, 'sin_cambios': True})
    assert 'productos' in get(client, '/catalogo/compacto?version=2026-12-04')[1]
    load()  # the same MAPA date again: another load, another version
    body = get(client, f'/catalogo/compacto?version={version}')[1]
    assert body['version'] != version and len(body['productos']) == 3


def test_without_a_load_neither_route_answers_an_empty_catalogue(client):
    assert get(client, '/catalogo/compacto') == (503, {'error': 'catalogo_vacio'})
    assert get(client, '/catalogo/cobertura?cultivo=trigo') == (503, {'error': 'catalogo_vacio'})


def test_crop_coverage_names_the_catalogue_version_and_separates_the_doubtful(client):
    load()
    version = get(client, '/catalogo/compacto')[1]['version']
    assert get(client, '/catalogo/cobertura?cultivo_eppo=TRZAX') == (200, {
        'version': version, 'cultivo_reconocido': True, 'autorizados': ['12345', 'ES-00001'], 'dudosos': []})
    group = get(client, '/catalogo/cobertura?cultivo_eppo=NNNGS')[1]
    assert (group['autorizados'], group['dudosos']) == (['12345'], ['ES-00001'])
    unknown = get(client, '/catalogo/cobertura?cultivo=Maíz')[1]
    assert (unknown['cultivo_reconocido'], unknown['autorizados'], unknown['dudosos']) == (False, [], [])
    assert get(client, '/catalogo/cobertura?cultivo=%20')[0] == 400


def test_coverage_leaves_out_a_cancelled_product_with_uses(client):
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso()]),
           cex_product('ES-00002', 'PRODUCTO D', [uso()], estado='Cancelado', cancel='2026/01/01', limite='2026/06/30')]
    load(cex=cex, registry=[registry_product('ES-00001', 'PRODUCTO A'),
                            registry_product('ES-00002', 'PRODUCTO D', 'Cancelado', limite='30-06-2026')])
    assert get(client, '/catalogo/cobertura?cultivo=trigo')[1]['autorizados'] == ['ES-00001']


def authorised(client):
    """What both readers of the crop rule say of wheat: they must never differ."""
    listed = numbers(get(client, '/productos-ropo?cultivo=trigo')[1])
    covered = get(client, '/catalogo/cobertura?cultivo=trigo')[1]['autorizados']
    assert sorted(listed) == covered
    return covered


ONLY_B = {'cex': [cex_product('ES-00001', 'PRODUCTO A', [uso(GARLIC, 'Ajo')]),
                  cex_product('12345', 'PRODUCTO B', [uso(), uso(GARLIC, 'Ajo')])]}


def test_the_uses_are_read_once_per_version_and_again_after_a_load(client, monkeypatch):
    load()
    assert authorised(client) == ['12345', 'ES-00001']
    first = catalogo._use_index
    assert authorised(client) == ['12345', 'ES-00001'] and catalogo._use_index is first
    load(**ONLY_B)  # the same MAPA date: only the load tells them apart
    assert authorised(client) == ['12345']
    assert catalogo._use_index is not first and catalogo._use_index.version != first.version


def test_a_failed_load_leaves_the_index_of_the_catalogue_in_force(client):
    load()
    assert authorised(client) == ['12345', 'ES-00001']
    first = catalogo._use_index
    with pytest.raises(mc.CatalogueInvalid):  # it lost too many uses
        load(cex=[cex_product('ES-00001', 'PRODUCTO A', [uso(GARLIC, 'Ajo')]), cex_product('12345', 'PRODUCTO B', [uso()])])
    assert get(client, '/catalogo/estado')[1]['ultima_carga']['resultado'] == 'fallida'
    assert authorised(client) == ['12345', 'ES-00001'] and catalogo._use_index is first


def test_an_index_that_could_not_be_read_is_not_kept():
    class Broken:
        def execute(self, *_):
            raise psycopg2.OperationalError('gone')
    with pytest.raises(psycopg2.OperationalError):
        catalogo._uses(Broken(), 'v1')
    assert catalogo._use_index is None


# --- products the tenant has used -----------------------------------------------------------------

def record(tenant, day, name, number, estado='vigente'):
    urn = f'urn:ngsi-ld:AgriPhytosanitary:{tenant}:{uuid.uuid4().hex}'
    legal = {'dia': day, 'producto': name, 'numero_registro': number}
    conn = psycopg2.connect(PG)
    with conn, conn.cursor() as cur:
        cur.execute('INSERT INTO cue_registro_siex (urn, tenant_id, entity_type, operation_urn, estado, snapshot, '
                    "campos_legales) VALUES (%s, %s, 'AgriPhytosanitary', %s, %s, '{}', %s)",
                    (urn, tenant, f'op-{urn}', estado, json.dumps(legal)))
    conn.close()


def test_used_products_are_the_tenants_own_one_per_number_latest_first(client, monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', PG)
    tenant, other = f't-{uuid.uuid4().hex[:8]}', f't-{uuid.uuid4().hex[:8]}'
    days = [(date.today() - timedelta(days=n)).isoformat() for n in (1, 2, 3, 4, 800)]
    record(tenant, days[1], 'PRODUCTO A', 'ES-00001')
    record(tenant, days[0], 'Producto A corregido', 'ES-00001')
    record(tenant, days[2], 'Sin numero', None)
    record(tenant, days[3], 'SIN NUMERO', None)
    record(tenant, days[0], 'Retirado', 'ES-00003', estado='anulado')
    record(tenant, days[4], 'Antiguo', 'ES-00004')
    record(other, days[0], 'De otro', 'ES-00005')
    r = client.get(f'{BASE}/catalogo/usados', headers=user_headers(monkeypatch, tenant))
    assert r.status_code == 200 and r.get_json()['productos'] == [
        {'numero': 'ES-00001', 'nombre': 'Producto A corregido', 'ultimo_dia': days[0]},
        {'numero': None, 'nombre': 'Sin numero', 'ultimo_dia': days[2]}]
