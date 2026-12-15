"""Records made in cue without a field operation (Reg. (UE) 2023/564, annex rows 2 and 3), against a real
PostgreSQL (migrations 001-013) and a real Orion-LD.

Skipped unless CUE_TEST_POSTGRES_URL, CUE_TEST_ORION_URL and CUE_TEST_CONTEXT_URL are set (local containers
only; never a shared or production service). Synthetic ids only.
"""

import uuid

import pytest
import requests

from app import direct_records as dr
from app import siex_records as sr
from tests.test_siex_records_live import (  # noqa: F401  (live_env is an autouse fixture)
    CTX, ORION, PG, TENANT, VALIDATIONS, _applicator, _headers, broker_get, db, live_env, make_crop, make_op,
)

pytestmark = pytest.mark.skipif(not (PG and ORION and CTX), reason='live services not configured')


def _prop(v):
    return {'type': 'Property', 'value': v}


def _post(body):
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities', json=body, headers=_headers(), timeout=10)
    assert r.status_code == 201, r.text
    return body['id']


ADDRESS = {'addressLocality': 'Villa Ejemplo', 'addressRegion': 'Region', 'addressCountry': 'ES'}
POINT = {'type': 'GeoProperty', 'value': {'type': 'Point', 'coordinates': [-1.6, 42.8]}}


def make_building(category='warehouse', name='Almacen 1'):
    return _post({'id': f'urn:ngsi-ld:Building:{TENANT}:b-{uuid.uuid4().hex[:8]}', 'type': 'Building',
                  'name': _prop(name), 'category': _prop([category]), 'address': _prop(ADDRESS),
                  'location': POINT})


def make_greenhouse(name='Invernadero 3', area=1200):
    return _post({'id': f'urn:ngsi-ld:AgriGreenhouse:{TENANT}:g-{uuid.uuid4().hex[:8]}', 'type': 'AgriGreenhouse',
                  'name': _prop(name), 'area': _prop(area), 'location': POINT})


def make_farm(name='Explotacion Ejemplo'):
    return _post({'id': f'urn:ngsi-ld:AgriFarm:{TENANT}:f-{uuid.uuid4().hex[:8]}', 'type': 'AgriFarm',
                  'name': _prop(name), 'address': _prop(ADDRESS), 'location': POINT})


def _in_catalogue(number):
    db('INSERT INTO cue_producto_ropo (numero_registro, nombre_comercial) VALUES (%s, %s)', (number, 'PRODUCTO X'))


def _row(urn):
    rows = db('SELECT origen, operation_urn, estado, version, entity_type, aplicador_id, validacion_estado, '
              'campos_legales FROM cue_registro_siex WHERE urn = %s', (urn,))
    return rows[0] if rows else None


def _versions(urn):
    return db('SELECT version, motivo FROM cue_registro_siex_version WHERE urn = %s ORDER BY id', (urn,))


def seed_body(**over):
    body = {'clave': str(uuid.uuid4()), 'tipo': 'semilla', 'dia': '2026-12-10',
            'producto': 'PRODUCTO X', 'numero_registro': 'ES-00599',
            'dosis': 2.5, 'unidad_dosis': 'L/t', 'cantidad_tratada': 3, 'unidad_cantidad': 't',
            'lote': 'LOTE-SEM-1', 'cultivo_nombre': 'trigo blando', 'explotacion_id': make_farm()}
    body.update(over)
    return body


def space_body(facility=None, **over):
    body = {'clave': str(uuid.uuid4()), 'tipo': 'espacio', 'dia': '2026-12-11',
            'producto': 'PRODUCTO X', 'numero_registro': 'ES-00599',
            'dosis': 0.5, 'unidad_dosis': 'L/m3', 'volumen_m3': 800,
            'instalacion_id': facility or make_building(), 'situacion_tierra': 'almacen de grano vacio'}
    body.update(over)
    return body


# --- seed treatment (annex row 3) ------------------------------------------------------------

