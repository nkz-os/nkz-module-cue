"""Parents (PND-1055) against a real Orion-LD (local containers only): an enclosure is written only under an
existing, active declaration of the same tenant, and the tenant header is the only isolation. Skipped unless the
live broker is set. Synthetic ids; each test uses its own tenants and removes what it wrote."""
import uuid

import requests

from tests.auth_helpers import user_headers
# The live set-up (broker, context, client, per-test tenants and their clean-up) is the one of the platform parcels.
from tests.test_parcel_refs_live import (  # noqa: F401  (fixtures are used by name)
    API, ORION, _create, _headers, _raw, client, live_env, pytestmark, q, tenants)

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


def test_a_row_sent_again_with_the_same_id_is_saved_once(client, monkeypatch, tenants):
    a, _ = tenants
    h = user_headers(monkeypatch, a)
    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo'}, headers=h)
    decl = r.get_json()['id']
    row = {'id': f'r{uuid.uuid4().hex[:8]}', 'referencia_sigpac': '31:1:0:0:1:2:3', 'geometria': POLYGON,
           'declaracion_id': decl}
    assert client.post(f'{API}/recintos/batch', json={'recintos': [row]}, headers=h).status_code == 201
    r = client.post(f'{API}/recintos/batch', json={'recintos': [row]}, headers=h)
    assert r.status_code == 201 and r.get_json()['results'][0]['status'] == 'already_saved'
    r = client.post(f'{API}/recintos/batch', json={'recintos': [{**row, 'referencia_sigpac': '31:9:9:9:9:9:9'}]},
                    headers=h)
    assert r.status_code == 400 and r.get_json()['error_details'][0]['error'] == 'id_conflict'
    r = client.post(f'{API}/recintos', json={**row, 'id': row['id'] + 's'}, headers=h)
    assert r.status_code == 201
    r = client.post(f'{API}/recintos', json={**row, 'id': row['id'] + 's'}, headers=h)
    assert r.status_code == 200
    assert len(_enclosures(a)) == 2


def test_a_retry_saves_the_area_sent_last(client, monkeypatch, tenants):
    a, _ = tenants
    h = user_headers(monkeypatch, a)
    decl = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo'}, headers=h).get_json()['id']
    row = {'id': f'r{uuid.uuid4().hex[:8]}', 'referencia_sigpac': '31:1:0:0:1:2:4', 'geometria': POLYGON,
           'declaracion_id': decl, 'superficie_admisible_ha': 1.5}
    uri = f'urn:ngsi-ld:SigpacEnclosure:{a}:{row["id"]}'
    assert client.post(f'{API}/recintos/batch', json={'recintos': [row]}, headers=h).status_code == 201
    r = client.post(f'{API}/recintos/batch', json={'recintos': [{**row, 'superficie_admisible_ha': 2.0}]}, headers=h)
    assert r.status_code == 201 and r.get_json()['results'][0]['status'] == 'already_saved'
    assert _raw(a, uri)[1]['eligibleArea']['value'] == 2.0
    del row['superficie_admisible_ha']
    r = client.post(f'{API}/recintos/batch', json={'recintos': [row]}, headers=h)
    assert r.status_code == 201 and 'eligibleArea' not in _raw(a, uri)[1]
    assert len(_enclosures(a)) == 1
