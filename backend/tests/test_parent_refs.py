"""A child is written under its parent only if that parent exists, is of the session's organisation and is active.

Enclosures under a crop declaration, declarations under a parcel, parcels under a farm, and the copy of a
declaration. A broker that gives no answer is 503 ``broker_unavailable``, never "not found". An edit checks
the parent only when it changes. Against tests/fake_broker.py (one store per tenant header, key-values reads).
"""
from urllib.parse import quote

import pytest

from app import cue_api
from app.cue_api import app
from tests import fake_broker
from tests.auth_helpers import user_headers

API = '/api/modules/cue'
POLYGON = {"type": "Polygon", "coordinates": [[[-1.6, 42.8], [-1.59, 42.8], [-1.59, 42.81], [-1.6, 42.8]]]}
DECL = 'urn:ngsi-ld:AgriCropDeclaration:acme:d1'
GONE = 'urn:ngsi-ld:AgriCropDeclaration:acme:d-gone'
PARCEL = 'urn:ngsi-ld:AgriParcel:0b7e6f1c-2d3a-4c5b-9e8f-1a2b3c4d5e6f'   # platform shape: no isActive, no tenantId
OLD_PARCEL = 'urn:ngsi-ld:AgriParcel:acme:p-gone'
FARM = 'urn:ngsi-ld:AgriFarm:current:1767225600000'
OLD_FARM = 'urn:ngsi-ld:AgriFarm:acme:f-gone'
ENCL = 'urn:ngsi-ld:SigpacEnclosure:acme:e1'


def _prop(v):
    return {'type': 'Property', 'value': v}


def _rel(o):
    return {'type': 'Relationship', 'object': o}


def _decl(uri, active=True, parcel=PARCEL, tenant='acme'):
    return {'id': uri, 'type': 'AgriCropDeclaration', 'campaignYear': _prop(2027), 'declaredCrop': _prop('trigo'),
            'tenantId': _prop(tenant), 'isActive': _prop(active), 'hasAgriParcel': _rel(parcel)}


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


@pytest.fixture
def broker(monkeypatch):
    b = fake_broker.install(monkeypatch)
    b.put('acme', {'id': PARCEL, 'type': 'AgriParcel', 'name': _prop('Finca Norte')})
    b.put('acme', {'id': OLD_PARCEL, 'type': 'AgriParcel', 'isActive': _prop(False), 'tenantId': _prop('acme')})
    b.put('acme', {'id': FARM, 'type': 'AgriFarm', 'name': _prop('Demo Coop')})
    b.put('acme', {'id': OLD_FARM, 'type': 'AgriFarm', 'isActive': _prop(False)})
    b.put('acme', _decl(DECL))
    b.put('acme', _decl(GONE, active=False))
    return b


@pytest.fixture
def h(monkeypatch):
    return user_headers(monkeypatch, 'acme')


def p(uri):
    return quote(uri, safe='')


def _writes(broker):
    return [w for w in broker.writes if w[0] != 'GET']


def _enclosure(client, h, decl):
    return client.post(f'{API}/recintos', json={'referencia_sigpac': '31:1:0:0:1:2:1', 'geometria': POLYGON,
                                                'declaracion_id': decl}, headers=h)


def _broker_silent(monkeypatch):
    """The broker gives no answer: every read fails at the connection."""
    import requests

    from app import orion_client

    def down(*a, **k):
        raise requests.ConnectionError('refused')
    monkeypatch.setattr(orion_client.requests, 'get', down)


# -- one enclosure -------------------------------------------------------------------------------------------------

def test_an_enclosure_is_saved_under_an_active_declaration(client, broker, h):
    r = _enclosure(client, h, DECL)
    assert r.status_code == 201, r.get_json()
    [e] = [e for e in broker.store('acme').values() if e['type'] == 'SigpacEnclosure']
    assert e['hasAgriCropDeclaration'] == _rel(DECL)


def test_the_short_id_of_the_declaration_is_read_too(client, broker, h):
    assert _enclosure(client, h, 'd1').status_code == 201
    r = _enclosure(client, h, 'nope')
    assert r.status_code == 404 and r.get_json() == {'error': 'declaration_not_found'}


