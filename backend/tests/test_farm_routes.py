"""PND-773: the farm (AgriFarm in the broker) and its holder (CUE's table): who writes, who reads the holder, one
farm per tenant, one save across both stores, and the request's own shape back on read."""
from unittest.mock import patch

import pytest

from app import farm_routes as fr
from tests.auth_helpers import user_headers
from tests.test_siex_records import client  # noqa: F401 — fixture

URL = '/api/modules/cue/explotaciones'
FARM = 'urn:ngsi-ld:AgriFarm:acme:f1'
HOLDER = {'tipo_persona': 'fisica', 'nif': '12345678Z', 'nombre_o_razon_social': 'Ana', 'apellidos': 'Prueba',
          'domicilio': 'Calle 1', 'cp': '31000', 'municipio': 'Villa', 'provincia': 'Navarra',
          'telefono': '600000000', 'email': 'ana@example.org'}
BODY = {'nombre': 'Finca Uno', 'descripcion': 'd', 'calle': 'Camino 2', 'cp': '31001', 'municipio': 'Villa',
        'provincia': 'Navarra', 'regepa': 'ES310000000001', 'cif_entidad_habilitada': '',
        'coordenadas': {'type': 'Point', 'coordinates': [-1.6, 42.8]}, 'titular': HOLDER}
ENTITY = {'id': FARM, 'type': 'AgriFarm', 'name': {'type': 'Property', 'value': 'Finca Uno'},
          'address': {'type': 'Property', 'value': {'streetAddress': 'Camino 2', 'postalCode': '31001',
                                                    'addressLocality': 'Villa', 'addressRegion': 'Navarra',
                                                    'addressCountry': 'ES'}},
          'location': {'type': 'GeoProperty', 'value': {'type': 'Point', 'coordinates': [-1.6, 42.8]}},
          'regepa': {'type': 'Property', 'value': 'ES310000000001'}}


class FakeConn:
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.sql, self.committed, self.rolled_back = rows or [], fail, [], False, False

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def execute(s, sql, params=None):
                if conn.fail:
                    import psycopg2
                    raise psycopg2.OperationalError('server closed the connection 12345678Z')
                conn.sql.append((sql, params))
            def fetchall(s): return conn.rows
        return Cur()

    def commit(self): self.committed = True
    def rollback(self): self.rolled_back = True
    def close(self): pass


@pytest.fixture
def broker():
    calls = {'create': [], 'append': [], 'update': []}
    state = {'active': [], 'entity': ENTITY, 'write_status': 201}

    def query(entity_type, tenant, params=None):
        calls.setdefault('query_tenant', []).append(tenant)
        return 200, list(state['active'])
    with patch.object(fr, 'query_entities', side_effect=query), \
         patch.object(fr, 'get_entity', side_effect=lambda *a, **k: (200, dict(state['entity']))), \
         patch.object(fr, 'read_ref', side_effect=lambda *a, **k: (200, dict(state['entity']))), \
         patch.object(fr, 'get_entity_by_uri', side_effect=lambda *a, **k: (200, dict(state['entity']))), \
         patch.object(fr, 'append_attrs_by_uri', side_effect=lambda tn, uri, attrs: calls['append'].append(
             (tn, uri.split(':')[-1], attrs)) or (204, {})), \
         patch.object(fr, 'create_entity', side_effect=lambda t, tn, i, attrs: calls['create'].append((tn, i, attrs)) or (state['write_status'], {})), \
         patch.object(fr, 'append_attrs', side_effect=lambda t, tn, i, attrs: calls['append'].append((tn, i, attrs)) or (204, {})), \
         patch.object(fr, 'update_entity', side_effect=lambda t, tn, i, attrs: calls['update'].append((tn, i, attrs)) or (204, {})):
        yield calls, state


@pytest.mark.parametrize('roles', [['Farmer'], ['GestorCUE'], []])
def test_a_user_who_does_not_manage_the_farm_cannot_write_it(client, monkeypatch, broker, roles):
    calls, _ = broker
    h = user_headers(monkeypatch, 'acme', roles=roles)
    assert client.post(URL, json=BODY, headers=h).status_code == 403
    assert client.put(f'{URL}/f1', json=BODY, headers=h).status_code == 403
    assert client.delete(f'{URL}/f1', headers=h).status_code == 403
    assert client.post(f'{URL}/f1/restore', headers=h).status_code == 403
    assert calls['create'] == calls['append'] == calls['update'] == []


def test_a_gestor_without_a_current_authorisation_is_refused(client, monkeypatch, broker):
    with patch('app.auth_middleware._validate_gestor_access', return_value=False):
        r = client.post(f'{URL}?gestor_tenant=tenant-b', json=BODY,
                        headers=user_headers(monkeypatch, 'acme', roles=['GestorCUE']))
    assert r.status_code == 403 and broker[0]['create'] == []


