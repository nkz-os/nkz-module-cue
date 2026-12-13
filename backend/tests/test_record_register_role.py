"""PND-732: registering (or replacing) a record checks the role in cue itself, not only in field operations and the
screen. Field operations (the internal secret) registers for whoever completed the operation; a user registers
directly only as an adviser or administrator of the tenant."""
from unittest.mock import patch

import pytest

from tests.test_siex_records import INTERNAL, OP, client, user_headers  # noqa: F401 — fixture

PATHS = ['/tratamientos', '/fertilizaciones']


@pytest.mark.parametrize('path', PATHS)
@pytest.mark.parametrize('roles', [['Farmer'], ['GestorCUE'], []])
def test_a_user_who_is_not_a_record_manager_cannot_register(client, monkeypatch, path, roles):
    with patch('app.siex_records.register') as reg:
        r = client.post(f'/api/modules/cue{path}', json={'operation_id': OP},
                        headers=user_headers(monkeypatch, tenant='acme', roles=roles))
    assert r.status_code == 403 and r.get_json() == {'error': 'record_manager_required'}
    reg.assert_not_called()


@pytest.mark.parametrize('path', PATHS)
def test_a_farmer_cannot_replace_a_record_either(client, monkeypatch, path):
    with patch('app.siex_records.register') as reg:
        r = client.post(f'/api/modules/cue{path}', json={'operation_id': OP, 'reemplazar': True, 'motivo': 'm'},
                        headers=user_headers(monkeypatch, tenant='acme', roles=['Farmer']))
    assert r.status_code == 403
    reg.assert_not_called()


@pytest.mark.parametrize('path', PATHS)
def test_a_gestor_for_another_tenant_cannot_register_whatever_their_roles(client, monkeypatch, path):
    with patch('app.siex_records.register') as reg, \
         patch('app.auth_middleware._validate_gestor_access', return_value=True):
        r = client.post(f'/api/modules/cue{path}?gestor_tenant=tenant-b', json={'operation_id': OP},
                        headers=user_headers(monkeypatch, tenant='acme', roles=['GestorCUE', 'TenantAdmin']))
    assert r.status_code == 403
    reg.assert_not_called()


@pytest.mark.parametrize('path', PATHS)
@pytest.mark.parametrize('roles', [['TechnicalConsultant'], ['TenantAdmin'], ['PlatformAdmin'], None])
def test_a_record_manager_or_field_operations_registers(client, monkeypatch, path, roles):
    # Negative control: who may register still does.
    monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
    headers = INTERNAL if roles is None else user_headers(monkeypatch, tenant='acme', roles=roles)
    with patch('app.siex_records.register', return_value=(201, {'id': 'x'})) as reg:
        r = client.post(f'/api/modules/cue{path}', json={'operation_id': OP}, headers=headers)
    assert r.status_code == 201
    reg.assert_called_once()