@pytest.mark.parametrize('decl, status, code', [
    ('urn:ngsi-ld:AgriCropDeclaration:acme:nope', 404, 'declaration_not_found'),
    (GONE, 409, 'declaration_inactive'),
    ('urn:ngsi-ld:AgriParcel:acme:x', 400, 'wrong_entity_type'),
    ('bad id!', 400, 'invalid_reference'),
])
def test_an_enclosure_under_a_missing_withdrawn_or_wrong_declaration_is_not_written(client, broker, h, decl, status,
                                                                                    code):
    r = _enclosure(client, h, decl)
    assert r.status_code == status and r.get_json() == {'error': code}
    assert not _writes(broker)


def test_another_organisations_declaration_is_not_found(client, broker, h):
    other = 'urn:ngsi-ld:AgriCropDeclaration:tenant-b:d9'
    broker.put('tenant-b', _decl(other, tenant='tenant-b'))
    r = _enclosure(client, h, other)
    assert r.status_code == 404 and r.get_json() == {'error': 'declaration_not_found'}
    # Even where the store would show it, a tenantId naming another organisation reads as not found.
    broker.put('acme', _decl('urn:ngsi-ld:AgriCropDeclaration:acme:d-b', tenant='tenant-b'))
    r = _enclosure(client, h, 'urn:ngsi-ld:AgriCropDeclaration:acme:d-b')
    assert r.status_code == 404 and r.get_json() == {'error': 'declaration_not_found'}
    assert not _writes(broker)


def test_a_broker_without_an_answer_is_unavailable_never_not_found(client, broker, h, monkeypatch):
    _broker_silent(monkeypatch)
    r = _enclosure(client, h, DECL)
    assert r.status_code == 503 and r.get_json() == {'error': 'broker_unavailable'}
    assert not _writes(broker)


def test_a_broker_error_on_the_parent_is_unavailable(client, broker, h):
    broker.fail[('GET', '')] = 500
    r = _enclosure(client, h, DECL)
    assert r.status_code == 503 and r.get_json() == {'error': 'broker_unavailable'}
    assert not _writes(broker)


@pytest.mark.parametrize('flag', [False, {'type': 'Property', 'value': False}])
def test_withdrawn_reads_the_same_in_either_shape(monkeypatch, flag):
    monkeypatch.setattr(cue_api, 'read_ref', lambda *a: (200, {'id': DECL, 'isActive': flag}))
    with pytest.raises(cue_api.InputError) as e:
        cue_api._linked('AgriCropDeclaration', 'acme', DECL, 'declaration_not_found')
    assert (e.value.code, e.value.status) == ('declaration_inactive', 409)


@pytest.mark.parametrize('owner', ['tenant-b', {'type': 'Property', 'value': 'tenant-b'}])
def test_another_organisation_reads_the_same_in_either_shape(monkeypatch, owner):
    monkeypatch.setattr(cue_api, 'read_ref', lambda *a: (200, {'id': DECL, 'tenantId': owner}))
    with pytest.raises(cue_api.InputError) as e:
        cue_api._linked('AgriCropDeclaration', 'acme', DECL, 'declaration_not_found')
    assert (e.value.code, e.value.status) == ('declaration_not_found', 404)


# -- platform parents: no isActive, no tenantId --------------------------------------------------------------------

def test_a_platform_parcel_without_isactive_or_tenantid_is_a_valid_parent(client, broker, h):
    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': PARCEL},
                    headers=h)
    assert r.status_code == 201, r.get_json()
    assert client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': FARM}, headers=h).status_code == 200


def test_a_withdrawn_parcel_or_farm_is_not_a_parent(client, broker, h):
    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': OLD_PARCEL},
                    headers=h)
    assert r.status_code == 409 and r.get_json() == {'error': 'parcel_inactive'}
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': OLD_FARM}, headers=h)
    assert r.status_code == 409 and r.get_json() == {'error': 'farm_inactive'}
    assert not _writes(broker)


# -- edits: the parent is checked only when it changes -------------------------------------------------------------

@pytest.fixture
def under_gone(broker):
    broker.put('acme', {'id': ENCL, 'type': 'SigpacEnclosure', 'sigpacReference': _prop('31:1'),
                        'location': {'type': 'GeoProperty', 'value': POLYGON}, 'isActive': _prop(True),
                        'hasAgriCropDeclaration': _rel(GONE)})
    return broker


@pytest.mark.parametrize('body', [{'superficie_admisible_ha': 2.5},
                                  {'superficie_admisible_ha': 2.5, 'declaracion_id': GONE},
                                  {'declaracion_id': 'd-gone'}])