def test_a_gestor_with_a_current_authorisation_writes_for_that_tenant(client, monkeypatch, broker):
    conn = FakeConn()
    with patch('app.auth_middleware._validate_gestor_access', return_value=True), patch.object(fr, '_conn', return_value=conn):
        r = client.post(f'{URL}?gestor_tenant=tenant-b', json=BODY,
                        headers=user_headers(monkeypatch, 'acme', roles=['GestorCUE']))
    assert r.status_code == 201
    assert broker[0]['create'][0][0] == 'tenant-b' and conn.sql[0][1][0] == 'tenant-b' and conn.committed


@pytest.mark.parametrize('roles', [['TenantAdmin'], ['TechnicalConsultant'], ['PlatformAdmin']])
def test_a_manager_creates_the_farm_and_its_holder_in_one_save(client, monkeypatch, broker, roles):
    conn = FakeConn()
    with patch.object(fr, '_conn', return_value=conn):
        r = client.post(URL, json=BODY, headers=user_headers(monkeypatch, 'acme', roles=roles))
    assert r.status_code == 201, r.get_json()
    tenant, _, attrs = broker[0]['create'][0]
    assert tenant == 'acme' and 'ownedBy' not in attrs and 'contactPoint' not in attrs
    assert attrs['address']['value'] == {'streetAddress': 'Camino 2', 'postalCode': '31001', 'addressLocality': 'Villa',
                                         'addressRegion': 'Navarra', 'addressCountry': 'ES'}
    # The GeoJSON Point the screen sends (it used to crash the route).
    assert attrs['location']['value'] == {'type': 'Point', 'coordinates': [-1.6, 42.8]}
    assert attrs['regepa']['value'] == 'ES310000000001'
    assert conn.committed and not conn.rolled_back and '12345678Z' in conn.sql[0][1]


def test_the_screen_reads_back_what_it_sent(client, monkeypatch, broker):
    conn = FakeConn(rows=[dict(HOLDER, farm_id=FARM, representante_nif=None, representante_nombre=None)])
    with patch.object(fr, '_conn', return_value=conn):
        view = client.get(f'{URL}/f1', headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])).get_json()
    for key in ('nombre', 'calle', 'cp', 'municipio', 'provincia', 'regepa'):
        assert view[key] == BODY[key]
    assert view['coordenadas'] == [-1.6, 42.8] and view['titular']['nif'] == '12345678Z'


def test_other_users_of_the_tenant_never_see_the_holder(client, monkeypatch, broker):
    with patch.object(fr, '_conn', side_effect=AssertionError('the holder must not be read')):
        h = user_headers(monkeypatch, 'acme', roles=['Farmer'])
        one = client.get(f'{URL}/f1', headers=h).get_json()
        broker[1]['active'] = [ENTITY]
        listed = client.get(URL, headers=h).get_json()
    assert 'titular' not in one and one['nombre'] == 'Finca Uno' and one['regepa'] == 'ES310000000001'
    assert listed and all('titular' not in f for f in listed)