def test_a_seed_treatment_is_recorded_with_its_legal_copy_and_only_official_attributes_in_the_broker():
    number = f'ES-D{uuid.uuid4().hex[:6]}'
    _in_catalogue(number)
    crop = make_crop()
    body = seed_body(numero_registro=number, cultivo_ref=crop, cultivo_nombre=None)
    status, out = dr.register_direct(TENANT, body, 'user-1')
    assert status == 201 and out['created'] is True and out['version'] == 1
    urn = out['id']
    assert urn == f'urn:ngsi-ld:AgriPhytosanitary:{TENANT}:seedtreat-{body["clave"]}'

    b_status, rec = broker_get(urn)
    assert b_status == 200 and rec['type'] == 'AgriPhytosanitary'
    assert rec['name'] == 'PRODUCTO X' and rec['subtype'] == {'code': number, 'name': 'PRODUCTO X'}
    assert rec['dose'] == '2.5' and rec['measure'] == 'L/t' and rec['dt'] == '2026-12-10'
    assert rec['batch'] == 'LOTE-SEM-1'
    assert (rec.get('hasAgriCrop') or rec.get('refAgriCrop')) == crop
    # Nothing without an official term: the quantity treated stays in the legal copy.
    assert not {'surface', 'quantity', 'treatedQuantity', 'hasBuilding', 'hasAgriParcel'} & set(rec)

    row = _row(urn)
    assert (row['origen'], row['operation_urn'], row['estado'], row['entity_type']) == \
        ('directo', None, 'vigente', 'AgriPhytosanitary')
    assert row['validacion_estado'] is None  # the spraying rules never judge it
    assert VALIDATIONS == []
    legal = row['campos_legales']
    assert legal['tipo'] == 'tratamiento_semilla'
    assert (legal['dia'], legal['producto'], legal['numero_registro'], legal['numero_en_catalogo']) == \
        ('2026-12-10', 'PRODUCTO X', number, True)
    assert (legal['dosis'], legal['unidad_dosis'], legal['cantidad_tratada'], legal['unidad_cantidad']) == \
        (2.5, 'L/t', 3, 't')
    assert legal['lote'] == 'LOTE-SEM-1' and legal['cultivo_ref'] == crop and legal['cultivo_eppo'] == 'TRZAX'
    assert legal['explotacion']['nombre'] == 'Explotacion Ejemplo'
    assert legal['explotacion']['direccion']['addressLocality'] == 'Villa Ejemplo'
    assert legal['clave_alta'] == body['clave'] and len(legal['huella_alta']) == 64
    assert legal['faltan'] == ['aplicador']


def test_a_seed_treatment_without_number_or_crop_code_is_recorded_with_what_it_lacks():
    status, out = dr.register_direct(TENANT, seed_body(numero_registro=None, lote=None), 'user-1')
    assert status == 201
    legal = _row(out['id'])['campos_legales']
    assert legal['numero_registro'] is None and legal['numero_en_catalogo'] is None
    assert legal['cultivo_eppo'] is None and legal['cultivo_nombre'] == 'trigo blando'
    assert set(legal['faltan']) == {'numero_registro', 'aplicador'}  # the lot is "where relevant"


@pytest.mark.parametrize('over, code', [
    ({'unidad_dosis': 'L/m3'}, 'unidad_dosis_invalid'),          # a space unit on seed
    ({'unidad_cantidad': 'm3'}, 'unidad_cantidad_invalid'),
    ({'cantidad_tratada': 0}, 'cantidad_tratada_invalid'),
    ({'cantidad_tratada': None}, 'cantidad_tratada_invalid'),
    ({'dosis': -1}, 'dosis_invalid'),
    ({'dia': '20-12-2026'}, 'dia_invalid'),
    ({'producto': ' '}, 'producto_required'),
    ({'explotacion_id': None}, 'explotacion_required'),
    ({'cultivo_nombre': None}, 'cultivo_required'),
])
def test_an_invalid_seed_treatment_is_refused_before_any_write(over, code):
    body = seed_body(**over)
    status, out = _refused(body)
    assert out['error'] == code and status in (400, 422)


def _refused(body):
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, body, 'user-1')
    urn = f'urn:ngsi-ld:AgriPhytosanitary:{TENANT}:seedtreat-{body.get("clave")}'
    space = f'urn:ngsi-ld:AgriPhytosanitary:{TENANT}:space-{body.get("clave")}'
    assert _row(urn) is None and _row(space) is None
    assert broker_get(urn)[0] in (400, 404) and broker_get(space)[0] in (400, 404)  # 400: not even a valid id
    return e.value.status, e.value.body()


