"""PND-747/748: who may record a treatment of seed or of a closed space, and what the route does on failure."""
from unittest.mock import patch

import pytest

from app.orion_client import OrionReadError
from tests.test_siex_records import INTERNAL, client, user_headers  # noqa: F401 — fixture

PATH = '/api/modules/cue/registros-directos'


@pytest.mark.parametrize('roles', [['Farmer'], ['GestorCUE'], []])
def test_a_user_who_is_not_a_record_manager_cannot_record(client, monkeypatch, roles):
    with patch('app.direct_records.register_direct') as reg:
        r = client.post(PATH, json={'clave': 'x'}, headers=user_headers(monkeypatch, tenant='acme', roles=roles))
    assert r.status_code == 403 and r.get_json() == {'error': 'record_manager_required'}
    reg.assert_not_called()


def test_field_operations_cannot_record_one(client, monkeypatch):
    monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
    with patch('app.direct_records.register_direct') as reg:
        r = client.post(PATH, json={'clave': 'x'}, headers=INTERNAL)
    assert r.status_code in (401, 403)
    reg.assert_not_called()


def test_a_gestor_for_another_tenant_cannot_record_whatever_their_roles(client, monkeypatch):
    with patch('app.direct_records.register_direct') as reg, \
         patch('app.auth_middleware._validate_gestor_access', return_value=True):
        r = client.post(f'{PATH}?gestor_tenant=tenant-b', json={'clave': 'x'},
                        headers=user_headers(monkeypatch, tenant='acme', roles=['GestorCUE', 'TenantAdmin']))
    assert r.status_code == 403
    reg.assert_not_called()


@pytest.mark.parametrize('roles', [['TechnicalConsultant'], ['TenantAdmin'], ['PlatformAdmin']])
def test_a_record_manager_records(client, monkeypatch, roles):
    # Negative control of the three above: who may record still does, as themselves.
    with patch('app.direct_records.register_direct', return_value=(201, {'id': 'x'})) as reg:
        r = client.post(PATH, json={'clave': 'k', 'usuario': 'someone-else'},
                        headers=user_headers(monkeypatch, tenant='acme', roles=roles))
    assert r.status_code == 201
    (tenant, body, user), _ = reg.call_args
    assert tenant == 'acme' and body['clave'] == 'k' and user != 'someone-else'


def test_an_unreadable_broker_is_a_503_and_never_a_500(client, monkeypatch):
    with patch('app.direct_records.register_direct', side_effect=OrionReadError('Building', 500, {})):
        r = client.post(PATH, json={'clave': 'k'}, headers=user_headers(monkeypatch, tenant='acme', roles=['TenantAdmin']))
    assert r.status_code == 503 and r.get_json() == {'error': 'broker_unavailable'}
    with patch('app.direct_records.query_all', side_effect=OrionReadError('Building', 500, {})):
        r = client.get(f'{PATH}/opciones', headers=user_headers(monkeypatch, tenant='acme', roles=['Farmer']))
    assert r.status_code == 503


def test_the_options_list_facilities_farms_and_the_mapa_crops(client, monkeypatch):
    def fake(etype, tenant, params=None):
        return {
            'Building': [{'id': 'urn:ngsi-ld:Building:acme:b1', 'type': 'Building', 'name': 'Almacen',
                          'category': ['warehouse']}],
            'AgriGreenhouse': [{'id': 'urn:ngsi-ld:AgriGreenhouse:acme:g1', 'type': 'AgriGreenhouse', 'name': 'Inv'}],
            'AgriFarm': [{'id': 'urn:ngsi-ld:AgriFarm:acme:f1', 'type': 'AgriFarm', 'name': 'Finca'}],
        }[etype]
    mapa = [{'codigo_cultivo': '1', 'nombre': 'Trigo blando', 'tipo': 'Vegetal', 'eppo': ['TRZAX']}]
    with patch('app.direct_records.query_all', side_effect=fake), \
            patch('app.direct_records._mapa_crops', return_value=mapa):
        r = client.get(f'{PATH}/opciones', headers=user_headers(monkeypatch, tenant='acme', roles=['Farmer']))
    body = r.get_json()
    assert r.status_code == 200
    assert set(body['campos']) == {'plaga', 'equipo_roma', 'equipo_descripcion', 'eficacia', 'completar'}
    assert [i['id'] for i in body['instalaciones']] == ['urn:ngsi-ld:Building:acme:b1', 'urn:ngsi-ld:AgriGreenhouse:acme:g1']
    assert body['instalaciones'][0]['categoria'] == ['warehouse']
    assert body['explotaciones'] == [{'id': 'urn:ngsi-ld:AgriFarm:acme:f1', 'nombre': 'Finca'}]
    assert 'L/t' in body['unidades']['semilla']['dosis']
    assert body['cultivos'] == [{'codigo': '1', 'nombre': 'Trigo blando', 'tipo': 'Vegetal', 'eppo': 'TRZAX'}]


@pytest.mark.parametrize('roles,status', [(['Farmer'], 403), (['TechnicalConsultant'], 200)])
def test_only_a_record_manager_completes_a_record(client, monkeypatch, roles, status):
    with patch('app.direct_records.complete_direct', return_value=(200, {'id': 'x'})) as complete:
        r = client.post(f'{PATH}/seedtreat-1/completar', json={'version': 1, 'plaga': 'x'},
                        headers=user_headers(monkeypatch, tenant='acme', roles=roles))
    assert r.status_code == status and complete.called is (status == 200)
    if status == 200:
        assert complete.call_args[0][:2] == ('acme', 'seedtreat-1')
