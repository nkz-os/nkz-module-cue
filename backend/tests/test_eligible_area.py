"""The eligible area of an enclosure: declared by the person, stored once as a Property in hectares, never a false 0.

Against tests/fake_broker.py (its write semantics); the SIEX builder is fed each stored shape directly.
"""
import pytest

from app.cue_api import app
from app.serializers.siex_serializer import build_enclosure_xml
from tests import fake_broker
from tests.auth_helpers import user_headers

API = '/api/modules/cue'
POLYGON = {"type": "Polygon", "coordinates": [[[-1.6, 42.8], [-1.59, 42.8], [-1.59, 42.81], [-1.6, 42.8]]]}
HAR = {'type': 'Property', 'value': 1.5, 'unitCode': 'HAR'}


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


@pytest.fixture
def broker(monkeypatch):
    return fake_broker.install(monkeypatch)


@pytest.fixture
def h(monkeypatch):
    return user_headers(monkeypatch, 'acme')


def _stored(broker):
    [e] = [e for e in broker.store('acme').values() if e['type'] == 'SigpacEnclosure']
    return e


def _create(client, h, **area):
    return client.post(f'{API}/recintos', json={'referencia_sigpac': '31:1:0:0:1:2:1', 'geometria': POLYGON, **area},
                       headers=h)


# -- creating ------------------------------------------------------------------------------------------------------

def test_no_area_given_writes_no_area(client, broker, h):
    r = _create(client, h)
    assert r.status_code == 201
    assert 'eligibleArea' not in _stored(broker)  # was a 0 before
    assert r.get_json()['superficie_admisible_ha'] is None


@pytest.mark.parametrize('area', [{'superficie_admisible_ha': 1.5}, {'superficie_elegible': 1.5},
                                  {'superficie_admisible_ha': 1.5, 'superficie_elegible': 1.5},
                                  {'superficie_admisible_ha': None, 'superficie_elegible': None}])
def test_the_area_is_one_property_in_hectares_under_either_key(client, broker, h, area):
    r = _create(client, h, **area)
    assert r.status_code == 201, r.get_json()
    if all(v is None for v in area.values()):
        assert 'eligibleArea' not in _stored(broker)
        return
    assert _stored(broker)['eligibleArea'] == HAR
    assert r.get_json()['superficie_admisible_ha'] == 1.5


@pytest.mark.parametrize('area, code', [
    ({'superficie_admisible_ha': 0}, 'area_invalid'), ({'superficie_admisible_ha': -2}, 'area_invalid'),
    ({'superficie_admisible_ha': '1.5'}, 'area_invalid'), ({'superficie_admisible_ha': True}, 'area_invalid'),
    ({'superficie_admisible_ha': 1.5, 'superficie_elegible': 2}, 'area_conflict'),
])
def test_a_zero_a_negative_or_two_different_areas_are_refused(client, broker, h, area, code):
    r = _create(client, h, **area)
    assert r.status_code == 400 and r.get_json() == {'error': code}
    assert not broker.writes


def test_a_batch_refuses_only_the_row_with_a_bad_area(client, broker, h):
    rows = [{'id': 'b1', 'geometria': POLYGON, 'superficie_admisible_ha': 0},
            {'id': 'b2', 'geometria': POLYGON},
            {'id': 'b3', 'geometria': POLYGON, 'superficie_admisible_ha': 2.25}]
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    assert r.status_code == 201
    body = r.get_json()
    assert body['created'] == 2 and body['error_details'] == [{'index': 0, 'error': 'area_invalid'}]
    store = broker.store('acme')
    assert 'eligibleArea' not in store['urn:ngsi-ld:SigpacEnclosure:acme:b2']
    assert store['urn:ngsi-ld:SigpacEnclosure:acme:b3']['eligibleArea'] == dict(HAR, value=2.25)  # flat, not nested


# -- editing -------------------------------------------------------------------------------------------------------