# --- closed spaces (annex row 2) -------------------------------------------------------------

def test_a_warehouse_treatment_links_the_building_and_freezes_where_it_is():
    building = make_building()
    status, out = dr.register_direct(TENANT, space_body(building), 'user-1')
    assert status == 201
    urn = out['id']
    assert ':space-' in urn
    _, rec = broker_get(urn)
    assert rec['hasBuilding'] == building and rec['measure'] == 'L/m3' and rec['dose'] == '0.5'
    assert not {'surface', 'treatedQuantity', 'hasAgriCrop'} & set(rec)
    legal = _row(urn)['campos_legales']
    assert legal['tipo'] == 'espacio_cerrado'
    assert (legal['volumen_m3'], legal['superficie_m2']) == (800, None)
    inst = legal['instalacion']
    assert (inst['id'], inst['tipo'], inst['nombre'], inst['categoria']) == \
        (building, 'Building', 'Almacen 1', ['warehouse'])
    assert inst['direccion']['addressLocality'] == 'Villa Ejemplo'
    assert inst['ubicacion'] == {'type': 'Point', 'coordinates': [-1.6, 42.8]}
    assert legal['situacion_tierra'] == 'almacen de grano vacio' and legal['cultivo_nombre'] is None


def test_a_closed_greenhouse_treatment_keeps_the_greenhouse_only_in_the_legal_copy():
    greenhouse = make_greenhouse()
    crop = make_crop()
    body = space_body(greenhouse, volumen_m3=None, superficie_m2=1100, unidad_dosis='L/m2',
                      situacion_tierra=None, cultivo_ref=crop, bbch='65')
    status, out = dr.register_direct(TENANT, body, 'user-1')
    assert status == 201
    _, rec = broker_get(out['id'])
    assert not {'hasBuilding', 'hasAgriGreenhouse', 'surface'} & set(rec)
    assert (rec.get('hasAgriCrop') or rec.get('refAgriCrop')) == crop
    legal = _row(out['id'])['campos_legales']
    assert (legal['superficie_m2'], legal['volumen_m3'], legal['bbch']) == (1100, None, '65')
    assert (legal['instalacion']['tipo'], legal['instalacion']['nombre'], legal['instalacion']['area_m2']) == \
        ('AgriGreenhouse', 'Invernadero 3', 1200)


@pytest.mark.parametrize('over, code', [
    ({'superficie_m2': 10}, 'volumen_o_superficie'),             # both
    ({'volumen_m3': None}, 'volumen_o_superficie'),              # neither
    ({'unidad_dosis': 'L/t'}, 'unidad_dosis_invalid'),           # a seed unit on a space
    ({'unidad_dosis': 'L/m2'}, 'unidad_dosis_invalid'),          # per m2 with a volume
    ({'situacion_tierra': None}, 'cultivo_o_situacion_required'),
])
def test_an_invalid_space_treatment_is_refused_before_any_write(over, code):
    status, out = _refused(space_body(**over))
    assert out['error'] == code and status == 422


def test_a_facility_that_is_not_a_building_or_greenhouse_or_does_not_exist_is_refused():
    farm = make_farm()
    assert _refused(space_body(farm))[1]['error'] == 'instalacion_invalid'
    missing = f'urn:ngsi-ld:Building:{TENANT}:b-missing-{uuid.uuid4().hex[:6]}'
    assert _refused(space_body(missing))[1]['error'] == 'instalacion_not_found'


def test_a_bad_key_or_kind_is_refused():
    assert _refused(seed_body(clave='not a uuid'))[1]['error'] == 'clave_invalid'
    assert _refused(seed_body(tipo='campo'))[1]['error'] == 'tipo_invalid'


# --- idempotency (coordination condition 2) --------------------------------------------------

def test_the_same_request_twice_returns_the_same_record_and_no_new_version():
    body = seed_body()
    s1, first = dr.register_direct(TENANT, body, 'user-1')
    s2, again = dr.register_direct(TENANT, dict(body), 'user-1')
    assert (s1, s2) == (201, 200)
    assert again['id'] == first['id'] and again['version'] == 1 and again['created'] is False
    assert _versions(first['id']) == []