def test_an_edit_that_keeps_a_withdrawn_parent_is_not_blocked(client, under_gone, h, body):
    r = client.put(f'{API}/recintos/e1', json=body, headers=h)
    assert r.status_code == 200, r.get_json()


@pytest.mark.parametrize('decl, status, code', [(GONE.replace('d-gone', 'nope'), 404, 'declaration_not_found')])
def test_an_edit_that_moves_to_a_missing_parent_is_refused(client, under_gone, h, decl, status, code):
    r = client.put(f'{API}/recintos/e1', json={'declaracion_id': decl}, headers=h)
    assert r.status_code == status and r.get_json() == {'error': code}
    assert not _writes(under_gone)


def test_an_edit_that_moves_to_another_withdrawn_parent_is_refused(client, under_gone, h):
    under_gone.put('acme', _decl('urn:ngsi-ld:AgriCropDeclaration:acme:d-gone2', active=False))
    r = client.put(f'{API}/recintos/e1', json={'declaracion_id': 'd-gone2'}, headers=h)
    assert r.status_code == 409 and r.get_json() == {'error': 'declaration_inactive'}
    r = client.put(f'{API}/recintos/e1', json={'declaracion_id': 'd1'}, headers=h)
    assert r.status_code == 200 and under_gone.entity('acme', ENCL)['hasAgriCropDeclaration'] == _rel(DECL)


def test_an_enclosure_without_a_declaration_gets_one_by_its_full_urn(client, broker, h):
    broker.put('acme', {'id': ENCL, 'type': 'SigpacEnclosure', 'sigpacReference': _prop('31:1'),
                        'location': {'type': 'GeoProperty', 'value': POLYGON}, 'isActive': _prop(True)})
    r = client.put(f'{API}/recintos/{p(ENCL)}', json={'declaracion_id': DECL, 'superficie_admisible_ha': 1.5},
                   headers=h)
    assert r.status_code == 200, r.get_json()
    assert broker.entity('acme', ENCL)['hasAgriCropDeclaration'] == _rel(DECL)


def test_a_declaration_is_edited_by_its_full_urn(client, broker, h):
    r = client.put(f'{API}/declaraciones/{p(DECL)}', json={'cultivo': 'cebada'}, headers=h)
    assert r.status_code == 200, r.get_json()
    assert broker.entity('acme', DECL)['declaredCrop']['value'] == 'cebada'


def test_a_declaration_edit_that_resends_its_withdrawn_parcel_is_not_blocked(client, broker, h):
    broker.put('acme', _decl('urn:ngsi-ld:AgriCropDeclaration:acme:d2', parcel=OLD_PARCEL))
    r = client.put(f'{API}/declaraciones/d2', json={'cultivo': 'cebada', 'parcela_id': OLD_PARCEL}, headers=h)
    assert r.status_code == 200, r.get_json()
    r = client.put(f'{API}/declaraciones/d1', json={'parcela_id': OLD_PARCEL}, headers=h)
    assert r.status_code == 409 and r.get_json() == {'error': 'parcel_inactive'}


def test_a_parcel_edit_that_resends_its_withdrawn_farm_is_not_blocked(client, broker, h):
    broker.put('acme', {'id': PARCEL, 'type': 'AgriParcel', 'name': _prop('Finca Norte'),
                        'hasAgriFarm': _rel(OLD_FARM)})
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'nombre': 'Finca Sur', 'explotacion_id': OLD_FARM}, headers=h)
    assert r.status_code == 200, r.get_json()


def test_an_edit_whose_current_state_cannot_be_read_is_unavailable(client, under_gone, h, monkeypatch):
    real = cue_api.get_entity_by_uri
    # Only the edited enclosure cannot be read; its new declaration can, so the 503 is the edit's own read.
    monkeypatch.setattr(cue_api, 'get_entity_by_uri',
                        lambda t, uri: (500, {}) if uri == ENCL else real(t, uri))
    r = client.put(f'{API}/recintos/e1', json={'declaracion_id': 'd1'}, headers=h)
    assert r.status_code == 503 and r.get_json() == {'error': 'broker_unavailable'}
    assert not _writes(under_gone)


# -- the batch -----------------------------------------------------------------------------------------------------

