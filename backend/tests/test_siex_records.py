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
    @pytest.mark.parametrize('machine', [
        [{'idmachine': 'ROMA-9'}],                                 # as field-ops writes it
        {'idmachine': 'ROMA-9'},                                   # as the broker returns a one-item list
        {'type': 'Property', 'value': {'idmachine': 'ROMA-9'}},    # normalized, collapsed
        {'type': 'Property', 'value': [{'id': 'ROMA-9'}]},
    ])
    def test_equipment_is_read_from_machine_before_the_legacy_names(self, machine):
        attrs = sr.build_phytosanitary_attrs(spraying_op(machine=machine))  # spraying_op also has equipmentRoma
        assert attrs['machine']['value'] == [{'idmachine': 'ROMA-9'}]

    def test_a_bare_machine_identifier_is_read(self):
        attrs = sr.build_phytosanitary_attrs(spraying_op(machine={'type': 'Property', 'value': ' ROMA-9 '}))
        assert attrs['machine']['value'] == [{'idmachine': 'ROMA-9'}]

    @pytest.mark.parametrize('machine', [[], {}, [{'idmachine': ''}], ' ', [None]])
    def test_a_machine_without_an_identifier_falls_back_to_the_legacy_name(self, machine):
        attrs = sr.build_phytosanitary_attrs(spraying_op(machine=machine))
        assert attrs['machine']['value'] == [{'idmachine': 'ROMA-1'}]

    def test_pest_is_read_from_target_and_targetPest_only_as_legacy(self):
        op = {k: v for k, v in spraying_op().items() if k != 'targetPest'}
        target = {**op, 'target': {'type': 'Property', 'value': 'Caracoles'}}  # what field-ops stores
        assert sr.build_phytosanitary_attrs(target)['infection']['value'] == 'Caracoles'
        assert sr.build_phytosanitary_attrs({**target, 'targetPest': 'Oidio'})['infection']['value'] == 'Caracoles'
        assert sr.build_phytosanitary_attrs(spraying_op())['infection']['value'] == 'Oidio'
        assert 'infection' not in sr.build_phytosanitary_attrs(op)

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
                            headers=user_headers(monkeypatch, tenant='acme', roles=['TechnicalConsultant']))
        assert r.status_code == 201
        assert reg.call_args[0][:2] == ('acme', 'AgriFertilize')

    def test_record_error_maps_to_status_and_code(self, client, monkeypatch):
        with patch('app.siex_records.register', side_effect=sr.RecordError(410, 'record_withdrawn', estado='anulado')):
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP},
                            headers=user_headers(monkeypatch, tenant='acme', roles=['TechnicalConsultant']))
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

    def test_state_route_passes_the_proposed_applicator(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        ref = 'urn:nkz:cue:acme:aplicador:4'
        with patch('app.siex_records.state', return_value=(200, {'estado': 'vigente'})) as st:
            r = client.get('/api/modules/cue/registros/urn:ngsi-ld:AgriPhytosanitary:acme:op-1/estado',
                           query_string={'aplicador': ref},
                           headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code == 200
        assert st.call_args[0] == ('acme', 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1', ref)

    def test_ledger_down_is_503(self, client, monkeypatch):
        import psycopg2
        with patch('app.siex_records._conn', side_effect=psycopg2.OperationalError('down')):
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP},
                            headers=user_headers(monkeypatch, tenant='acme', roles=['TechnicalConsultant']))
        assert r.status_code == 503
        assert r.get_json() == {'error': 'ledger_unavailable'}

    def test_land_situation_route_calls_completion_with_caller_tenant(self, client, monkeypatch):
        with patch('app.siex_records.complete_land_situation', return_value=(200, {'id': 'x'})) as fn:
            r = client.post('/api/modules/cue/tratamientos/op-1/campos-legales', json={'situacion_tierra': 'barbecho'},
                            headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 200
        assert fn.call_args[0] == ('acme', 'op-1', {'situacion_tierra': 'barbecho'})

    def test_land_situation_route_is_not_internal(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        r = client.post('/api/modules/cue/tratamientos/op-1/campos-legales', json={'situacion_tierra': 'x'},
                        headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code == 403

    def test_revalidate_needs_an_admin(self, client, monkeypatch):
        with patch('app.siex_records.revalidate') as fn:
            r = client.post('/api/modules/cue/registros/revalidar', headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 403 and not fn.called

    def test_revalidate_runs_for_the_admin_tenant(self, client, monkeypatch):
        with patch('app.siex_records.revalidate', return_value=(200, {'cambiados': []})) as fn:
            r = client.post('/api/modules/cue/registros/revalidar',
                            headers=user_headers(monkeypatch, tenant='acme', roles=['TenantAdmin']))
        assert r.status_code == 200 and fn.call_args[0] == ('acme',)

    def test_land_situation_must_be_text(self):
        for bad in ({}, {'situacion_tierra': ''}, {'situacion_tierra': 3}, {'situacion_tierra': 'x' * 201}):
            with pytest.raises(sr.RecordError) as e:
                sr.complete_land_situation('acme', 'op-1', bad)
            assert (e.value.status, e.value.code) == (400, 'situacion_tierra_invalid')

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

    MOVES = [('delete', '/tratamientos/op-1', 'withdraw'), ('post', '/tratamientos/op-1/baja', 'withdraw'),
             ('post', '/tratamientos/op-1/restore', 'restore'), ('delete', '/fertilizaciones/op-1', 'withdraw'),
             ('post', '/fertilizaciones/op-1/baja', 'withdraw'), ('post', '/fertilizaciones/op-1/restore', 'restore')]

    @pytest.mark.parametrize('verb,path,fn', MOVES)
    @pytest.mark.parametrize('roles,allowed', [
        (['Farmer'], False), (['GestorCUE'], False), (['TechnicalConsultant'], True), (['TenantAdmin'], True),
        (['PlatformAdmin'], True),
    ])
    def test_only_an_adviser_or_admin_withdraws_or_restores(self, client, monkeypatch, verb, path, fn, roles, allowed):
        with patch(f'app.siex_records.{fn}', return_value=(200, {'id': 'x'})) as mock:
            r = getattr(client, verb)(f'/api/modules/cue{path}', json={'motivo': 'duplicado'},
                                      headers=user_headers(monkeypatch, tenant='acme', roles=roles))
        assert r.status_code == (200 if allowed else 403)
        if allowed:
            record_type = 'AgriPhytosanitary' if 'tratamientos' in path else 'AgriFertilize'
            mock.assert_called_once_with('acme', record_type, 'op-1', 'duplicado', 'user-1')
        else:
            mock.assert_not_called()

    def test_a_gestor_cannot_withdraw_in_another_tenant_whatever_their_roles(self, client, monkeypatch):
        with patch('app.siex_records.withdraw') as wd, patch('app.auth_middleware._validate_gestor_access', return_value=True):
            r = client.post('/api/modules/cue/tratamientos/op-1/baja?gestor_tenant=tenant-b', json={'motivo': 'x'},
                            headers=user_headers(monkeypatch, tenant='acme', roles=['GestorCUE', 'TenantAdmin']))
        assert r.status_code == 403 and r.get_json() == {'error': 'record_manager_required'}
        wd.assert_not_called()

    @pytest.mark.parametrize('motivo', [None, '', '  ', 3, 'x' * 301])
    @pytest.mark.parametrize('fn', [sr.withdraw, sr.restore])
    def test_the_reason_is_compulsory(self, fn, motivo):
        with pytest.raises(sr.RecordError) as e:  # before any read
            fn('acme', 'AgriPhytosanitary', 'op-1', motivo, 'user-1')
        assert (e.value.status, e.value.code) == (400, 'motivo_invalid')

    def test_a_request_without_body_gives_no_reason(self, client, monkeypatch):
        r = client.delete('/api/modules/cue/tratamientos/op-1',
                          headers=user_headers(monkeypatch, tenant='acme', roles=['TenantAdmin']))
        assert r.status_code == 400 and r.get_json()['error'] == 'motivo_invalid'


class TestLegalVerdict:
    """v2.2: the verdict qualifies the recorded fact; it never refuses the record."""

    COPY = {'dia': '2026-05-01', 'numero_registro': 'ES-00001', 'dosis': 1.5, 'plaga': 'Oidio',
            'cultivo_eppo': 'TRZAX', 'cultivo_nombre': 'trigo blando'}

    def test_the_rules_get_the_eppo_code_and_the_name_in_one_call(self, monkeypatch):
        seen = []
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'valido', 'causa': None, 'motivos': [], 'avisos': []})
        assert sr.assess(dict(self.COPY))['estado'] == 'valido'
        assert [(k['cultivo_eppo'], k['cultivo_nombre']) for k in seen] == [('TRZAX', 'trigo blando')]

    def test_without_crop_the_rules_get_no_crop(self, monkeypatch):
        seen = []
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'no_validado', 'causa': 'sin_cultivo', 'motivos': [], 'avisos': []})
        copy = dict(self.COPY, cultivo_eppo=None, cultivo_nombre=None, situacion_tierra='barbecho')
        assert sr.assess(copy)['causa'] == 'sin_cultivo'
        assert (seen[0]['cultivo_eppo'], seen[0]['cultivo_nombre']) == (None, None)

    def test_a_missing_dose_reaches_the_rules_as_missing(self, monkeypatch):
        seen = []
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'no_validado', 'causa': 'sin_dosis', 'motivos': [], 'avisos': []})
        sr.assess(dict(self.COPY, dosis=None))
        assert seen[0]['dosis'] is None  # never 0.0, which a maximum would accept

    def test_the_day_of_the_rules_is_the_local_day(self, monkeypatch):
        seen = []
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'valido', 'causa': None, 'motivos': [], 'avisos': []})
        sr.assess(dict(self.COPY, dia='2026-11-10'))
        assert str(seen[0]['fecha_aplicacion']) == '2026-11-10'

    def test_masters_unavailable_is_503_and_no_verdict(self, monkeypatch):
        from app.rules.engine import RulesUnavailable

        def down(**kw):
            raise RulesUnavailable('cue_producto_ropo')
        monkeypatch.setattr(sr, 'assess_tratamiento', down)
        with pytest.raises(sr.RecordError) as e:
            sr.assess(dict(self.COPY))
        assert (e.value.status, e.value.code) == (503, 'rules_unavailable')

    def test_builder_takes_day_and_crop_from_the_legal_copy(self):
        crop = 'urn:ngsi-ld:AgriCrop:acme:c-1'
        attrs = sr.build_phytosanitary_attrs(spraying_op(), {'dia': '2026-04-30', 'cultivo_ref': crop})
        assert attrs['dt']['value'] == '2026-04-30'
        assert attrs['hasAgriCrop'] == {'type': 'Relationship', 'object': crop}

    def test_builder_writes_no_empty_structure(self):
        # Coraine rejects {} or [] inside a value: absent fields are omitted, never sent empty.
        op = spraying_op(productName='', productRegistryRef='', equipmentRoma='', notes='')
        attrs = sr.build_phytosanitary_attrs(op, {'dia': '2026-05-01', 'cultivo_ref': None})
        assert 'hasAgriCrop' not in attrs and 'subtype' not in attrs and 'machine' not in attrs
        for attr in attrs.values():
            assert attr.get('value') not in ({}, [])