def _enclosure_without_area(broker):
    broker.put('acme', {'id': 'urn:ngsi-ld:SigpacEnclosure:acme:r1', 'type': 'SigpacEnclosure',
                        'sigpacReference': {'type': 'Property', 'value': '31:1'}})


def test_an_area_is_added_to_an_enclosure_that_had_none(client, broker, h):
    _enclosure_without_area(broker)
    r = client.put(f'{API}/recintos/r1', json={'superficie_admisible_ha': 1.5}, headers=h)
    assert r.status_code == 200, r.get_json()  # PATCH /attrs alone would 404 here
    assert _stored(broker)['eligibleArea'] == HAR and r.get_json()['superficie_admisible_ha'] == 1.5


@pytest.mark.parametrize('body, code', [({'superficie_admisible_ha': None}, 'null_value'),
                                        ({'superficie_admisible_ha': 0}, 'area_invalid'),
                                        ({'referencia_sigpac': None}, 'null_value')])
def test_an_edit_never_writes_a_null_or_a_zero(client, broker, h, body, code):
    _enclosure_without_area(broker)
    r = client.put(f'{API}/recintos/r1', json=body, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': code}
    assert not broker.writes


def test_a_failed_area_after_a_saved_reference_says_what_was_saved(client, broker, h):
    _enclosure_without_area(broker)
    broker.fail[('POST', '/attrs')] = 503
    r = client.put(f'{API}/recintos/r1', json={'referencia_sigpac': '31:2', 'superficie_admisible_ha': 1.5}, headers=h)
    assert r.status_code == 503 and r.get_json()['saved'] == ['sigpacReference']
    assert 'eligibleArea' not in _stored(broker)


# -- reading every stored shape --------------------------------------------------------------------------------------

@pytest.mark.parametrize('stored, shown', [
    (HAR, 1.5),
    ({'type': 'Property', 'value': {'value': 3, 'unitCode': 'HAR'}}, 3.0),   # the old batch shape
    ({'type': 'Property', 'value': {'value': 0, 'unitCode': 'HAR'}}, None),  # an old false zero
    ({'type': 'Property', 'value': 0}, None),                                # the old one-by-one false zero
])
def test_the_list_shows_one_area_key_for_any_stored_shape(client, broker, h, stored, shown):
    broker.put('acme', {'id': 'urn:ngsi-ld:SigpacEnclosure:acme:r1', 'type': 'SigpacEnclosure', 'eligibleArea': stored,
                        'hasAgriCropDeclaration': {'type': 'Relationship',
                                                   'object': 'urn:ngsi-ld:AgriCropDeclaration:acme:d1'}})
    [row] = client.get(f'{API}/declaraciones/d1/recintos', headers=h).get_json()
    assert row['superficie_admisible_ha'] == shown


# -- the SIEX never sends 0 for a missing area -----------------------------------------------------------------------

@pytest.mark.parametrize('area', [
    None,
    {'type': 'Property', 'value': 0},
    {'type': 'Property', 'value': {'value': 0, 'unitCode': 'HAR'}},
    0, {'value': 0, 'unitCode': 'HAR'},
    -1, '0', {'type': 'Property', 'value': '0'},   # these the builder used to write out
])
def test_the_siex_leaves_out_a_missing_or_zero_area(area):
    enclosure = {'sigpacReference': '31:1', 'location': POLYGON}
    if area is not None:
        enclosure['eligibleArea'] = area
    xml = build_enclosure_xml(enclosure)
    assert 'SuperficieAdmisibleHA' not in xml and '<ReferenciaSIGPAC>31:1</ReferenciaSIGPAC>' in xml


@pytest.mark.parametrize('area', [HAR, 1.5, {'value': 1.5, 'unitCode': 'HAR'},
                                  {'type': 'Property', 'value': {'value': 1.5, 'unitCode': 'HAR'}}])
def test_the_siex_writes_a_declared_area(area):
    xml = build_enclosure_xml({'sigpacReference': '31:1', 'eligibleArea': area})
    assert '<SuperficieAdmisibleHA>1.5</SuperficieAdmisibleHA>' in xml