def _row(i, decl):
    return {'id': f'b{i}', 'referencia_sigpac': f'31:1:0:0:1:2:{i}', 'geometria': POLYGON, 'declaracion_id': decl}


def test_a_batch_fails_only_the_rows_of_a_missing_or_withdrawn_declaration(client, broker, h):
    rows = [_row(0, DECL), _row(1, 'nope'), _row(2, GONE), _row(3, DECL)]
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    body = r.get_json()
    assert r.status_code == 201
    assert [(e['index'], e['error']) for e in body['error_details']] == [(1, 'declaration_not_found'),
                                                                         (2, 'declaration_inactive')]
    assert [x['index'] for x in body['results']] == [0, 3]
    saved = {e['id'] for e in broker.store('acme').values() if e['type'] == 'SigpacEnclosure'}
    assert saved == {'urn:ngsi-ld:SigpacEnclosure:acme:b0', 'urn:ngsi-ld:SigpacEnclosure:acme:b3'}


def test_a_batch_reads_each_declaration_once(client, broker, h, monkeypatch):
    seen = []
    real = cue_api.read_ref
    monkeypatch.setattr(cue_api, 'read_ref', lambda t, ten, uri: seen.append(uri) or real(t, ten, uri))
    rows = [_row(i, DECL) for i in range(4)]
    assert client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h).status_code == 201
    assert seen == [DECL]


def test_a_batch_whose_parent_cannot_be_read_writes_nothing(client, broker, h, monkeypatch):
    _broker_silent(monkeypatch)
    r = client.post(f'{API}/recintos/batch', json={'recintos': [_row(0, DECL), _row(1, DECL)]}, headers=h)
    assert r.status_code == 503 and r.get_json() == {'error': 'broker_unavailable'}
    assert not _writes(broker)


def test_a_broker_lost_during_the_writes_says_which_rows_were_saved(client, broker, h, monkeypatch):
    real = cue_api.create_entity
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        return real(*a, **k) if len(calls) == 1 else (502, {'error': 'Orion-LD inaccesible'})
    monkeypatch.setattr(cue_api, 'create_entity', flaky)
    r = client.post(f'{API}/recintos/batch', json={'recintos': [_row(0, DECL), _row(1, DECL), _row(2, DECL)]},
                    headers=h)
    body = r.get_json()
    assert r.status_code == 201
    assert [x['index'] for x in body['results']] == [0]
    assert [(e['index'], e['error']) for e in body['error_details']] == [(1, 'broker_unavailable'),
                                                                         (2, 'broker_unavailable')]


def test_after_the_broker_is_lost_the_remaining_rows_are_not_tried(client, broker, h, monkeypatch):
    calls = []
    monkeypatch.setattr(cue_api, 'create_entity', lambda *a, **k: calls.append(1) or (502, {'error': 'x'}))
    rows = [_row(i, DECL) for i in range(5)]
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    assert r.status_code == 503 and len(calls) == 1
    assert [(e['index'], e['error']) for e in r.get_json()['error_details']] == [
        (i, 'broker_unavailable') for i in range(5)]


@pytest.mark.parametrize('bad', [{'declaracion_id': ['d1']}, {'declaracion_id': {'id': 'd1'}},
                                 {'id': ['x']}, {'id': 'a:b'}])
def test_a_row_with_an_unusable_id_or_declaration_fails_alone(client, broker, h, bad):
    rows = [_row(0, DECL), {**_row(1, DECL), **bad}]
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    body = r.get_json()
    assert r.status_code == 201, body
    assert [x['index'] for x in body['results']] == [0]
    assert body['error_details'] == [{'index': 1, 'error': 'invalid_reference'}]


def test_a_batch_with_nothing_saved_because_the_broker_went_away_is_unavailable(client, broker, h, monkeypatch):
    monkeypatch.setattr(cue_api, 'create_entity', lambda *a, **k: (502, {'error': 'Orion-LD inaccesible'}))
    r = client.post(f'{API}/recintos/batch', json={'recintos': [_row(0, DECL)]}, headers=h)
    assert r.status_code == 503 and r.get_json()['error_details'] == [
        {'index': 0, 'id': 'b0', 'error': 'broker_unavailable'}]


# -- the copy of a declaration -------------------------------------------------------------------------------------