class TestSubmitGate:
    LEGAL = {'version': 2, 'faltan': []}

    def row(self, **over):
        r = {'version': 2, 'validacion_estado': 'valido', 'campos_legales': dict(self.LEGAL)}
        r.update(over)
        return r

    def test_valid_complete_current_copy_can_be_sent(self):
        assert sr.not_submittable(self.row()) == []

    @pytest.mark.parametrize('over,reason', [
        ({'campos_legales': None}, 'copia_legal_ausente'),
        ({'version': 3}, 'copia_legal_desfasada'),
        ({'validacion_estado': 'no_validado'}, 'validacion_no_validado'),
        ({'validacion_estado': 'no_valido'}, 'validacion_no_valido'),
        ({'validacion_estado': None}, 'validacion_ausente'),
        ({'campos_legales': {'version': 2, 'faltan': ['dosis']}}, 'falta_dosis'),
    ])
    def test_reasons(self, over, reason):
        assert reason in sr.not_submittable(self.row(**over))

    def test_gate_refuses_with_every_blocked_record(self, monkeypatch):
        rows = [{'urn': 'urn:a', **self.row()}, {'urn': 'urn:b', **self.row(validacion_estado='no_valido')}]

        class Cur:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, *a): pass
            def fetchall(self): return rows

        class Conn:
            def cursor(self): return Cur()
            def close(self): pass
        monkeypatch.setattr(sr, '_conn', lambda: Conn())
        with pytest.raises(sr.RecordError) as e:
            sr.require_submittable('acme', [{'id': 'urn:a'}, {'id': 'urn:b'}, {'id': 'urn:c'}])
        assert (e.value.status, e.value.code) == (409, 'record_not_submittable')
        assert e.value.extra['registros'] == [
            {'id': 'urn:b', 'motivos': ['validacion_no_valido']}, {'id': 'urn:c', 'motivos': ['sin_registro']}]
        sr.require_submittable('acme', [{'id': 'urn:a'}])  # negative control: a sendable record passes