def test_the_same_key_with_another_body_is_a_conflict_and_changes_nothing():
    body = seed_body()
    _, first = dr.register_direct(TENANT, body, 'user-1')
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, dict(body, dosis=9), 'user-1')
    assert e.value.status == 409 and e.value.code == 'record_key_conflict'
    assert _row(first['id'])['campos_legales']['dosis'] == 2.5
    assert broker_get(first['id'])[1]['dose'] == '2.5'


# --- correction, withdrawal, restoration ------------------------------------------------------

def test_a_replacement_makes_a_new_version_and_a_retry_of_the_first_request_returns_it():
    body = seed_body()
    _, first = dr.register_direct(TENANT, body, 'user-1')
    fixed = dict(body, dosis=3, reemplazar=True, motivo='dosis mal escrita')
    status, out = dr.register_direct(TENANT, fixed, 'user-2')
    assert status == 200 and out['version'] == 2
    assert _row(first['id'])['campos_legales']['dosis'] == 3
    assert broker_get(first['id'])[1]['dose'] == '3'
    assert [v['motivo'] for v in _versions(first['id'])] == ['reemplazo']
    _, history = sr.versions(TENANT, 'AgriPhytosanitary', first['id'].rsplit(':', 1)[1])
    assert history['versiones'][0]['motivo'] == 'dosis mal escrita'
    # The retry of the first request (a lost answer) is not a conflict: it returns the current record.
    status, again = dr.register_direct(TENANT, body, 'user-1')
    assert status == 200 and again['version'] == 2
    # The same replacement again changes nothing.
    status, same = dr.register_direct(TENANT, fixed, 'user-2')
    assert status == 200 and same.get('sin_cambios') is True and same['version'] == 2


def test_a_replacement_needs_a_reason_and_an_existing_record():
    body = seed_body()
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, dict(body, reemplazar=True, motivo='x'), 'user-1')
    assert e.value.status == 404
    dr.register_direct(TENANT, body, 'user-1')
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, dict(body, dosis=3, reemplazar=True), 'user-1')
    assert e.value.code == 'motivo_invalid'


def test_a_direct_record_is_withdrawn_and_restored_like_any_other_and_a_withdrawn_one_is_not_recreated():
    body = space_body()
    _, out = dr.register_direct(TENANT, body, 'user-1')
    local = out['id'].rsplit(':', 1)[1]
    sr.withdraw(TENANT, 'AgriPhytosanitary', local, 'error de alta', 'user-1')
    assert _row(out['id'])['estado'] == 'anulado' and broker_get(out['id'])[0] == 404
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, body, 'user-1')
    assert e.value.status == 410
    sr.restore(TENANT, 'AgriPhytosanitary', local, 'era correcto', 'user-1')
    assert _row(out['id'])['estado'] == 'vigente' and broker_get(out['id'])[0] == 200


# --- the other readers of the ledger (contract §5b) -------------------------------------------

def test_state_says_where_a_record_comes_from():
    _, out = dr.register_direct(TENANT, seed_body(), 'user-1')
    status, st = sr.state(TENANT, out['id'])
    assert status == 200 and st['operation_id'] is None and st['origen'] == 'directo'
    op = make_op()
    _, rec = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert sr.state(TENANT, rec['id'])[1]['origen'] == 'operacion'


def test_an_operation_whose_record_id_is_taken_by_a_direct_record_is_refused():
    _, out = dr.register_direct(TENANT, seed_body(), 'user-1')
    local = out['id'].rsplit(':', 1)[1]
    clash = f'urn:ngsi-ld:AgriParcelOperation:{TENANT}:{local}'
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': clash})
    assert e.value.status == 409 and e.value.code == 'record_mismatch'


def test_revalidation_leaves_direct_records_alone():
    _, out = dr.register_direct(TENANT, space_body(), 'user-1')
    before = _row(out['id'])
    sr.revalidate(TENANT)
    after = _row(out['id'])
    assert after['validacion_estado'] is None and after['version'] == before['version']


def test_split_current_keeps_a_current_direct_record():
    _, out = dr.register_direct(TENANT, seed_body(), 'user-1')
    kept, dangling = sr.split_current(TENANT, [{'id': out['id']}])
    assert [r['id'] for r in kept] == [out['id']] and dangling == []


