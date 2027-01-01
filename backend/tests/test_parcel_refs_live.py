"""Platform parcels and farms against a real Orion-LD (local containers only): cue's own headers and @context,
the platform's URN shapes, the relationship queries (a missing context reads as a silent zero), and the
tenant header as the only isolation. Skipped unless the live broker is set. Synthetic ids; each test uses its
own tenants and removes what it wrote."""
import os
import uuid
from urllib.parse import quote

import pytest
import requests

from app import orion_client
from app.cue_api import app
from tests.auth_helpers import user_headers

ORION = os.getenv('CUE_TEST_ORION_URL')
CTX = os.getenv('CUE_TEST_CONTEXT_URL')
pytestmark = pytest.mark.skipif(not (ORION and CTX), reason='live broker not configured')
API = '/api/modules/cue'


@pytest.fixture(autouse=True)
def live_env(monkeypatch):
    monkeypatch.setenv('CONTEXT_URL', CTX or '')
    monkeypatch.setattr(orion_client, 'ORION_URL', ORION)
    monkeypatch.setattr(orion_client, 'NGSI_LD_CONTEXT_URL', CTX)


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def _headers(tenant, write=True):
    return orion_client._ngsi_ld_headers(tenant, with_content_type=write)


def _create(tenant, entity):
    """As the platform writes it: ld+json with the platform context in the body."""
    body = {**entity, '@context': [CTX, 'https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.6.jsonld']}
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities', json=body, headers=_headers(tenant), timeout=10)
    assert r.status_code == 201, r.text


def _raw(tenant, uri):
    """The stored entity, normalized, with its sub-attributes."""
    r = requests.get(f'{ORION}/ngsi-ld/v1/entities/{quote(uri, safe="")}', headers={
        **_headers(tenant, write=False), 'Accept': 'application/json'}, timeout=10)
    return r.status_code, (r.json() if r.text else {})


@pytest.fixture
def tenants():
    made = [f'ref{uuid.uuid4().hex[:8]}', f'ref{uuid.uuid4().hex[:8]}']
    yield made
    for t in made:
        for typ in ('AgriParcel', 'AgriFarm', 'AgriCropDeclaration', 'SigpacEnclosure'):
            r = requests.get(f'{ORION}/ngsi-ld/v1/entities', params={'type': typ, 'limit': 100},
                             headers=_headers(t, write=False), timeout=10)
            for e in r.json() if r.status_code == 200 else []:
                requests.delete(f"{ORION}/ngsi-ld/v1/entities/{quote(e['id'], safe='')}",
                                headers=_headers(t, write=False), timeout=10)


def q(uri):
    return quote(uri, safe='')


def test_a_platform_parcel_is_linked_listed_and_declared_on(client, monkeypatch, tenants):
    a, _ = tenants
    parcel = f'urn:ngsi-ld:AgriParcel:{uuid.uuid4()}'
    farm = 'urn:ngsi-ld:AgriFarm:current:1767225600000'
    _create(a, {'id': parcel, 'type': 'AgriParcel', 'name': {'type': 'Property', 'value': 'Finca Norte'}})
    _create(a, {'id': farm, 'type': 'AgriFarm', 'name': {'type': 'Property', 'value': 'Demo Coop'}})
    h = user_headers(monkeypatch, a)

    r = client.get(f'{API}/parcelas/{q(parcel)}', headers=h)
    assert r.status_code == 200 and r.get_json()['name'] == 'Finca Norte'

    # The parcel has no hasAgriFarm: the link is created (PATCH /attrs would 404 here).
    r = client.put(f'{API}/parcelas/{q(parcel)}', json={'explotacion_id': farm}, headers=h)
    assert r.status_code == 200, r.get_json()
    listed = client.get(f'{API}/explotaciones/{q(farm)}/parcelas', headers=h).get_json()
    assert [x['id'] for x in listed] == [parcel]  # the relationship query finds it: no false zero

    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': parcel}, headers=h)
    assert r.status_code == 201, r.get_json()
    decl = r.get_json()['id']
    listed = client.get(f'{API}/parcelas/{q(parcel)}/declaraciones', headers=h).get_json()
    assert [d['id'] for d in listed] == [decl]


def test_relinking_replaces_the_link_and_its_old_sub_attributes(client, monkeypatch, tenants):
    a, _ = tenants
    parcel = f'urn:ngsi-ld:AgriParcel:{uuid.uuid4()}'
    farm = 'urn:ngsi-ld:AgriFarm:current:2'
    _create(a, {'id': parcel, 'type': 'AgriParcel', 'hasAgriFarm': {
        'type': 'Relationship', 'object': 'urn:ngsi-ld:AgriFarm:current:1', 'observedAt': '2026-01-01T00:00:00Z'}})
    _create(a, {'id': farm, 'type': 'AgriFarm'})
    r = client.put(f'{API}/parcelas/{q(parcel)}', json={'explotacion_id': farm}, headers=user_headers(monkeypatch, a))
    assert r.status_code == 200, r.get_json()
    _, stored = _raw(a, parcel)
    link = stored['hasAgriFarm']
    assert link['object'] == farm and 'observedAt' not in link


def test_another_tenants_parcel_is_not_found_and_not_written(client, monkeypatch, tenants):
    a, b = tenants
    parcel = f'urn:ngsi-ld:AgriParcel:{b}:p9'  # even a URN that names the other tenant
    farm = 'urn:ngsi-ld:AgriFarm:current:3'
    _create(b, {'id': parcel, 'type': 'AgriParcel'})
    _create(a, {'id': farm, 'type': 'AgriFarm'})
    h = user_headers(monkeypatch, a)
    assert client.get(f'{API}/parcelas/{q(parcel)}', headers=h).status_code == 404
    assert client.put(f'{API}/parcelas/{q(parcel)}', json={'explotacion_id': farm}, headers=h).status_code == 404
    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': parcel}, headers=h)
    assert r.status_code == 404
    _, stored = _raw(b, parcel)
    assert 'hasAgriFarm' not in stored
    assert _raw(a, parcel)[0] == 404  # nothing was created in the session's tenant either


def test_a_urn_of_another_type_is_refused_before_the_broker(client, monkeypatch, tenants):
    a, _ = tenants
    r = client.get(f'{API}/parcelas/{q("urn:ngsi-ld:AgriFarm:current:3")}', headers=user_headers(monkeypatch, a))
    assert r.status_code == 400 and r.get_json() == {'error': 'wrong_entity_type'}


POLYGON = {"type": "Polygon", "coordinates": [[[-1.6, 42.8], [-1.59, 42.8], [-1.59, 42.81], [-1.6, 42.8]]]}


def test_an_enclosure_without_an_area_gets_one_later_in_hectares(client, monkeypatch, tenants):
    a, _ = tenants
    h = user_headers(monkeypatch, a)
    r = client.post(f'{API}/recintos', json={'referencia_sigpac': '31:1:0:0:1:2:1', 'geometria': POLYGON}, headers=h)
    assert r.status_code == 201, r.get_json()
    uri = r.get_json()['id']
    assert 'eligibleArea' not in _raw(a, uri)[1]  # no false zero
    short = uri.split(':')[-1]
    r = client.put(f'{API}/recintos/{short}', json={'superficie_admisible_ha': 1.5}, headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['superficie_admisible_ha'] == 1.5
    area = _raw(a, uri)[1]['eligibleArea']
    assert (area['value'], area['unitCode']) == (1.5, 'HAR')