class TestRegisterExport:
    @pytest.fixture(autouse=True)
    def pending(self, monkeypatch):
        """Nothing unregistered unless a test says otherwise (the real one reads the broker)."""
        monkeypatch.setattr(sr, 'unregistered', lambda *a: {'sin_registrar': [], 'sin_completar': []})

    def test_export_says_what_the_register_does_not_hold(self, client, monkeypatch):
        from app.cue_api import SourceReadError
        url = '/api/modules/cue/registro-fitosanitario/export?campana=2026&formato='
        h = user_headers(monkeypatch, tenant='acme')
        with patch('app.siex_records.export_register', return_value=[dict(self.ROW)]):
            with patch('app.siex_records.unregistered',
                       return_value={'sin_registrar': [{'operacion_id': 'x'}], 'sin_completar': []}) as fn:
                r = client.get(url + 'json', headers=h)
                assert [str(a) for a in fn.call_args[0]] == ['acme', '2026-01-01', '2026-12-31']
                assert r.get_json()['sin_registrar'] == [{'operacion_id': 'x'}] and len(r.get_json()['registros']) == 1
                csv = client.get(url + 'csv', headers=h)
                assert csv.headers['X-Registro-Sin-Registrar'] == '1'
                assert len(csv.get_data(as_text=True).strip().split('\r\n')) == 2  # never added as a row
            # Not checked is said, never a zero; the register itself is exported.
            with patch('app.siex_records.unregistered', side_effect=SourceReadError('down')):
                r = client.get(url + 'json', headers=h)
                assert r.status_code == 200 and r.get_json()['sin_registrar'] is None
                assert r.get_json()['sin_completar'] is None
                assert client.get(url + 'csv', headers=h).headers['X-Registro-Sin-Registrar'] == 'desconocido'

    def test_export_row_says_why_it_was_withdrawn(self):
        r = {'urn': 'urn:a', 'operation_urn': 'urn:op', 'version': 1, 'estado': 'anulado', 'validacion_estado': None,
             'validacion_detalle': {'baja': {'motivo': 'duplicado', 'por': 'user-1', 'en': 'T'}},
             'campos_legales': None, 'snapshot': {}}
        row = sr._export_row(r)
        assert (row['baja_motivo'], row['baja_fecha']) == ('duplicado', 'T') and 'user-1' not in row.values()
        assert sr._export_row({**r, 'estado': 'vigente'})['baja_motivo'] is None

    ROW = {**dict.fromkeys(sr.EXPORT_COLUMNS), 'registro_id': 'urn:a', 'producto': '=HYPERLINK("x")',
           'dosis': 1.5, 'faltan': ['dosis', 'superficie_tratada_ha'], 'observaciones': '-nota', 'version': 2}

    @pytest.mark.parametrize('value,cell', [
        ('=1+1', "'=1+1"), ('+34', "'+34"), ('-x', "'-x"), ('@SUM', "'@SUM"), ('\tx', "'\tx"),
        ('texto', 'texto'), (1.5, '1.5'), (-2, '-2'), (None, ''), (['a', 'b'], 'a|b'),
        (['=HYPERLINK("x")', 'b'], "'=HYPERLINK(\"x\")|b"), (['@x'], "'@x"),
    ])
    def test_csv_cells_never_run_as_formulas(self, value, cell):
        assert sr.csv_cell(value) == cell

    def test_range_limits(self):
        from datetime import date
        with pytest.raises(sr.RecordError) as e:
            sr.export_register('acme', date(2026, 1, 1), date(2027, 1, 2))
        assert (e.value.status, e.value.code) == (413, 'export_range_too_large')
        with pytest.raises(sr.RecordError) as e:
            sr.export_register('acme', date(2026, 2, 1), date(2026, 1, 1))
        assert e.value.code == 'export_range_invalid'

    def test_export_row_lists_the_rules_that_failed(self):
        r = {'urn': 'urn:a', 'operation_urn': 'urn:op', 'version': 1, 'estado': 'vigente',
             'validacion_estado': 'no_valido', 'campos_legales': None, 'snapshot': {},
             'validacion_detalle': {'causa': None, 'motivos': [{'rule': 'dosis_legal', 'message': 'x'}], 'avisos': []}}
        assert sr._export_row(r)['validacion_motivos'] == ['dosis_legal']
        assert sr.csv_cell(sr._export_row(r)['validacion_motivos']) == 'dosis_legal'

    def test_export_row_shows_the_warnings_and_the_first_harvest_day(self):
        pending = {'rule': 'plazo_seguridad_pendiente', 'plazo_dias': 60, 'cosecha_no_antes_de': '2027-02-03'}
        r = {'urn': 'urn:a', 'operation_urn': 'urn:op', 'version': 1, 'estado': 'vigente',
             'validacion_estado': 'valido', 'campos_legales': None, 'snapshot': {},
             'validacion_detalle': {'causa': None, 'motivos': [], 'avisos': [pending, {'rule': 'aplicaciones'}]}}
        row = sr._export_row(r)
        assert (row['validacion_avisos'], row['cosecha_no_antes_de']) == (['plazo_seguridad_pendiente', 'aplicaciones'],
                                                                         '2027-02-03')
        r['validacion_detalle']['avisos'] = [{'rule': 'aplicaciones'}]  # control: no interval, no day
        assert sr._export_row(r)['cosecha_no_antes_de'] is None

    def test_export_row_without_legal_copy(self):
        r = {'urn': 'urn:a', 'operation_urn': 'urn:op', 'version': 1, 'estado': 'anulado',
             'validacion_estado': None, 'validacion_detalle': None, 'campos_legales': None,
             'snapshot': {'dt': {'type': 'Property', 'value': '2026-05-01'},
                          'subtype': {'type': 'Property', 'value': {'code': 'ES-1', 'name': 'P'}},
                          'hasAgriParcel': {'type': 'Relationship', 'object': 'urn:p'}}}
        row = sr._export_row(r)
        assert (row['copia_legal'], row['fecha'], row['numero_registro'], row['estado_registro'], row['parcela_id']) == \
               ('ausente', '2026-05-01', 'ES-1', 'anulado', 'urn:p')
        assert list(row) == list(sr.EXPORT_COLUMNS)

    def test_export_row_shows_the_enclosures(self):
        legal = {'version': 1, 'recintos_sigpac': ['a'], 'superficie_tratada_ha': 5.0, 'recintos_confirmado_en': 'T',
                 'recintos_parcela': [{'referencia': 'a', 'solape_ha': 1.0}, {'referencia': 'b', 'solape_ha': 2.0}]}
        r = {'urn': 'urn:a', 'operation_urn': 'urn:op', 'version': 1, 'estado': 'vigente',
             'validacion_estado': 'valido', 'validacion_detalle': None, 'campos_legales': legal, 'snapshot': {}}
        row = sr._export_row(r)
        assert (row['recintos_sigpac'], row['recintos_parcela'], row['recintos_confirmado_en']) == (['a'], ['a', 'b'], 'T')
        assert row['recintos_avisos'] == ['superficie_mayor_que_recintos']
        assert row['recintos_parcela_detalle'] == legal['recintos_parcela']
        assert 'recintos_parcela_detalle' not in sr.EXPORT_COLUMNS
        # A copy made before the enclosures were kept apart.
        old = sr._export_row({**r, 'campos_legales': {'version': 1, 'recintos_sigpac': 'no_disponible'}})
        assert (old['recintos_sigpac'], old['recintos_parcela'], old['recintos_avisos']) == ('no_disponible', None, None)

    def test_csv_route(self, client, monkeypatch):
        with patch('app.siex_records.export_register', return_value=[dict(self.ROW)]) as fn:
            r = client.get('/api/modules/cue/registro-fitosanitario/export?formato=csv&campana=2026',
                           headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 200 and r.mimetype == 'text/csv'
        assert [str(a) for a in fn.call_args[0]] == ['acme', '2026-01-01', '2026-12-31']
        lines = r.get_data(as_text=True).lstrip('﻿').split('\r\n')
        assert lines[0].split(';') == list(sr.EXPORT_COLUMNS)
        cells = dict(zip(sr.EXPORT_COLUMNS, next(__import__('csv').reader([lines[1]], delimiter=';'))))
        assert cells['producto'] == "'=HYPERLINK(\"x\")" and cells['observaciones'] == "'-nota"
        assert cells['faltan'] == 'dosis|superficie_tratada_ha' and cells['dosis'] == '1.5'

    @pytest.mark.parametrize('stored,shown', [('good', 'Buena'), ('fair', 'Regular'), ('poor', 'Mala'),
                                              ('Muy buena', 'Muy buena'), (None, '')])
    def test_the_csv_tells_the_efficacy_in_words_and_the_json_as_stored(self, client, monkeypatch, stored, shown):
        def get(fmt):
            with patch('app.siex_records.export_register', return_value=[dict(self.ROW, eficacia=stored)]):
                return client.get(f'/api/modules/cue/registro-fitosanitario/export?formato={fmt}&campana=2026',
                                  headers=user_headers(monkeypatch, tenant='acme'))
        line = get('csv').get_data(as_text=True).split('\r\n')[1]
        assert dict(zip(sr.EXPORT_COLUMNS, next(__import__('csv').reader([line], delimiter=';'))))['eficacia'] == shown
        assert get('json').get_json()['registros'][0]['eficacia'] == stored

    def test_json_route(self, client, monkeypatch):
        with patch('app.siex_records.export_register', return_value=[dict(self.ROW)]):
            r = client.get('/api/modules/cue/registro-fitosanitario/export?formato=json&desde=2026-01-01&hasta=2026-03-31',
                           headers=user_headers(monkeypatch, tenant='acme'))
        body = r.get_json()
        assert r.status_code == 200 and body['registros'][0]['producto'] == '=HYPERLINK("x")'

    @pytest.mark.parametrize('query', ['formato=pdf&campana=2026', 'formato=csv', 'campana=1999',
                                       'desde=2026-01-01&hasta=nope'])
    def test_bad_requests(self, client, monkeypatch, query):
        with patch('app.siex_records.export_register') as fn:
            r = client.get(f'/api/modules/cue/registro-fitosanitario/export?{query}',
                           headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 400 and not fn.called

    def test_range_too_large_is_413(self, client, monkeypatch):
        r = client.get('/api/modules/cue/registro-fitosanitario/export?desde=2025-01-01&hasta=2026-06-01',
                       headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 413 and r.get_json()['error'] == 'export_range_too_large'

    def test_export_is_not_internal(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        r = client.get('/api/modules/cue/registro-fitosanitario/export?campana=2026',
                       headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code == 403


class TestReviewFixes:
    @pytest.mark.parametrize('bad', ['NaN', 'nan', 'Infinity', '-inf', float('nan')])
    def test_non_finite_rate_is_rejected_before_any_write(self, bad):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(spraying_op(productRate=bad), 'AgriPhytosanitary')
        assert (e.value.status, e.value.code) == (422, 'rate_not_a_number')

    def test_the_rules_get_the_given_harvest_and_record_dates(self, monkeypatch):
        seen = []
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'valido', 'causa': None, 'motivos': [], 'avisos': []})
        from datetime import date as d
        sr.assess({'dia': '2026-05-01', 'numero_registro': 'ES-1'}, fecha_cosecha=d(2026, 6, 1),
                  fecha_registro=d(2026, 5, 3))
        assert (str(seen[0]['fecha_cosecha']), str(seen[0]['fecha_registro'])) == ('2026-06-01', '2026-05-03')

    def test_revalidate_keeps_the_record_date_for_the_registration_window(self, monkeypatch):
        import datetime
        legal = {'version': 1, 'dia': '2026-05-01', 'numero_registro': 'ES-1', 'dosis': 1.0, 'faltan': []}
        rows = [{'urn': 'urn:a', 'version': 1, 'validacion_estado': 'no_validado', 'campos_legales': legal,
                 'validacion_detalle': {'causa': 'catalogo_vacio'}, 'created_at': datetime.datetime(2026, 5, 2, 9)}]

        class Cur:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql, args=()): self.sql = sql
            def fetchall(self): return [] if 'cue_catalogo_carga' in self.sql else rows

        class Conn:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def cursor(self): return Cur()
            def close(self): pass
        seen = []
        monkeypatch.setattr(sr, '_conn', lambda: Conn())
        monkeypatch.setattr(sr, '_harvests_by_parcel', lambda tenant: {})
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'no_validado', 'causa': 'catalogo_vacio', 'motivos': [], 'avisos': []})
        sr.revalidate('acme')
        # Not today: a record made in time must not read as late on a later run.
        assert str(seen[0]['fecha_registro']) == '2026-05-02'

    def test_first_harvest_is_the_parcels_first_on_or_after_the_treatment_day(self):
        def harvest(parcel, ended):
            return {'operationType': 'harvesting', 'hasAgriParcel': parcel,
                    'endedAt': {'@type': 'DateTime', '@value': ended}}
        p1, p2 = 'urn:ngsi-ld:AgriParcel:acme:p-1', 'urn:ngsi-ld:AgriParcel:acme:p-2'
        harvests = {p1: [harvest(p1, '2026-04-30T10:00:00Z'), harvest(p1, '2026-07-01T10:00:00Z'),
                         harvest(p1, '2026-06-02T10:00:00Z')], p2: [harvest(p2, '2026-05-02T10:00:00Z')]}
        legal = {'dia': '2026-05-01', 'parcela_id': p1, 'zona_horaria': None}
        assert str(sr._first_harvest(harvests, legal)) == '2026-06-02'
        assert sr._first_harvest(harvests, dict(legal, dia='2026-07-02')) is None  # control

    def test_harvests_without_a_parcel_or_of_another_crop_are_not_used(self):
        def harvest(ended, crop=None):
            op = {'operationType': 'harvesting', 'endedAt': {'@type': 'DateTime', '@value': ended}}
            if crop:
                op['hasAgriCrop'] = {'type': 'Relationship', 'object': crop}
            return op
        p1, c1, c2 = 'urn:ngsi-ld:AgriParcel:acme:p-1', 'urn:ngsi-ld:AgriCrop:acme:c-1', 'urn:ngsi-ld:AgriCrop:acme:c-2'
        legal = {'dia': '2026-05-01', 'parcela_id': p1, 'zona_horaria': None, 'cultivo_ref': c1}
        # A treatment without a parcel never meets a harvest without one.
        assert sr._first_harvest({'': [harvest('2026-05-02T10:00:00Z')]}, dict(legal, parcela_id='')) is None
        # Another crop of the same parcel is not this crop's harvest.
        harvests = {p1: [harvest('2026-05-02T10:00:00Z', c2), harvest('2026-06-02T10:00:00Z', c1)]}
        assert str(sr._first_harvest(harvests, legal)) == '2026-06-02'
        # Control: a harvest that names no crop still counts.
        harvests[p1].append(harvest('2026-05-10T10:00:00Z'))
        assert str(sr._first_harvest(harvests, legal)) == '2026-05-10'

    def test_harvests_are_grouped_only_under_a_parcel(self, monkeypatch):
        ops = [{'operationType': 'harvesting'},
               {'operationType': 'harvesting', 'hasAgriParcel': {'type': 'Relationship', 'object': 'urn:p'}}]
        monkeypatch.setattr(sr, 'query_all', lambda *a, **k: ops)
        assert list(sr._harvests_by_parcel('acme')) == ['urn:p']

    def test_an_interval_in_text_is_pending_a_harvest_too(self):
        assert sr._pending_safety_interval({'avisos': [{'rule': 'plazo_seguridad_texto'}]})
        assert sr._pending_safety_interval({'avisos': [{'rule': 'plazo_seguridad_pendiente'}]})
        assert not sr._pending_safety_interval({'avisos': [{'rule': 'bbch'}]})  # control

    def test_the_rules_get_the_dose_unit(self, monkeypatch):
        seen = []
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: seen.append(kw) or {
            'estado': 'valido', 'causa': None, 'motivos': [], 'avisos': []})
        sr.assess({'dia': '2026-05-01', 'numero_registro': 'ES-1', 'dosis': 2.0, 'unidad_dosis': 'kg/ha',
                   'cultivo_eppo': 'TRZAX'})
        assert seen[0]['unidad_dosis'] == 'kg/ha'

    def test_revalidate_refreshes_a_stale_cause_with_the_same_state(self, monkeypatch):
        legal = {'version': 1, 'dia': '2026-05-01', 'numero_registro': 'ES-1', 'dosis': 1.0, 'faltan': []}
        rows = [{'urn': 'urn:a', 'version': 1, 'validacion_estado': 'no_validado',
                 'validacion_detalle': {'causa': 'catalogo_vacio', 'motivos': [], 'avisos': [],
                                        'version_catalogo': None},
                 'campos_legales': legal}]
        updates = []

        class Cur:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def execute(self, sql, args=()):
                if sql.startswith('UPDATE'):
                    updates.append(args)
                self.sql = sql
            def fetchall(self):
                if 'cue_catalogo_carga' in self.sql:
                    import datetime
                    return [{'f': datetime.date(2026, 12, 1)}]
                return rows

        class Conn:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def cursor(self): return Cur()
            def close(self): pass
        monkeypatch.setattr(sr, '_conn', lambda: Conn())
        monkeypatch.setattr(sr, '_harvests_by_parcel', lambda tenant: {})
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: {
            'estado': 'no_validado', 'causa': 'sin_cultivo', 'motivos': [], 'avisos': []})
        _, out = sr.revalidate('acme')
        assert out['cambiados'] == [{'id': 'urn:a', 'antes': 'no_validado', 'despues': 'no_validado'}]
        assert updates and updates[0][1].adapted['causa'] == 'sin_cultivo'
        # Negative control: the same verdict and cause is left alone.
        rows[0]['validacion_detalle']['causa'] = 'sin_cultivo'
        updates.clear()
        _, out = sr.revalidate('acme')
        assert out['cambiados'] == [] and out['sin_cambio'] == 1 and not updates
        # The pests the form may offer are not part of the judgement: listing them changes nothing stored.
        monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: {
            'estado': 'no_validado', 'causa': 'sin_cultivo', 'motivos': [],
            'avisos': [{'rule': 'plagas_cultivo', 'valores': ['Caracoles'], 'message': 'x'}]})
        _, out = sr.revalidate('acme')
        assert out['cambiados'] == [] and out['sin_cambio'] == 1 and not updates

    def test_the_stored_verdict_leaves_out_the_pests_offered_to_the_form(self):
        verdict = {'estado': 'no_validado', 'causa': 'sin_plaga', 'motivos': [], 'version_catalogo': 'v',
                   'avisos': [{'rule': 'dosis_maxima_cultivo', 'valores': ['2 l/ha']},
                              {'rule': 'plagas_cultivo', 'valores': ['Caracoles']}]}
        detail = sr._verdict_columns(verdict)[1].adapted
        assert detail['avisos'] == [{'rule': 'dosis_maxima_cultivo', 'valores': ['2 l/ha']}]
        assert detail['causa'] == 'sin_plaga' and detail['version_catalogo'] == 'v'
        assert verdict['avisos'][1]['rule'] == 'plagas_cultivo'  # the caller's verdict is not mutated