def test_the_notebook_reads_current_direct_records_of_the_campaign_from_the_ledger():
    from app import notebook_aggregator as na
    _, seed = dr.register_direct(TENANT, seed_body(dia='2026-12-10'), 'user-1')
    _, other_year = dr.register_direct(TENANT, seed_body(dia='2025-12-30'), 'user-1')
    _, gone = dr.register_direct(TENANT, space_body(), 'user-1')
    sr.withdraw(TENANT, 'AgriPhytosanitary', gone['id'].rsplit(':', 1)[1], 'error', 'user-1')
    def printed(year):
        seed_rows, space_rows = na.direct_record_rows(na._read_register(TENANT, year)[0])
        return [r['id'] for r in seed_rows + space_rows]
    assert seed['id'] in printed(2026) and other_year['id'] not in printed(2026) and gone['id'] not in printed(2026)
    assert other_year['id'] in printed(2025)


def test_the_register_export_prints_a_direct_record_with_its_own_columns():
    _, seed = dr.register_direct(TENANT, seed_body(dia='2026-12-12'), 'user-1')
    building = make_building()
    _, space = dr.register_direct(TENANT, space_body(building, dia='2026-12-12'), 'user-1')
    from datetime import date
    rows = {r['registro_id']: r for r in sr.export_register(TENANT, date(2026, 12, 12), date(2026, 12, 12))}
    s, b = rows[seed['id']], rows[space['id']]
    assert (s['tipo_registro'], s['operacion_id'], s['parcela_id'], s['dosis'], s['unidad_dosis']) == \
        ('tratamiento_semilla', None, None, 2.5, 'L/t')
    assert (s['cantidad_tratada'], s['cantidad_tratada_unidad'], s['semilla_lote'], s['explotacion_nombre']) == \
        (3, 't', 'LOTE-SEM-1', 'Explotacion Ejemplo')
    assert (s['cantidad_total'], s['cantidad_total_unidad'], s['copia_legal']) == (7.5, 'L', 'presente')
    assert (b['cantidad_total'], b['cantidad_total_unidad']) == (400, 'L')
    assert (b['tipo_registro'], b['volumen_m3'], b['superficie_m2'], b['instalacion_id'], b['instalacion_tipo'],
            b['instalacion_nombre'], b['situacion_tierra']) == \
        ('espacio_cerrado', 800, None, building, 'Building', 'Almacen 1', 'almacen de grano vacio')
    assert len(sr.csv_row(b)) == len(sr.EXPORT_COLUMNS)
    assert sr.EXPORT_COLUMNS[-12:-4] == ('cantidad_tratada', 'cantidad_tratada_unidad', 'volumen_m3', 'superficie_m2',
                                      'instalacion_id', 'instalacion_tipo', 'instalacion_nombre', 'explotacion_nombre')


def test_naming_the_adviser_keeps_what_a_direct_record_lacks_and_other_completions_are_refused():
    db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo, nivel_capacitacion) "
       "VALUES (%s, 'Asesora', %s, 'asesor_gip')", (TENANT, f'A-{uuid.uuid4().hex[:6]}'))
    adviser = db("SELECT id FROM cue_aplicador_ropo WHERE tenant_id = %s AND nombre = 'Asesora' ORDER BY id DESC LIMIT 1",
                 (TENANT,))[0]['id']
    _, out = dr.register_direct(TENANT, space_body(), 'user-1')
    local = out['id'].rsplit(':', 1)[1]
    status, body = sr.complete_adviser(TENANT, local, {'asesor_id': adviser, 'asesor_validado_el': '2026-12-10'}, 'user-1')
    assert status == 200 and body['faltan'] == ['aplicador']  # never the spraying's own list
    legal = _row(out['id'])['campos_legales']
    assert legal['asesor']['nombre'] == 'Asesora' and legal['faltan'] == ['aplicador']
    with pytest.raises(sr.RecordError) as e:
        sr.complete_land_situation(TENANT, local, {'situacion_tierra': 'x'})
    assert e.value.status == 409
    with pytest.raises(sr.RecordError) as e:
        sr.complete_enclosures(TENANT, local, {'recintos': ['a', 'b']})
    assert e.value.status == 409