def test_a_declaration_is_copied_with_its_active_parcel(client, broker, h):
    r = client.post(f'{API}/declaraciones/d1/duplicar', json={'campanya': 2028}, headers=h)
    assert r.status_code == 201, r.get_json()
    [copy] = [e for e in broker.store('acme').values()
              if e['type'] == 'AgriCropDeclaration' and e['campaignYear']['value'] == 2028]
    assert copy['hasAgriParcel'] == _rel(PARCEL)


@pytest.mark.parametrize('decl, status, code', [
    ('nope', 404, 'declaration_not_found'),
    ('d-gone', 409, 'declaration_inactive'),
    ('d3', 409, 'parcel_inactive'),
])
def test_a_missing_or_withdrawn_declaration_or_parcel_is_not_copied(client, broker, h, decl, status, code):
    broker.put('acme', _decl('urn:ngsi-ld:AgriCropDeclaration:acme:d3', parcel=OLD_PARCEL))
    r = client.post(f'{API}/declaraciones/{decl}/duplicar', json={'campanya': 2028}, headers=h)
    assert r.status_code == status and r.get_json() == {'error': code}
    assert not _writes(broker)


# -- the organisation in its canonical form; a retried row ---------------------------------------------------------

@pytest.mark.parametrize('stored, session, same', [
    ('tenant-a', 'tenant-a', True), ('tenant_a', 'tenant-a', True), ('Tenant_A', 'tenant-a', True),
    ('tenant-a', 'tenant_a', True), ('tenant-b', 'tenant-a', False), ('x', 'tenant-a', False)])
def test_the_organisation_is_compared_in_its_canonical_form(monkeypatch, caplog, stored, session, same):
    monkeypatch.setattr(cue_api, 'read_ref', lambda *a: (200, {'id': DECL, 'tenantId': stored}))
    if same:
        assert cue_api._linked('AgriCropDeclaration', session, DECL, 'declaration_not_found') == DECL
        return
    with pytest.raises(cue_api.InputError):
        cue_api._linked('AgriCropDeclaration', session, DECL, 'declaration_not_found')
    [line] = [r.getMessage() for r in caplog.records if 'parent refused' in r.getMessage()]
    assert stored not in line and session not in line and DECL not in line   # no organisation or entity named


def _count(broker):
    return len([e for e in broker.store('acme').values() if e['type'] == 'SigpacEnclosure'])


def _timeout_after_saving(monkeypatch):
    """The broker saves the enclosure but its answer never arrives: the module sees a failure."""
    real = cue_api.create_entity

    def saved_then_lost(*a, **k):
        real(*a, **k)
        return 502, {'error': 'Orion-LD inaccesible: read timed out'}
    monkeypatch.setattr(cue_api, 'create_entity', saved_then_lost)
    return real


def test_a_timed_out_row_that_was_saved_counts_as_saved_when_sent_again(client, broker, h, monkeypatch):
    rows = [_row(0, DECL), _row(1, DECL)]
    real = _timeout_after_saving(monkeypatch)
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    assert r.status_code == 503 and r.get_json()['error_details'][0] == {'index': 0, 'id': 'b0',
                                                                        'error': 'broker_unavailable'}
    assert _count(broker) == 1   # it was saved, though the answer said otherwise
    monkeypatch.setattr(cue_api, 'create_entity', real)
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    body = r.get_json()
    assert r.status_code == 201 and body['error_details'] is None
    assert [(x['index'], x['status']) for x in body['results']] == [(0, 'already_saved'), (1, 'created')]
    assert _count(broker) == 2


@pytest.mark.parametrize('change', [{'referencia_sigpac': '31:9:9:9:9:9:9'}, {'declaracion_id': GONE.replace(
    'd-gone', 'd1b')}])
def test_another_enclosure_under_a_taken_id_is_a_conflict(client, broker, h, change):
    broker.put('acme', _decl('urn:ngsi-ld:AgriCropDeclaration:acme:d1b'))
    assert client.post(f'{API}/recintos/batch', json={'recintos': [_row(0, DECL)]}, headers=h).status_code == 201
    r = client.post(f'{API}/recintos/batch', json={'recintos': [{**_row(0, DECL), **change}]}, headers=h)
    assert r.status_code == 400
    assert r.get_json()['error_details'] == [{'index': 0, 'id': 'b0', 'error': 'id_conflict'}]
    assert _count(broker) == 1