class _LedgerCur:
    def __init__(self, row):
        self.row, self.sql = row, []

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def execute(self, sql, args=()):
        self.sql.append((sql, args))

    def fetchone(self):
        return {'version': self.row['version'] + 1} if 'RETURNING' in self.sql[-1][0] else self.row

    def updates(self):
        return [a for s, a in self.sql if s.startswith('UPDATE')]


class TestTreatedEnclosures:
    @pytest.fixture
    def ledger(self, monkeypatch):
        def make(**legal):
            row = {'urn': 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1', 'estado': 'vigente', 'version': 3,
                   'aplicador_id': 1, 'snapshot': {}, 'validacion_estado': 'valido', 'campos_legales': {
                       'version': 3, 'numero_registro': 'ES-1', 'dosis': 1.0, 'unidad_dosis': 'L/ha',
                       'superficie_tratada_ha': 1.0, 'cultivo_eppo': 'TRZAX', 'aplicador': {'id': 1}, 'equipo_roma': 'R',
                       'recintos_parcela': [{'referencia': 'a'}, {'referencia': 'b'}],
                       'recintos_sigpac': 'sin_indicar', 'recintos_confirmado_en': None,
                       'faltan': ['recintos_tratados'], **legal}}
            cur = _LedgerCur(row)

            class Conn:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def cursor(self): return cur
                def close(self): pass
            monkeypatch.setattr(sr, '_conn', Conn)
            monkeypatch.setattr(sr, '_locking_submission', lambda c, urn: None)
            return cur
        return make

    def test_confirming_them_makes_a_new_version(self, ledger):
        cur = ledger()
        status, body = sr.complete_enclosures('acme', 'op-1', {'recintos': ['b', 'a', 'b']})
        assert status == 200 and body['version'] == 4 and body['faltan'] == []
        saved = cur.updates()[0][0].adapted
        assert saved['recintos_sigpac'] == ['a', 'b'] and saved['recintos_confirmado_en'] and saved['version'] == 4
        assert any('cue_registro_siex_version' in s and 'complecion' in a for s, a in cur.sql)

    def test_the_other_missing_field_stays(self, ledger):
        ledger(cultivo_eppo=None)
        _, body = sr.complete_enclosures('acme', 'op-1', {'recintos': ['a']})
        assert body['faltan'] == ['cultivo_o_situacion']
        ledger(cultivo_eppo=None, faltan=['cultivo_o_situacion', 'recintos_tratados'])
        _, body = sr.complete_land_situation('acme', 'op-1', {'situacion_tierra': 'barbecho'})
        assert body['faltan'] == ['recintos_tratados']

    def test_the_same_selection_again_changes_nothing(self, ledger):
        cur = ledger(recintos_sigpac=['a'], recintos_confirmado_en='T', faltan=[])
        status, body = sr.complete_enclosures('acme', 'op-1', {'recintos': ['a']})
        assert status == 200 and body['version'] == 3 and cur.updates() == []

    def test_another_selection_replaces_it(self, ledger):
        cur = ledger(recintos_sigpac=['a'], recintos_confirmado_en='T', faltan=[])
        sr.complete_enclosures('acme', 'op-1', {'recintos': ['b']})
        assert cur.updates()[0][0].adapted['recintos_sigpac'] == ['b']

    @pytest.mark.parametrize('raw', [None, [], 'a', [1], {}])
    def test_refuses_what_is_not_a_selection(self, ledger, raw):
        cur = ledger()
        with pytest.raises(sr.RecordError) as e:
            sr.complete_enclosures('acme', 'op-1', {'recintos': raw})
        assert (e.value.status, e.value.code) == (400, 'recintos_invalid') and cur.sql == []

    @pytest.mark.parametrize('legal,refs,code', [
        ({}, ['z'], (422, 'recintos_invalid')),
        ({'recintos_parcela': [{'referencia': 'a'}]}, ['a'], (409, 'enclosures_not_needed')),
        ({'recintos_parcela': None}, ['a'], (409, 'enclosures_not_needed')),
        ({'version': 2}, ['a'], (409, 'legal_copy_stale')),
    ])
    def test_refusals(self, ledger, legal, refs, code):
        cur = ledger(**legal)
        with pytest.raises(sr.RecordError) as e:
            sr.complete_enclosures('acme', 'op-1', {'recintos': refs})
        assert (e.value.status, e.value.code) == code and cur.updates() == []

    def test_a_record_held_by_a_submission_is_frozen(self, ledger, monkeypatch):
        cur = ledger()
        monkeypatch.setattr(sr, '_locking_submission', lambda c, urn: 'firmado')
        with pytest.raises(sr.RecordError) as e:
            sr.complete_enclosures('acme', 'op-1', {'recintos': ['a']})
        assert e.value.code == 'record_in_submission' and cur.updates() == []

    def test_routes(self, client, monkeypatch):
        h = user_headers(monkeypatch, tenant='acme')
        url = '/api/modules/cue/tratamientos/op-1/campos-legales'
        with patch('app.siex_records.complete_enclosures', return_value=(200, {'id': 'x'})) as fn:
            assert client.post(url, json={'recintos': ['a']}, headers=h).status_code == 200
            fn.assert_called_once_with('acme', 'op-1', {'recintos': ['a']})
            assert client.post(url, json={'recintos': ['a'], 'situacion_tierra': 'x'}, headers=h).status_code == 400
        with patch('app.siex_records.last_enclosures', return_value=['a']) as fn:
            r = client.get('/api/modules/cue/registro-fitosanitario/recintos?parcela=urn:p', headers=h)
            assert r.get_json()['recintos'] == ['a']
            fn.assert_called_once_with('acme', 'urn:p')
        assert client.get('/api/modules/cue/registro-fitosanitario/recintos', headers=h).status_code == 400
        assert client.get('/api/modules/cue/registro-fitosanitario/recintos?parcela=urn:p').status_code == 401


