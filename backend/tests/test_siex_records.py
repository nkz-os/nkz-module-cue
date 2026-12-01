"""SIEX records derived from field operations: URN rules, operation checks, builders."""

from unittest.mock import patch

import pytest

from app import siex_records as sr
from app.cue_api import app
from tests.auth_helpers import user_headers

OP = 'urn:ngsi-ld:AgriParcelOperation:acme:op-1'


def spraying_op(**over):
    op = {
        'id': OP,
        'type': 'AgriParcelOperation',
        'operationType': 'spraying',
        'status': 'completed',
        'startedAt': {'@type': 'DateTime', '@value': '2026-05-01T08:00:00Z'},
        'endedAt': {'@type': 'DateTime', '@value': '2026-05-01T10:00:00Z'},
        'hasAgriParcel': 'urn:ngsi-ld:AgriParcel:acme:p-1',
        'productName': 'Producto A',
        'productRegistryRef': 'ES-00001',
        'productRate': 1.5,
        'productRateUnit': 'L/ha',
        'targetPest': 'Oidio',
        'equipmentRoma': 'ROMA-1',
        'sprayVolumeLHa': 300,
        'notes': 'nota',
    }
    op.update(over)
    return op


def fertilization_op(**over):
    op = {
        'id': OP,
        'type': 'AgriParcelOperation',
        'operationType': 'fertilization',
        'status': 'completed',
        'endedAt': {'@type': 'DateTime', '@value': '2026-03-02T10:00:00Z'},
        'hasAgriParcel': 'urn:ngsi-ld:AgriParcel:acme:p-1',
        'fertilizerType': 'NPK 15-15-15',
        'fertilizerRegistryRef': 'F-001',
        'fertilizerRate': 200,
        'nitrogenContent': 15,
    }
    op.update(over)
    return op


class TestUrnRules:
    def test_record_id_is_the_operation_suffix(self):
        assert sr.record_id_for_operation(OP, 'acme') == 'op-1'
        assert sr.record_urn('AgriPhytosanitary', 'acme', 'op-1') == 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1'

    def test_round_trip_back_to_the_operation(self):
        urn = sr.record_urn('AgriFertilize', 'acme', 'op-1')
        assert sr.operation_urn_for_record(urn) == OP

    @pytest.mark.parametrize('bad', [
        'urn:ngsi-ld:AgriParcelOperation:other:op-1',   # another tenant
        'urn:ngsi-ld:AgriParcel:acme:op-1',              # not an operation
        'urn:ngsi-ld:AgriParcelOperation:acme:',         # no id
        'urn:ngsi-ld:AgriParcelOperation:acme:a"b',      # unsafe characters
        'urn:ngsi-ld:AgriParcelOperation:acme:a:b',      # extra segment
        None,
    ])
    def test_foreign_or_malformed_operation_is_rejected(self, bad):
        with pytest.raises(sr.RecordError) as e:
            sr.record_id_for_operation(bad, 'acme')
        assert e.value.status == 400

    def test_state_rejects_non_record_urn(self):
        with pytest.raises(sr.RecordError) as e:
            sr.state('acme', 'urn:ngsi-ld:AgriParcel:acme:p-1')
        assert e.value.status == 400


class TestOperationChecks:
    def test_completed_spraying_passes(self):
        assert sr._check_operation(spraying_op(), 'AgriPhytosanitary') == 'spraying'

    def test_type_mismatch(self):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(spraying_op(), 'AgriFertilize')
        assert (e.value.status, e.value.code) == (422, 'operation_type_mismatch')

    def test_not_completed(self):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(spraying_op(status='incomplete'), 'AgriPhytosanitary')
        assert (e.value.status, e.value.code) == (409, 'operation_not_completed')

    def test_mixture_is_rejected(self):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(spraying_op(productRegistryRef=['ES-1', 'ES-2']), 'AgriPhytosanitary')
        assert (e.value.status, e.value.code) == (422, 'one_product_per_operation')

    def test_not_an_operation(self):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(spraying_op(type='AgriParcel'), 'AgriPhytosanitary')
        assert e.value.status == 422