def test_one_enclosure_takes_the_screens_id_and_a_retry_finds_it_saved(client, broker, h, monkeypatch):
    body = {**_row(0, DECL), 'id': 'pick-1'}
    real = _timeout_after_saving(monkeypatch)
    r = client.post(f'{API}/recintos', json=body, headers=h)
    assert r.status_code == 503 and r.get_json() == {'error': 'broker_unavailable'}
    monkeypatch.setattr(cue_api, 'create_entity', real)
    r = client.post(f'{API}/recintos', json=body, headers=h)
    assert r.status_code == 200 and r.get_json()['id'] == 'urn:ngsi-ld:SigpacEnclosure:acme:pick-1'
    r = client.post(f'{API}/recintos', json={**body, 'referencia_sigpac': '31:9:9:9:9:9:9'}, headers=h)
    assert r.status_code == 409 and r.get_json() == {'error': 'id_conflict'}
    assert _count(broker) == 1


@pytest.mark.parametrize('bad', [['x'], 'a:b', 7])
def test_one_enclosure_refuses_an_unusable_id(client, broker, h, bad):
    r = client.post(f'{API}/recintos', json={**_row(0, DECL), 'id': bad}, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': 'invalid_reference'}
    assert not _writes(broker)


OTHER_SHAPE = {"type": "Polygon", "coordinates": [[[-1.7, 42.8], [-1.69, 42.8], [-1.69, 42.81], [-1.7, 42.8]]]}


@pytest.mark.parametrize('first, again, stored', [
    ({'superficie_admisible_ha': 1.5}, {'superficie_admisible_ha': 2.0}, 2.0),   # changed before the retry
    ({}, {'superficie_admisible_ha': 2.0}, 2.0),                                 # added before the retry
    ({'superficie_admisible_ha': 1.5}, {}, None),                                # cleared before the retry
    ({'superficie_admisible_ha': 1.5}, {'superficie_admisible_ha': 1.5}, 1.5),   # the same
])
def test_a_retry_saves_the_area_sent_last_never_an_older_one(client, broker, h, monkeypatch, first, again, stored):
    row = _row(0, DECL)
    real = _timeout_after_saving(monkeypatch)
    client.post(f'{API}/recintos/batch', json={'recintos': [{**row, **first}]}, headers=h)
    monkeypatch.setattr(cue_api, 'create_entity', real)
    r = client.post(f'{API}/recintos/batch', json={'recintos': [{**row, **again}]}, headers=h)
    assert r.status_code == 201 and r.get_json()['results'][0]['status'] == 'already_saved'
    e = broker.entity('acme', 'urn:ngsi-ld:SigpacEnclosure:acme:b0')
    assert cue_api._area_value(e.get('eligibleArea')) == stored
    assert _count(broker) == 1


def test_a_retry_of_one_enclosure_saves_the_shape_and_area_sent_last(client, broker, h, monkeypatch):
    body = {**_row(0, DECL), 'id': 'pick-2', 'superficie_admisible_ha': 1.5}
    real = _timeout_after_saving(monkeypatch)
    client.post(f'{API}/recintos', json=body, headers=h)
    monkeypatch.setattr(cue_api, 'create_entity', real)
    r = client.post(f'{API}/recintos', json={**body, 'geometria': OTHER_SHAPE, 'superficie_admisible_ha': 3.0},
                    headers=h)
    assert r.status_code == 200, r.get_json()
    e = broker.entity('acme', 'urn:ngsi-ld:SigpacEnclosure:acme:pick-2')
    assert e['location']['value'] == OTHER_SHAPE and cue_api._area_value(e['eligibleArea']) == 3.0


def test_a_retry_whose_correction_cannot_be_written_is_not_saved(client, broker, h, monkeypatch):
    row = _row(0, DECL)
    real = _timeout_after_saving(monkeypatch)
    client.post(f'{API}/recintos/batch', json={'recintos': [{**row, 'superficie_admisible_ha': 1.5}]}, headers=h)
    monkeypatch.setattr(cue_api, 'create_entity', real)
    broker.fail[('POST', '/attrs')] = 500
    r = client.post(f'{API}/recintos/batch', json={'recintos': [{**row, 'superficie_admisible_ha': 2.0}]}, headers=h)
    assert r.status_code == 503
    assert r.get_json()['error_details'] == [{'index': 0, 'id': 'b0', 'error': 'broker_unavailable'}]