class TestUnregistered:
    from datetime import date as _d
    RANGE = (_d(2026, 1, 1), _d(2026, 12, 31))

    @pytest.fixture
    def broker(self, monkeypatch):
        def make(*ops, recorded=()):
            def query(etype, tenant, params=None):
                assert tenant == 'acme'
                if etype == 'AgriParcel':
                    return [{'id': 'urn:ngsi-ld:AgriParcel:acme:p-1', 'name': 'Parcela A'}]
                return list(ops)
            monkeypatch.setattr(sr, 'query_all', query)
            monkeypatch.setattr(sr, '_fetch_record_states',
                                lambda t, e, urns: {u: s for u, s in dict(recorded).items() if u in urns})
            return sr.unregistered('acme', *self.RANGE)
        return make

    def test_a_completed_one_never_recorded_is_listed(self, broker):
        got = broker(spraying_op())
        assert got['sin_registrar'] == [{'operacion_id': OP, 'fecha': '2026-05-01', 'estado': 'completed',
                                         'parcela_id': 'urn:ngsi-ld:AgriParcel:acme:p-1', 'parcela_nombre': 'Parcela A',
                                         'producto': 'Producto A', 'tipo': 'tratamiento', 'siembra_id': None}]
        assert got['sin_completar'] == []

    @pytest.mark.parametrize('estado', ['vigente', 'anulado'])
    def test_a_recorded_one_is_not_not_even_withdrawn(self, broker, estado):
        assert broker(spraying_op(), recorded={OP: estado}) == {'sin_registrar': [], 'sin_completar': []}

    @pytest.mark.parametrize('status', ['ended', 'finished', 'needs_review', 'some_new_one'])
    def test_one_finished_without_completing_is_apart(self, broker, status):
        got = broker(spraying_op(status=status, endedAt=None, startedAt=None,
                                 endDate={'@type': 'DateTime', '@value': '2026-06-02T10:00:00Z'}))
        assert got['sin_registrar'] == []
        assert [(r['estado'], r['fecha']) for r in got['sin_completar']] == [(status, '2026-06-02')]

    @pytest.mark.parametrize('over', [{'status': s} for s in
                                      ('planned', 'issued', 'incomplete', 'in_progress', 'paused', 'cancelled', None)]
                             + [{'isTemplate': True}])
    def test_the_rest_are_not_listed(self, broker, over):
        assert broker(spraying_op(**over)) == {'sin_registrar': [], 'sin_completar': []}

    def test_only_those_of_the_period_and_those_without_a_day(self, broker):
        other = dict(spraying_op(), id=OP + 'b', endedAt='2025-12-31T10:00:00Z')
        dayless = dict(spraying_op(), id=OP + 'c', endedAt=None, startedAt=None)
        assert [(r['operacion_id'], r['fecha']) for r in broker(other, dayless)['sin_registrar']] == [(OP + 'c', None)]

    def test_a_read_error_is_never_an_empty_list(self, monkeypatch):
        def fail(*a, **k):
            raise sr.OrionReadError('AgriParcelOperation', 502, {})
        monkeypatch.setattr(sr, 'query_all', fail)
        with pytest.raises(sr.OrionReadError):
            sr.unregistered('acme', *self.RANGE)