def test_two_identical_requests_at_once_give_one_record_and_no_conflict(monkeypatch):
    import threading
    import time
    real = sr._broker_create
    slow = threading.Event()

    def broker_create(*args):
        if not slow.is_set():
            slow.set()
            time.sleep(1.0)  # the first request holds its uncommitted row while the second arrives
        return real(*args)

    monkeypatch.setattr(sr, '_broker_create', broker_create)
    body = seed_body()
    results = []

    def call():
        try:
            results.append(dr.register_direct(TENANT, dict(body), 'user-1')[0])
        except sr.RecordError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=call) for _ in range(2)]
    threads[0].start()
    slow.wait(5)
    threads[1].start()
    for t in threads:
        t.join(10)
    assert sorted(results) == [200, 201]


@pytest.mark.parametrize('day', ['2099-01-01', '1999-12-31'])
def test_a_day_out_of_range_is_refused(day):
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, seed_body(dia=day), 'user-1')
    assert e.value.status == 422 and e.value.code == 'dia_invalid'


def test_a_kind_that_is_not_text_is_a_bad_request():
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, seed_body(tipo=['semilla']), 'user-1')
    assert e.value.status == 400 and e.value.code == 'tipo_invalid'


def test_a_direct_record_is_neither_a_spraying_nor_a_use_of_treated_seed():
    _, seed = dr.register_direct(TENANT, seed_body(), 'user-1')
    _, space = dr.register_direct(TENANT, space_body(), 'user-1')
    before = {u: _row(u) for u in (seed['id'], space['id'])}
    status, out = sr.revalidate(TENANT)
    assert status == 200
    for urn, row in before.items():
        after = _row(urn)
        assert (after['version'], after['validacion_estado']) == (row['version'], None)
        assert urn not in str(out)
    sprayings, uses = sr.without_seed_uses(TENANT, [{'id': seed['id']}, {'id': space['id']}, {'id': 'urn:x:spray'}])
    assert [t['id'] for t in sprayings] == ['urn:x:spray'] and uses == []
    assert not sr.is_seed_use_copy(_row(seed['id'])['campos_legales'])


def _mapa_crop(code, name, eppo, tipo='Vegetal'):
    db('INSERT INTO cue_cultivo_mapa (codigo_cultivo, nombre, tipo, eppo, version_catalogo) VALUES (%s, %s, %s, %s, %s) '
       'ON CONFLICT (codigo_cultivo) DO UPDATE SET nombre = EXCLUDED.nombre, eppo = EXCLUDED.eppo',
       (code, name, tipo, eppo, '2026-12-04'))


def test_the_form_offers_the_mapa_crops_by_name_and_eppo_and_no_parcel_crop():
    _mapa_crop('9901000000000000', 'Trigo blando', ['TRZAX'])
    _mapa_crop('9902000000000000', 'Cebada', ['HORVX', 'HORVW'])
    status, out = dr.options(TENANT)
    crops = [c for c in out['cultivos'] if c['codigo'].startswith('99')]
    assert status == 200
    assert {(c['codigo'], c['nombre'], c['eppo']) for c in crops} == {
        ('9901000000000000', 'Trigo blando', 'TRZAX'),
        ('9902000000000000', 'Cebada', 'HORVX'), ('9902000000000000', 'Cebada', 'HORVW')}
    assert not any(str(c.get('codigo', '')).startswith('urn:') for c in out['cultivos'])


def test_a_mapa_crop_is_recorded_with_its_name_and_eppo():
    _mapa_crop('9902000000000000', 'Cebada', ['HORVX', 'HORVW'])
    _, out = dr.register_direct(TENANT, seed_body(cultivo_nombre=None, cultivo_mapa='9902000000000000',
                                                  cultivo_eppo='HORVW'), 'user-1')
    legal = _row(out['id'])['campos_legales']
    assert (legal['cultivo_nombre'], legal['cultivo_eppo'], legal['cultivo_codigo_mapa'], legal['cultivo_fuente'],
            legal['cultivo_ref']) == ('Cebada', 'HORVW', '9902000000000000', 'catalogo_mapa', None)