def test_a_second_farm_is_refused(client, monkeypatch, broker):
    broker[1]['active'] = [ENTITY]
    with patch.object(fr, '_conn', side_effect=AssertionError('nothing is written')):
        r = client.post(URL, json=BODY, headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 409 and r.get_json() == {'error': 'explotacion_existente', 'id': FARM}
    assert broker[0]['create'] == []


def test_restoring_a_farm_while_another_is_active_is_refused(client, monkeypatch, broker):
    broker[1]['active'] = [dict(ENTITY, id='urn:ngsi-ld:AgriFarm:acme:f2')]
    r = client.post(f'{URL}/f1/restore', headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 409 and broker[0]['update'] == []


@pytest.mark.parametrize('body,code', [
    (dict(BODY, titular=dict(HOLDER, nif='12345678A')), 'nif_invalido'),
    (dict(BODY, titular=dict(HOLDER, nombre_o_razon_social='')), 'nombre_o_razon_social_obligatorio'),
    (dict(BODY, titular=dict(HOLDER, representante_nif='X')), 'representante_nif_invalido'),
    (dict(BODY, nif='12345678Z'), 'nif_va_en_titular'),
    (dict(BODY, nombre=''), 'nombre_obligatorio'),
    (dict(BODY, coordenadas={'type': 'Point', 'coordinates': [500, 1]}), 'coordenadas_invalidas'),
])
def test_an_invalid_request_writes_nothing_and_never_echoes_the_nif(client, monkeypatch, broker, body, code):
    with patch.object(fr, '_conn', side_effect=AssertionError('nothing is written')):
        r = client.post(URL, json=body, headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 422 and r.get_json() == {'error': code}
    assert '12345678' not in r.get_data(as_text=True) and broker[0]['create'] == []


def test_a_failed_broker_write_rolls_the_holder_back(client, monkeypatch, broker):
    broker[1]['write_status'] = 500
    conn = FakeConn()
    with patch.object(fr, '_conn', return_value=conn):
        r = client.post(URL, json=BODY, headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 502 and conn.rolled_back and not conn.committed


def test_a_holder_store_failure_is_a_503_without_the_row_in_the_log(client, monkeypatch, broker, caplog):
    with patch.object(fr, '_conn', return_value=FakeConn(fail=True)):
        r = client.post(URL, json=BODY, headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 503 and r.get_json() == {'error': 'holder_store_unavailable'}
    assert '12345678Z' not in caplog.text


def test_an_edit_adds_attributes_the_farm_did_not_have(client, monkeypatch, broker):
    broker[1]['entity'] = {'id': FARM, 'type': 'AgriFarm', 'name': {'type': 'Property', 'value': 'Finca Uno'}}
    with patch.object(fr, '_conn', return_value=FakeConn()):
        r = client.put(f'{URL}/{FARM}', json={'regepa': 'ES31X', 'coordenadas': [-1.6, 42.8]},
                       headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 200, r.get_json()
    # POST /attrs (append), which creates a missing attribute; the URN the list returns is accepted as the id.
    [(tenant, short, attrs)] = broker[0]['append']
    assert (tenant, short) == ('acme', 'f1') and set(attrs) == {'regepa', 'location'}


def test_a_tenant_the_broker_does_not_know_yet_has_no_farm_and_can_create_one(client, monkeypatch, broker):
    unknown = (404, {'type': 'ngsi-ld/errors/NonExistingTenant', 'title': 'No such tenant'})
    with patch.object(fr, 'query_entities', return_value=unknown), patch.object(fr, '_conn', return_value=FakeConn()):
        h = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
        assert client.get(URL, headers=h).get_json() == []
        assert client.post(URL, json=BODY, headers=h).status_code == 201
    # Any other 404 or failure is not an empty list.
    with patch.object(fr, 'query_entities', return_value=(404, {'type': 'x/ResourceNotFound'})):
        assert client.post(URL, json=BODY, headers=h).status_code == 503


# --- review of 13-12: the SIEX routes carry the holder's NIF -------------------------------------

SIEX = [('get', '/api/modules/cue/serialize/f1'), ('post', '/api/modules/cue/submit/f1'), ('get', '/api/modules/cue/rea/f1')]


@pytest.mark.parametrize('method,path', SIEX)
@pytest.mark.parametrize('roles', [['Farmer'], ['GestorCUE'], []])
def test_the_siex_routes_that_carry_the_nif_are_for_farm_managers_only(client, monkeypatch, method, path, roles):
    import app.cue_api as api
    with patch.object(api, 'get_entity', side_effect=AssertionError('nothing is read')), \
         patch.object(api, '_holder_nif', side_effect=AssertionError('the holder is not read')):
        r = getattr(client, method)(path, json={}, headers=user_headers(monkeypatch, 'acme', roles=roles))
    assert r.status_code == 403 and r.get_json() == {'error': 'farm_manager_required'}


def test_the_rea_download_takes_the_nif_from_the_holder_not_from_owned_by(client, monkeypatch):
    import app.cue_api as api
    farm = {'id': FARM, 'regepa': {'type': 'Property', 'value': '31-00001'},
            'ownedBy': {'type': 'Relationship', 'object': 'urn:ngsi-ld:Person:acme:99999999R'}}
    with patch.object(api, 'get_entity', return_value=(200, farm)), \
         patch.object(api, 'resolve_iuws_url', return_value='https://iuws.invalid'), \
         patch.object(api, '_holder_nif', return_value='12345678Z'), \
         patch.object(api, 'download_rea', return_value=(200, {'ok': True})) as rea:
        r = client.get('/api/modules/cue/rea/f1', headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 200 and rea.call_args[0][1] == '12345678Z'
    with patch.object(api, 'get_entity', return_value=(200, farm)), \
         patch.object(api, 'resolve_iuws_url', return_value='https://iuws.invalid'), \
         patch.object(api, '_holder_nif', return_value=''):
        r = client.get('/api/modules/cue/rea/f1', headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 400 and r.get_json() == {'error': 'titular_sin_nif'}


def test_a_nul_character_is_a_field_error_not_a_500(client, monkeypatch, broker):
    body = dict(BODY, titular=dict(HOLDER, domicilio='Calle\x001'))
    with patch.object(fr, '_conn', side_effect=AssertionError('nothing is written')):
        r = client.post(URL, json=body, headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 422 and r.get_json() == {'error': 'domicilio_invalido'}
    r = client.post(URL, json=dict(BODY, nombre='Fin\x00ca'), headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']))
    assert r.status_code == 422 and r.get_json() == {'error': 'nombre_invalido'}