class TestCorrection:
    @pytest.mark.parametrize('motivo', [None, '', 'x' * 301])
    def test_a_reason_that_is_given_must_be_one(self, motivo):
        with pytest.raises(sr.RecordError) as e:  # before any read
            sr.register('acme', 'AgriPhytosanitary', {'operation_id': OP, 'reemplazar': True, 'motivo': motivo}, 'u')
        assert e.value.code == 'motivo_invalid'

    def test_who_corrects_is_the_caller_unless_field_operations_names_them(self, client, monkeypatch):
        url, body = '/api/modules/cue/tratamientos', {'operation_id': OP, 'usuario': 'somebody-else'}
        with patch('app.siex_records.register', return_value=(200, {})) as reg:
            client.post(url, json=body, headers=user_headers(monkeypatch, tenant='acme', roles=['TechnicalConsultant']))
            assert reg.call_args[0][3] == 'user-1'
            monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
            client.post(url, json=body, headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
            assert reg.call_args[0][3] == 'somebody-else'

    ROW = {'version': 2, 'aplicador_id': 7, 'snapshot': {'dose': {'value': '1'}}, 'campos_legales': {'version': 2, 'dosis': 1.0}}

    @pytest.mark.parametrize('over,same', [
        ({}, True), ({'attrs': {'dose': {'value': '2'}}}, False), ({'legal': {'version': 3, 'dosis': 2.0}}, False),
        ({'aplicador_id': 8}, False), ({'row': {'campos_legales': None}}, False),
        ({'row': {'campos_legales': {'version': 1, 'dosis': 1.0}}}, False),
    ])
    def test_only_an_identical_rebuild_is_unchanged(self, over, same):
        row = {**self.ROW, **over.get('row', {})}
        assert sr._unchanged(row, over.get('attrs', {'dose': {'value': '1'}}), over.get('legal', {'version': 3, 'dosis': 1.0}),
                             over.get('aplicador_id', 7)) is same

    def test_a_field_added_later_and_left_empty_is_no_change(self):
        held = {**self.ROW, 'campos_legales': {'version': 2, 'dosis': 1.0, 'aplicador': {'id': 1}}}
        same = {'version': 3, 'dosis': 1.0, 'cultivo_variedad': None, 'aplicador': {'id': 1, 'nif': None}}
        attrs = {'dose': {'value': '1'}}
        assert sr._unchanged(held, attrs, same, 7) is True
        assert sr._unchanged(held, attrs, {**same, 'cultivo_variedad': 'V'}, 7) is False
        assert sr._unchanged(held, attrs, {**same, 'aplicador': {'id': 1, 'nif': 'X'}}, 7) is False


class TestRestOfTheRegister:
    @pytest.mark.parametrize('dose,unit,area,expected', [
        (1.5, 'L/ha', 2, (3.0, 'L')), (250, 'mL/ha', 4, (1.0, 'L')), (0.1, 'kg/ha', 3, (0.3, 'kg')), (500, 'g/ha', 3, (1.5, 'kg')),
        (1, 'L/hl', 2, (None, None)), (1, None, 2, (None, None)), (None, 'L/ha', 2, (None, None)), (1, 'L/ha', None, (None, None)),
    ])
    def test_the_total_is_never_guessed(self, dose, unit, area, expected):
        assert sr.total_used({'dosis': dose, 'unidad_dosis': unit, 'superficie_tratada_ha': area}) == expected

    @pytest.mark.parametrize('dose,unit,fields,expected', [
        (0.5, 'L/m3', {'volumen_m3': 800}, (400.0, 'L')), (0.02, 'kg/m2', {'superficie_m2': 1200}, (24.0, 'kg')),
        (0.002, 'L/kg', {'cantidad_tratada': 3, 'unidad_cantidad': 't'}, (6.0, 'L')),
        (0.002, 'kg/kg', {'cantidad_tratada': 500, 'unidad_cantidad': 'kg'}, (1.0, 'kg')),
        (2, 'L/t', {'cantidad_tratada': 500, 'unidad_cantidad': 'kg'}, (1.0, 'L')),
        (2, 'kg/t', {'cantidad_tratada': 3, 'unidad_cantidad': 't'}, (6.0, 'kg')),
        (0.1, 'L/1000 seeds', {'cantidad_tratada': 50000, 'unidad_cantidad': 'semillas'}, (5.0, 'L')),
        # What does not multiply has no total, never a zero nor a guess.
        (2, 'L/t', {'cantidad_tratada': 50000, 'unidad_cantidad': 'semillas'}, (None, None)),
        (0.1, 'kg/1000 seeds', {'cantidad_tratada': 3, 'unidad_cantidad': 't'}, (None, None)),
        (0.5, 'L/m3', {'superficie_m2': 800}, (None, None)), (2, 'L/t', {'unidad_cantidad': 't'}, (None, None)),
        (2, 'mL/t', {'cantidad_tratada': 3, 'unidad_cantidad': 't'}, (None, None)),
        (2, 'g/m3', {'volumen_m3': 800}, (None, None)), (2, 'mL/m2', {'superficie_m2': 8}, (None, None)),
        (2, 'L/ha', {'volumen_m3': 800, 'superficie_tratada_ha': 1}, (None, None)),
    ])
    def test_the_total_of_seed_and_spaces_is_never_guessed(self, dose, unit, fields, expected):
        assert sr.total_used({'tipo': 'espacio_cerrado', 'dosis': dose, 'unidad_dosis': unit, **fields}) == expected

    def test_every_unit_the_direct_form_takes_has_a_total_with_some_quantity(self):
        from app import direct_records as dr
        assert {u.lower() for u in dr.SEED_UNITS + dr.SPACE_UNITS_VOLUME + dr.SPACE_UNITS_SURFACE} == set(sr._DIRECT_TOTALS)

    def test_the_export_carries_it(self):
        legal = {'version': 1, 'cultivo_variedad': 'V', 'dosis': 2.0, 'unidad_dosis': 'kg/ha', 'superficie_tratada_ha': 3.0,
                 'aplicador': {'nombre': 'A', 'nif': 'N1'}, 'asesor': {'nombre': 'B', 'nif': 'N2', 'numero_carne_ropo': 'R'},
                 'asesor_validado_el': '2026-05-02'}
        row = sr._export_row({'urn': 'u', 'operation_urn': 'o', 'version': 1, 'estado': 'vigente', 'validacion_estado': None,
                              'validacion_detalle': None, 'campos_legales': legal, 'snapshot': {}})
        assert {k: row[k] for k in ('cultivo_variedad', 'cantidad_total', 'cantidad_total_unidad', 'aplicador_nif',
                                    'asesor_nombre', 'asesor_nif', 'asesor_carne_ropo', 'asesor_validado_el')} == {
            'cultivo_variedad': 'V', 'cantidad_total': 6.0, 'cantidad_total_unidad': 'kg', 'aplicador_nif': 'N1',
            'asesor_nombre': 'B', 'asesor_nif': 'N2', 'asesor_carne_ropo': 'R', 'asesor_validado_el': '2026-05-02'}

    def test_the_record_in_the_broker_names_nobody(self):
        attrs = sr.build_phytosanitary_attrs({'efficacy': {'value': 'good'}, 'notes': {'value': 'n'}},
                                             {'asesor': {'nif': 'N2'}, 'aplicador': {'nif': 'N1'}})
        assert 'N1' not in str(attrs) and 'N2' not in str(attrs)
        assert attrs['efficacy'] == {'type': 'Property', 'value': {'name': 'good'}} and attrs['detail']['value'] == 'n'

    @pytest.mark.parametrize('body,code', [
        ({'asesor_id': 'x', 'asesor_validado_el': '2026-05-01'}, 'asesor_invalid'),
        ({'asesor_id': True, 'asesor_validado_el': '2026-05-01'}, 'asesor_invalid'),
        ({'asesor_id': 1}, 'asesor_fecha_invalid'), ({'asesor_id': 1, 'asesor_validado_el': '1/5/2026'}, 'asesor_fecha_invalid'),
        ({'asesor_id': 1, 'asesor_validado_el': '2999-01-01'}, 'asesor_fecha_invalid')])
    def test_an_adviser_that_is_not_one_is_refused(self, body, code):
        with pytest.raises(sr.RecordError) as e:
            sr.complete_adviser('acme', 'op1', body, 'user-1')
        assert (e.value.status, e.value.code) == (400, code)


class TestAssessmentAndAdviserRoutes:
    ADVISER = '/api/modules/cue/tratamientos/op-1/campos-legales'
    BODY = {'asesor_id': 1, 'asesor_validado_el': '2026-05-01'}

    @pytest.mark.parametrize('roles,allowed', [
        (['Farmer'], False), (['GestorCUE'], False), (['TechnicalConsultant'], True), (['TenantAdmin'], True),
        (['PlatformAdmin'], True)])
    def test_only_a_record_manager_names_the_adviser(self, client, monkeypatch, roles, allowed):
        with patch('app.siex_records.complete_adviser', return_value=(200, {'id': 'x'})) as mock:
            r = client.post(self.ADVISER, json=self.BODY, headers=user_headers(monkeypatch, tenant='acme', roles=roles))
        assert r.status_code == (200 if allowed else 403)
        assert mock.called is allowed
        if allowed:
            mock.assert_called_once_with('acme', 'op-1', self.BODY, 'user-1')
        else:
            assert r.get_json() == {'error': 'record_manager_required'}

    def test_a_gestor_cannot_name_it_in_another_tenant(self, client, monkeypatch):
        with patch('app.siex_records.complete_adviser') as mock, \
             patch('app.auth_middleware._validate_gestor_access', return_value=True):
            r = client.post(self.ADVISER + '?gestor_tenant=tenant-b', json=self.BODY,
                            headers=user_headers(monkeypatch, tenant='acme', roles=['GestorCUE', 'TenantAdmin']))
        assert r.status_code == 403
        mock.assert_not_called()

    def test_the_land_situation_stays_open_to_any_user(self, client, monkeypatch):
        with patch('app.siex_records.complete_land_situation', return_value=(200, {'id': 'x'})):
            r = client.post(self.ADVISER, json={'situacion_tierra': 'barbecho'},
                            headers=user_headers(monkeypatch, tenant='acme', roles=['Farmer']))
        assert r.status_code == 200

    def test_field_operations_assesses_for_the_user_it_names_and_a_user_for_themselves(self, client, monkeypatch):
        body = {'operation_id': 'urn:op', 'usuario': 'user-9'}
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.update_assessment', return_value=(200, {'id': 'x'})) as mock:
            r = client.post('/api/modules/cue/tratamientos/valoracion', json=body,
                            headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
            assert r.status_code == 200
            mock.assert_called_once_with('acme', 'urn:op', 'user-9')
            client.post('/api/modules/cue/tratamientos/valoracion', json=body,
                        headers=user_headers(monkeypatch, tenant='acme', roles=['Farmer']))
            assert mock.call_args.args == ('acme', 'urn:op', 'user-1')

    def test_without_credentials_nothing_is_assessed(self, client):
        with patch('app.siex_records.update_assessment') as mock:
            assert client.post('/api/modules/cue/tratamientos/valoracion', json={'operation_id': 'x'}).status_code == 401
        mock.assert_not_called()


INTERNAL = {'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'}


class TestSeedUseCorrectionRoutes:
    """Field operations corrects the treated seed of a sowing: it may withdraw a USE (never another record) and
    revive one, naming the user it acts for. Everything else stays with the record managers."""

    def test_internal_withdrawal_is_limited_to_uses_and_names_the_user(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.withdraw', return_value=(200, {'estado': 'anulado'})) as wd:
            r = client.post('/api/modules/cue/tratamientos/op-1/baja', json={'motivo': 'lote mal', 'usuario': 'u-7'},
                            headers=INTERNAL)
        assert r.status_code == 200
        assert wd.call_args.args == ('acme', 'AgriPhytosanitary', 'op-1', 'lote mal', 'u-7')
        assert wd.call_args.kwargs == {'seed_use_only': True}

    def test_internal_withdrawal_needs_the_user(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.withdraw') as wd:
            r = client.post('/api/modules/cue/tratamientos/op-1/baja', json={'motivo': 'lote mal'}, headers=INTERNAL)
        assert r.status_code == 400 and r.get_json() == {'error': 'usuario_required'}
        wd.assert_not_called()

    @pytest.mark.parametrize('method,path', [
        ('post', '/api/modules/cue/tratamientos/op-1/restore'),
        ('delete', '/api/modules/cue/tratamientos/op-1'),
        ('post', '/api/modules/cue/fertilizaciones/op-1/baja'),
        ('post', '/api/modules/cue/tratamientos/op-1/baja/x'),
    ])
    def test_internal_secret_cannot_restore_or_withdraw_anything_else(self, client, monkeypatch, method, path):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.withdraw') as wd, patch('app.siex_records.restore') as rs:
            r = getattr(client, method)(path, json={'motivo': 'm', 'usuario': 'u-7'}, headers=INTERNAL)
        assert r.status_code in (403, 404, 405)
        wd.assert_not_called()
        rs.assert_not_called()

    def test_a_record_manager_withdraws_any_record(self, client, monkeypatch):
        with patch('app.siex_records.withdraw', return_value=(200, {})) as wd:
            r = client.post('/api/modules/cue/tratamientos/op-1/baja', json={'motivo': 'm', 'usuario': 'someone'},
                            headers=user_headers(monkeypatch, tenant='acme', roles=['TenantAdmin'], sub='admin-1'))
        assert r.status_code == 200
        assert wd.call_args.args[4] == 'admin-1'  # a user's own call is theirs, whatever the body says
        assert wd.call_args.kwargs == {}  # every record, as before

    def test_a_farmer_still_cannot_withdraw(self, client, monkeypatch):
        with patch('app.siex_records.withdraw') as wd:
            r = client.post('/api/modules/cue/tratamientos/op-1/baja', json={'motivo': 'm'},
                            headers=user_headers(monkeypatch, tenant='acme'))
        assert r.status_code == 403
        wd.assert_not_called()

    @pytest.mark.parametrize('roles,internal,revive', [
        (None, True, True), (['TenantAdmin'], False, True), (['Farmer'], False, None)])
    def test_who_may_revive_a_withdrawn_use(self, client, monkeypatch, roles, internal, revive):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        headers = INTERNAL if internal else user_headers(monkeypatch, tenant='acme', roles=roles)
        with patch('app.siex_records.register', return_value=(200, {'id': 'x'})) as reg:
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP, 'reemplazar': True,
                                                                   'motivo': 'm', 'usuario': 'u-7'}, headers=headers)
        if revive is None:  # a farmer does not register at all in cue (PND-732), let alone revive
            assert r.status_code == 403 and not reg.called
            return
        assert r.status_code == 200
        assert reg.call_args.kwargs == {'revive': revive}


    def test_an_internal_correction_names_the_user(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records.register') as reg:
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP, 'reemplazar': True,
                                                                   'motivo': 'm'}, headers=INTERNAL)
        assert r.status_code == 400 and r.get_json() == {'error': 'usuario_required'}
        reg.assert_not_called()
        # Negative control: a first registration by field operations needs no user (as before).
        with patch('app.siex_records.register', return_value=(201, {'id': 'x'})) as reg:
            r = client.post('/api/modules/cue/tratamientos', json={'operation_id': OP}, headers=INTERNAL)
        assert r.status_code == 201