@pytest.mark.parametrize('over', [
    {'cultivo_mapa': '0000000000000000', 'cultivo_eppo': 'TRZAX'},   # not in the catalogue
    {'cultivo_mapa': '9902000000000000', 'cultivo_eppo': 'TRZAX'},   # an EPPO code of another crop
    {'cultivo_mapa': ['9902000000000000']},                           # not text
])
def test_a_mapa_crop_that_does_not_hold_is_refused(over):
    _mapa_crop('9902000000000000', 'Cebada', ['HORVX', 'HORVW'])
    with pytest.raises(sr.RecordError) as e:
        dr.register_direct(TENANT, seed_body(cultivo_nombre=None, **over), 'user-1')
    assert (e.value.status, e.value.code) == (422, 'cultivo_not_found')


# --- applicator, pest, equipment and efficacy (PND-581) --------------------------------------------

def _local(out):
    return out['id'].rsplit(':', 1)[1]


def _complete(out, **body):
    return dr.complete_direct(TENANT, _local(out), body, 'user-2')


def _refusal(call, *args, **kw):
    with pytest.raises(sr.RecordError) as e:
        call(*args, **kw)
    return e.value.status, e.value.code


@pytest.mark.parametrize('make', [seed_body, space_body])
def test_the_four_facts_are_in_the_copy_and_in_the_official_attributes(make):
    who = _applicator()
    _, out = dr.register_direct(TENANT, make(aplicador_id=who, plaga='Carbon', equipo_roma='ROMA-1', eficacia='good',
                                             observaciones='nota'), 'user-1')
    row = _row(out['id'])
    legal = row['campos_legales']
    assert (legal['plaga'], legal['equipo_roma'], legal['eficacia'], legal['aplicador']['id'], row['aplicador_id']) == \
        ('Carbon', 'ROMA-1', 'good', who, who)
    assert out['faltan'] == [] and 'cantidad_total' not in legal  # worked out on reading, never stored
    _, rec = broker_get(out['id'])
    machine = rec['machine'] if isinstance(rec['machine'], dict) else rec['machine'][0]
    assert (rec['infection'], machine, rec['efficacy'], rec['detail']) == \
        ('Carbon', {'idmachine': 'ROMA-1'}, {'name': 'good'}, 'nota')


def test_the_api_still_takes_a_record_without_them():
    status, out = dr.register_direct(TENANT, space_body(), 'user-1')
    assert status == 201 and out['faltan'] == ['aplicador']


def test_equipment_without_a_roma_number_stays_in_the_copy():
    _, out = dr.register_direct(TENANT, space_body(equipo_descripcion='Mochila manual'), 'user-1')
    assert _row(out['id'])['campos_legales']['equipo_descripcion'] == 'Mochila manual'
    assert 'machine' not in broker_get(out['id'])[1]
    assert _refusal(dr.register_direct, TENANT, space_body(equipo_roma='R', equipo_descripcion='M'), 'u') == \
        (422, 'equipo_roma_o_descripcion')
    assert _refusal(dr.register_direct, TENANT, space_body(eficacia='great'), 'u') == (422, 'eficacia_invalid')


def test_completing_fills_the_gaps_in_a_new_version_and_keeps_the_previous_one():
    left = _applicator(activo=False)  # made the treatment and left since
    body = seed_body()
    _, out = dr.register_direct(TENANT, body, 'user-1')
    before = _row(out['id'])['campos_legales']
    status, done = _complete(out, version=1, aplicador_id=left, plaga='Carbon', equipo_descripcion='Mezcladora')
    assert (status, done['version'], done['faltan']) == (200, 2, [])
    row = _row(out['id'])
    assert (row['version'], row['aplicador_id'], row['campos_legales']['aplicador']['id']) == (2, left, left)
    changed = {'version', 'aplicador', 'plaga', 'equipo_descripcion', 'faltan'}
    assert {k: v for k, v in row['campos_legales'].items() if k not in changed} == \
        {k: v for k, v in before.items() if k not in changed}
    rec = broker_get(out['id'])[1]
    assert rec['infection'] == 'Carbon' and rec['name'] == 'PRODUCTO X'
    [kept] = db('SELECT version, motivo, aplicador_id, campos_legales, validacion_detalle FROM cue_registro_siex_version '
                'WHERE urn = %s', (out['id'],))
    assert (kept['version'], kept['motivo'], kept['aplicador_id'], kept['campos_legales']) == (1, 'complecion', None, before)
    assert (kept['validacion_detalle']['sustituida_por']['motivo'],
            kept['validacion_detalle']['sustituida_por']['por']) == ('completado', 'user-2')
    # The request that made the record is still recognised.
    assert dr.register_direct(TENANT, body, 'user-1')[1]['version'] == 2