class TestBuilders:
    def test_phytosanitary_uses_official_attributes_only(self):
        attrs = sr.build_phytosanitary_attrs(spraying_op())
        assert set(attrs) == {
            'name', 'subtype', 'dose', 'measure', 'infection', 'machine', 'dt',
            'soup', 'detail', 'hasAgriParcel',
        }
        assert attrs['subtype']['value'] == {'code': 'ES-00001', 'name': 'Producto A'}
        assert attrs['dose']['value'] == '1.5'          # string in the official schema
        assert attrs['measure']['value'] == 'L/ha'
        assert attrs['machine']['value'] == [{'idmachine': 'ROMA-1'}]
        assert attrs['dt']['value'] == '2026-05-01'
        assert attrs['hasAgriParcel'] == {'type': 'Relationship', 'object': 'urn:ngsi-ld:AgriParcel:acme:p-1'}

    def test_fertilize_uses_official_attributes_only(self):
        attrs = sr.build_fertilize_attrs(fertilization_op())
        assert set(attrs) == {'name', 'subtype', 'dose', 'measure', 'inidate', 'hasAgriParcel'}
        assert attrs['dose']['value'] == 200.0          # number in the official schema
        assert attrs['measure']['value'] == {'symbol': 'kg/ha', 'name': 'kilogram per hectare'}
        assert attrs['inidate']['value'] == '2026-03-02'

    def test_no_platform_or_invented_attributes(self):
        for attrs in (sr.build_phytosanitary_attrs(spraying_op()), sr.build_fertilize_attrs(fertilization_op())):
            assert not {'tenantId', 'isActive', 'version', 'speed', 'aplicador'} & set(attrs)

    def test_parcel_link_read_under_either_name(self):
        op = spraying_op()
        op['refAgriParcel'] = op.pop('hasAgriParcel')
        attrs = sr.build_phytosanitary_attrs(op)
        assert attrs['hasAgriParcel']['object'] == 'urn:ngsi-ld:AgriParcel:acme:p-1'

    @pytest.mark.parametrize('value,text', [(1.5, '1.5'), (2.0, '2'), (0.0000125, '0.0000125'),
                                            (1234567.891, '1234567.891'), (300, '300')])
    def test_numbers_as_plain_decimal_text(self, value, text):
        assert sr._num_text(value) == text

    def test_non_numeric_rate_is_rejected(self):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(fertilization_op(fertilizerRate='lots'), 'AgriFertilize')
        assert (e.value.status, e.value.code) == (422, 'rate_not_a_number')

    def test_missing_rate_writes_no_dose(self):
        attrs = sr.build_fertilize_attrs(fertilization_op(fertilizerRate=None))
        assert 'dose' not in attrs and 'measure' not in attrs


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


class TestRoutes:
    def test_user_route_calls_register_with_caller_tenant(self, client, monkeypatch):
        with patch('app.siex_records.register', return_value=(201, {'id': 'x'})) as reg:
            r = client.post('/api/modules/cue/fertilizaciones', json={'operation_id': OP},
                            headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 201
        assert reg.call_args[0][:2] == ('acme', 'AgriFertilize')

    def test_record_error_maps_to_status_and_code(self, client, monkeypatch):
        with patch('app.siex_records.register', side_effect=sr.RecordError(410, 'record_withdrawn', estado='anulado')):
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP},
                            headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 410
        assert r.get_json() == {'error': 'record_withdrawn', 'estado': 'anulado'}

    def test_put_is_gone(self, client, monkeypatch):
        r = client.put('/api/modules/cue/tratamientos/op-1', json={},
                       headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 405

    def test_state_route_requires_auth(self, client):
        r = client.get('/api/modules/cue/registros/urn:ngsi-ld:AgriFertilize:acme:op-1/estado')
        assert r.status_code == 401

    def test_state_route_internal_read_allowed(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.state', return_value=(200, {'estado': 'vigente'})) as st:
            r = client.get('/api/modules/cue/registros/urn:ngsi-ld:AgriFertilize:acme:op-1/estado',
                           headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code == 200
        assert st.call_args[0][0] == 'acme'

    def test_ledger_down_is_503(self, client, monkeypatch):
        import psycopg2
        with patch('app.siex_records._conn', side_effect=psycopg2.OperationalError('down')):
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP},
                            headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 503
        assert r.get_json() == {'error': 'ledger_unavailable'}

    def test_state_route_other_paths_not_internal(self, client, monkeypatch):
        # Negative control for the allowlist: a nested path is not the state route.
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        r = client.get('/api/modules/cue/registros/a/b/estado',
                       headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code in (403, 404)

    def test_internal_secret_cannot_withdraw(self, client, monkeypatch):
        # Withdrawal is a user action; the internal allowlist does not cover it.
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.withdraw') as wd:
            r = client.delete('/api/modules/cue/tratamientos/op-1',
                              headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code == 403
        wd.assert_not_called()
