"""Parents (PND-1055) against a real Orion-LD (local containers only): cue's own headers and @context,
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


POLYGON = {"type": "Polygon", "coordinates": [[[-1.6, 42.8], [-1.59, 42.8], [-1.59, 42.81], [-1.6, 42.8]]]}


def _enclosure(client, h, decl):
    return client.post(f'{API}/recintos', json={'referencia_sigpac': '31:1:0:0:1:2:1', 'geometria': POLYGON,
                                                'declaracion_id': decl}, headers=h)


def _enclosures(tenant):
    r = requests.get(f'{ORION}/ngsi-ld/v1/entities', params={'type': 'SigpacEnclosure', 'limit': 100},
                     headers=_headers(tenant, write=False), timeout=10)
    if r.status_code == 404:
        return []   # Orion-LD: a tenant that never had a write has no store at all
    assert r.status_code == 200, r.text
    return r.json()


def test_the_parent_must_exist_be_of_the_organisation_and_be_active(client, monkeypatch, tenants):
    a, b = tenants
    parcel = f'urn:ngsi-ld:AgriParcel:{uuid.uuid4()}'   # a platform parcel: no isActive, no tenantId
    _create(a, {'id': parcel, 'type': 'AgriParcel', 'name': {'type': 'Property', 'value': 'Finca Norte'}})
    h = user_headers(monkeypatch, a)
    made = [client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': parcel},
                        headers=h) for _ in range(2)]
    assert [r.status_code for r in made] == [201, 201], [r.get_json() for r in made]
    live, gone = (r.get_json()['id'] for r in made)
    short_gone = gone.rsplit(':', 1)[1]
    assert client.delete(f'{API}/declaraciones/{short_gone}', headers=h).status_code == 200

    assert _enclosure(client, h, live).status_code == 201
    r = _enclosure(client, h, gone)
    assert (r.status_code, r.get_json()) == (409, {'error': 'declaration_inactive'})
    r = _enclosure(client, h, f'urn:ngsi-ld:AgriCropDeclaration:{a}:nope')
    assert (r.status_code, r.get_json()) == (404, {'error': 'declaration_not_found'})

    # The same declaration URN, asked for by another organisation: not found, nothing written there.
    r = _enclosure(client, user_headers(monkeypatch, b), live)
    assert (r.status_code, r.get_json()) == (404, {'error': 'declaration_not_found'})
    assert _enclosures(b) == []

    h = user_headers(monkeypatch, a)
    rows = [{'id': f'b{i}', 'referencia_sigpac': f'31:1:0:0:1:2:{i}', 'geometria': POLYGON, 'declaracion_id': d}
            for i, d in enumerate([live, gone, live])]
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    body = r.get_json()
    assert r.status_code == 201, body
    assert [(e['index'], e['error']) for e in body['error_details']] == [(1, 'declaration_inactive')]
    assert [x['index'] for x in body['results']] == [0, 2]
    assert len(_enclosures(a)) == 3   # the single one and the two rows; none under the withdrawn declaration

    # An edit of another field of an enclosure whose declaration was withdrawn since is not blocked.
    short_live = live.rsplit(':', 1)[1]
    assert client.delete(f'{API}/declaraciones/{short_live}', headers=h).status_code == 200
    r = client.put(f'{API}/recintos/b0', json={'superficie_admisible_ha': 2.5, 'declaracion_id': live}, headers=h)
    assert r.status_code == 200, r.get_json()
    r = client.post(f'{API}/declaraciones/{short_live}/duplicar', json={'campanya': 2028}, headers=h)
    assert (r.status_code, r.get_json()) == (409, {'error': 'declaration_inactive'})


def test_an_enclosure_without_a_declaration_is_linked_by_its_full_urn(client, monkeypatch, tenants):
    a, _ = tenants
    h = user_headers(monkeypatch, a)
    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo'}, headers=h)
    assert r.status_code == 201, r.get_json()
    decl = r.get_json()['id']
    r = client.post(f'{API}/recintos', json={'referencia_sigpac': '31:1:0:0:1:2:9', 'geometria': POLYGON}, headers=h)
    assert r.status_code == 201, r.get_json()
    encl = r.get_json()['id']
    r = client.put(f'{API}/recintos/{q(encl)}', json={'declaracion_id': decl, 'superficie_admisible_ha': 1.5}, headers=h)
    assert r.status_code == 200, r.get_json()
    _, stored = _raw(a, encl)
    assert stored['hasAgriCropDeclaration']['object'] == decl