def test_only_gaps_are_filled_and_the_efficacy_may_be_corrected():
    _, out = dr.register_direct(TENANT, space_body(plaga='Gorgojo', equipo_roma='ROMA-1', aplicador_id=_applicator()), 'u')
    for over in ({'plaga': 'Otra'}, {'equipo_roma': 'ROMA-2'}, {'equipo_descripcion': 'Mochila'},
                 {'aplicador_id': _applicator()}):
        assert _refusal(_complete, out, version=1, **over) == (409, 'field_already_stated')
    assert _row(out['id'])['version'] == 1
    assert _complete(out, version=1, eficacia='good')[1]['version'] == 2
    assert _complete(out, version=2, eficacia='poor')[1]['version'] == 3
    assert broker_get(out['id'])[1]['efficacy'] == {'name': 'poor'}
    # The same answer sent again changes nothing, whatever version it names.
    assert _complete(out, version=2, eficacia='poor')[1]['version'] == 3


def test_what_cannot_be_completed_is_refusal():
    _, out = dr.register_direct(TENANT, seed_body(), 'user-1')
    assert _refusal(_complete, out, plaga='x') == (400, 'version_invalid')
    assert _refusal(_complete, out, version=1) == (400, 'nothing_to_complete')
    assert _refusal(_complete, out, version=1, aplicador_id=_applicator(tenant='tenant-b')) == (422, 'aplicador_not_found')
    _, use = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op()})
    assert _refusal(dr.complete_direct, TENANT, _local(use), {'version': 1, 'plaga': 'x'}, 'u') == (422, 'not_a_direct_record')
    assert _refusal(dr.complete_direct, 'tenant-b', _local(out), {'version': 1, 'plaga': 'x'}, 'u') == (404, 'record_not_found')
    sr.withdraw(TENANT, 'AgriPhytosanitary', _local(out), 'duplicado', 'u')
    assert _refusal(_complete, out, version=1, plaga='x') == (410, 'record_withdrawn')


@pytest.mark.parametrize('second', [{'plaga': 'Otra'}, {'equipo_roma': 'ROMA-2'}])
def test_two_people_completing_at_once_never_overwrite_each_other(monkeypatch, second):
    import threading
    import time
    _, out = dr.register_direct(TENANT, seed_body(), 'user-1')
    real, slow, results = sr._broker_overwrite, threading.Event(), {}

    def overwrite(*args):
        slow.set()
        time.sleep(1.0)  # the first holds its uncommitted version while the second arrives
        return real(*args)

    monkeypatch.setattr(sr, '_broker_overwrite', overwrite)

    def call(name, body):
        try:
            results[name] = dr.complete_direct(TENANT, _local(out), dict(body, version=1), name)[0]
        except sr.RecordError as exc:
            results[name] = (exc.status, exc.code)

    threads = [threading.Thread(target=call, args=a) for a in (('first', {'plaga': 'Carbon'}), ('second', second))]
    threads[0].start()
    assert slow.wait(5)
    threads[1].start()
    for t in threads:
        t.join(10)
    assert results['first'] == 200 and results['second'][0] == 409
    legal = _row(out['id'])['campos_legales']
    assert (legal['version'], legal['plaga'], legal['equipo_roma']) == (2, 'Carbon', None)
    assert 'machine' not in broker_get(out['id'])[1]


def test_a_broker_failure_while_completing_leaves_nothing_half_done(monkeypatch):
    _, out = dr.register_direct(TENANT, seed_body(), 'user-1')
    before = _row(out['id'])
    monkeypatch.setattr(sr, 'append_attrs', lambda *a: (502, {}))
    assert _refusal(_complete, out, version=1, plaga='Carbon', aplicador_id=_applicator()) == (502, 'broker_write_failed')
    assert _row(out['id']) == before and _versions(out['id']) == []
