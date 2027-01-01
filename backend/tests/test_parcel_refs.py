"""Parcels and farms made by the platform: cue finds them by their real URN, links them, and never crosses tenants.

Against tests/fake_broker.py, which keeps the write semantics (PATCH /attrs cannot add an attribute,
POST /attrs creates or replaces it whole, a null is refused) and one store per tenant header.
"""
from urllib.parse import quote

import pytest

from app.cue_api import app
from tests import fake_broker
from tests.auth_helpers import user_headers

API = '/api/modules/cue'
PARCEL = 'urn:ngsi-ld:AgriParcel:0b7e6f1c-2d3a-4c5b-9e8f-1a2b3c4d5e6f'   # entity-manager shape
FARM = 'urn:ngsi-ld:AgriFarm:current:1767225600000'                      # host wizard shape


def _parcel(uri=PARCEL):
    return {'id': uri, 'type': 'AgriParcel', 'name': {'type': 'Property', 'value': 'Finca Norte'}}


def _farm(uri=FARM):
    return {'id': uri, 'type': 'AgriFarm', 'name': {'type': 'Property', 'value': 'Demo Coop'}}


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


@pytest.fixture
def broker(monkeypatch):
    b = fake_broker.install(monkeypatch)
    b.put('acme', _parcel())
    b.put('acme', _farm())
    return b


@pytest.fixture
def h(monkeypatch):
    return user_headers(monkeypatch, 'acme')


def p(uri):
    return quote(uri, safe='')


# -- reading a platform parcel -------------------------------------------------------------------------------------

def test_a_platform_parcel_is_found_by_its_urn(client, broker, h):
    r = client.get(f'{API}/parcelas/{p(PARCEL)}', headers=h)
    assert r.status_code == 200 and r.get_json()['name'] == 'Finca Norte'


@pytest.mark.parametrize('ref, code', [
    ('urn:ngsi-ld:AgriFarm:current:1767225600000', 'wrong_entity_type'),
    ('urn:ngsi-ld:AgriParcel:a"b', 'invalid_reference'),
    ('urn:ngsi-ld:AgriParcel:a:b:c', 'invalid_reference'),
    ('urn:ngsi-ld:AgriParcel:', 'invalid_reference'),
])
def test_a_reference_of_another_type_or_shape_is_refused(client, broker, h, ref, code):
    r = client.get(f'{API}/parcelas/{p(ref)}', headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': code}


def test_an_entity_of_another_type_under_a_parcel_urn_reads_as_not_found(client, broker, h):
    broker.put('acme', {'id': 'urn:ngsi-ld:AgriParcel:odd', 'type': 'Building'})
    assert client.get(f'{API}/parcelas/{p("urn:ngsi-ld:AgriParcel:odd")}', headers=h).status_code == 404


def test_another_tenants_parcel_is_never_read_nor_written(client, broker, monkeypatch):
    other = 'urn:ngsi-ld:AgriParcel:tenant-b:p9'
    broker.put('tenant-b', _parcel(other))
    h = user_headers(monkeypatch, 'acme')
    assert client.get(f'{API}/parcelas/{p(other)}', headers=h).status_code == 404
    r = client.put(f'{API}/parcelas/{p(other)}', json={'explotacion_id': FARM}, headers=h)
    assert r.status_code == 404
    assert 'hasAgriFarm' not in broker.entity('tenant-b', other)
    assert not [w for w in broker.writes if w[0] != 'GET']
    r = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': other}, headers=h)
    assert r.status_code == 404 and r.get_json() == {'error': 'parcel_not_found'}
    assert not broker.writes


# -- linking a platform parcel to a farm ---------------------------------------------------------------------------

def test_a_parcel_without_a_farm_is_linked_and_keeps_the_rest(client, broker, h):
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': FARM}, headers=h)
    assert r.status_code == 200, r.get_json()
    e = broker.entity('acme', PARCEL)
    assert e['hasAgriFarm'] == {'type': 'Relationship', 'object': FARM}
    assert e['name']['value'] == 'Finca Norte'
    assert [w[0] for w in broker.writes] == ['POST']  # created with POST /attrs: PATCH /attrs cannot add it
    listed = client.get(f'{API}/explotaciones/{p(FARM)}/parcelas', headers=h).get_json()
    assert [x['id'] for x in listed] == [PARCEL]


def test_relinking_replaces_the_link_whole(client, broker, h):
    e = _parcel()
    e['hasAgriFarm'] = {'type': 'Relationship', 'object': 'urn:ngsi-ld:AgriFarm:old', 'observedAt': '2026-01-01T00:00:00Z'}
    broker.put('acme', e)
    assert client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': FARM}, headers=h).status_code == 200
    assert broker.entity('acme', PARCEL)['hasAgriFarm'] == {'type': 'Relationship', 'object': FARM}


def test_a_missing_farm_is_not_linked(client, broker, h):
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': 'urn:ngsi-ld:AgriFarm:nope'}, headers=h)
    assert r.status_code == 404 and r.get_json() == {'error': 'farm_not_found'}
    assert not broker.writes


@pytest.mark.parametrize('body', [{'explotacion_id': None}, {'nombre': None}, {'nombre': 'x', 'explotacion_id': None}])
def test_a_null_is_refused_before_any_write(client, broker, h, body):
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json=body, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': 'null_value'}
    assert not broker.writes


def test_a_failed_link_after_a_saved_field_says_what_was_saved(client, broker, h):
    broker.fail[('POST', '/attrs')] = 500
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'nombre': 'Finca Sur', 'explotacion_id': FARM}, headers=h)
    assert r.status_code == 500 and r.get_json()['saved'] == ['name']
    assert broker.entity('acme', PARCEL)['name']['value'] == 'Finca Sur'
    assert 'hasAgriFarm' not in broker.entity('acme', PARCEL)


def test_a_partial_answer_of_the_link_is_an_error_never_a_success(client, broker, h):
    broker.fail[('POST', '/attrs')] = 207
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': FARM}, headers=h)
    assert r.status_code == 502 and r.get_json()['saved'] == []


def test_a_failed_first_write_stops_before_the_link(client, broker, h):
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'estado': 'x', 'explotacion_id': FARM}, headers=h)
    assert r.status_code == 404 and r.get_json()['saved'] == []  # the parcel has no ``state``: PATCH /attrs 404
    assert [w[0] for w in broker.writes] == ['PATCH']
    assert 'hasAgriFarm' not in broker.entity('acme', PARCEL)


# -- declarations on a platform parcel -----------------------------------------------------------------------------

def _declare(client, h, **over):
    body = {'campanya': 2027, 'cultivo': 'trigo', 'parcela_id': PARCEL, **over}
    return client.post(f'{API}/declaraciones', json=body, headers=h)


def test_a_declaration_on_a_platform_parcel_is_found_by_that_parcel(client, broker, h):
    r = _declare(client, h)
    assert r.status_code == 201, r.get_json()
    assert r.get_json()['hasAgriParcel'] == PARCEL
    listed = client.get(f'{API}/parcelas/{p(PARCEL)}/declaraciones', headers=h).get_json()
    assert [d['id'] for d in listed] == [r.get_json()['id']]


@pytest.mark.parametrize('over, code', [
    ({'campanya': None}, 'campaign_invalid'), ({'campanya': ''}, 'campaign_invalid'),
    ({'campanya': 1999}, 'campaign_invalid'), ({'campanya': True}, 'campaign_invalid'),
    ({'cultivo': ''}, 'crop_required'), ({'cultivo': None}, 'crop_required'), ({'cultivo': 3}, 'crop_required'),
    ({'parcela_id': 'urn:ngsi-ld:AgriFarm:current:1'}, 'wrong_entity_type'),
    ({'parcela_id': None}, 'null_value'),
])
def test_a_declaration_needs_a_campaign_year_and_a_crop(client, broker, h, over, code):
    r = _declare(client, h, **over)
    assert r.status_code == 400 and r.get_json() == {'error': code}
    assert not broker.writes


def test_a_campaign_given_as_digits_is_stored_as_a_year(client, broker, h):
    r = _declare(client, h, campanya='2027')
    assert r.status_code == 201 and r.get_json()['campaignYear'] == 2027


def test_a_declaration_without_a_parcel_gets_one_later(client, broker, h):
    decl = client.post(f'{API}/declaraciones', json={'campanya': 2027, 'cultivo': 'trigo'}, headers=h).get_json()
    # cue's own declarations: the route takes the short id, the last segment of the URN the API returns.
    r = client.put(f'{API}/declaraciones/{decl["id"].split(":")[-1]}', json={'parcela_id': PARCEL, 'cultivo': 'cebada'},
                   headers=h)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['hasAgriParcel'] == PARCEL and r.get_json()['declaredCrop'] == 'cebada'


@pytest.mark.parametrize('body, code', [({'cultivo': ''}, 'crop_required'), ({'campanya': 'dos mil'}, 'campaign_invalid'),
                                        ({'superficie_ha': None}, 'null_value')])
def test_an_edit_cannot_blank_a_required_field(client, broker, h, body, code):
    decl = _declare(client, h).get_json()
    broker.writes.clear()
    r = client.put(f'{API}/declaraciones/{decl["id"].split(":")[-1]}', json=body, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': code}
    assert not broker.writes


# -- duplicating -----------------------------------------------------------------------------------------------------

def _stored_declaration(broker, campaign, crop='trigo'):
    uri = 'urn:ngsi-ld:AgriCropDeclaration:acme:d-old'
    e = {'id': uri, 'type': 'AgriCropDeclaration', 'campaignYear': {'type': 'Property', 'value': campaign},
         'hasAgriParcel': {'type': 'Relationship', 'object': PARCEL}}
    if crop is not None:
        e['declaredCrop'] = {'type': 'Property', 'value': crop}
    broker.put('acme', e)
    return 'd-old'


@pytest.mark.parametrize('campaign', [2026, '2026'])
def test_a_copy_goes_to_the_next_campaign(client, broker, h, campaign):
    decl = _stored_declaration(broker, campaign)
    r = client.post(f'{API}/declaraciones/{decl}/duplicar', json={}, headers=h)
    assert r.status_code == 201 and r.get_json()['campanya'] == 2027


@pytest.mark.parametrize('campaign, crop, code', [('', 'trigo', 'campaign_required'), (2026, '', 'crop_required'),
                                                  (2026, None, 'crop_required')])
def test_an_incomplete_declaration_is_not_copied(client, broker, h, campaign, crop, code):
    decl = _stored_declaration(broker, campaign, crop)
    r = client.post(f'{API}/declaraciones/{decl}/duplicar', json={}, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': code}  # was a 500 on an empty campaign


# -- farms made by the platform: opened and edited in the notebook; deleting them is not the notebook's to do -------

@pytest.fixture
def no_holders(monkeypatch):
    from app import farm_routes as fr
    monkeypatch.setattr(fr, 'load_holders', lambda tenant, ids: {})


def test_a_platform_farm_opens_and_edits(client, broker, monkeypatch, no_holders):
    farmer = user_headers(monkeypatch, 'acme', roles=['Farmer'])
    r = client.get(f'{API}/explotaciones/{p(FARM)}', headers=farmer)
    assert r.status_code == 200 and r.get_json()['nombre'] == 'Demo Coop'
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    r = client.put(f'{API}/explotaciones/{p(FARM)}', json={'nombre': 'Demo Coop Norte'}, headers=admin)
    assert r.status_code == 200, r.get_json()
    assert broker.entity('acme', FARM)['name']['value'] == 'Demo Coop Norte'


def test_another_tenants_farm_does_not_open(client, broker, monkeypatch, no_holders):
    other = 'urn:ngsi-ld:AgriFarm:current:42'
    broker.put('tenant-b', _farm(other))
    h = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    assert client.get(f'{API}/explotaciones/{p(other)}', headers=h).status_code == 404
    assert client.put(f'{API}/explotaciones/{p(other)}', json={'nombre': 'x'}, headers=h).status_code == 404
    assert broker.entity('tenant-b', other)['name']['value'] == 'Demo Coop'


@pytest.mark.parametrize('method, suffix', [('delete', ''), ('post', '/restore')])
def test_a_platform_farm_is_not_deleted_nor_restored_from_the_notebook(client, broker, monkeypatch, method, suffix):
    h = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    r = getattr(client, method)(f'{API}/explotaciones/{p(FARM)}{suffix}', headers=h)
    assert r.status_code == 409 and r.get_json() == {'error': 'farm_managed_by_platform'}
    assert not broker.writes


# -- end to end: what tranche A writes on a platform parcel reaches the SIEX document --------------------------------

POLYGON = {"type": "Polygon", "coordinates": [[[-1.6, 42.8], [-1.59, 42.8], [-1.59, 42.81], [-1.6, 42.8]]]}


def test_a_platform_parcel_flows_into_the_siex_document(client, broker, monkeypatch):
    from unittest.mock import patch

    from app import cue_api

    broker.put('acme', {'id': 'urn:ngsi-ld:AgriPhytosanitary:acme:t1', 'type': 'AgriPhytosanitary',
                        'hasAgriParcel': {'type': 'Relationship', 'object': PARCEL}})
    broker.put('acme', {'id': 'urn:ngsi-ld:AgriFertilize:acme:f1', 'type': 'AgriFertilize',
                        'hasAgriParcel': {'type': 'Relationship', 'object': PARCEL}})
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    assert client.put(f'{API}/parcelas/{p(PARCEL)}', json={'explotacion_id': FARM}, headers=admin).status_code == 200
    decl = _declare(client, admin).get_json()['id'].split(':')[-1]
    r = client.post(f'{API}/recintos', json={'declaracion_id': decl, 'referencia_sigpac': '31:201:0:0:1:2:1',
                                             'geometria': POLYGON, 'superficie_admisible_ha': 1.5}, headers=admin)
    assert r.status_code == 201, r.get_json()

    real = cue_api.serialize_explotacion_to_xml
    seen = {}

    def spy(farm, parcelas, enclosures, treatments, fertilizations, **kw):
        seen.update(parcelas=parcelas, enclosures=enclosures, treatments=treatments, fertilizations=fertilizations)
        return real(farm, parcelas, enclosures, treatments, fertilizations, **kw)

    with patch('app.siex_records.require_current'), \
            patch('app.siex_records.without_seed_uses', side_effect=lambda t, tr: (tr, [])), \
            patch('app.siex_records.require_submittable'), \
            patch('app.cue_api._holder_nif', return_value=''), \
            patch('app.cue_api.serialize_explotacion_to_xml', side_effect=spy):
        r = client.get(f'{API}/serialize/{p(FARM)}?validate=false', headers=admin)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert (body['parcelas'], body['recintos'], body['tratamientos'], body['fertilizaciones']) == (1, 1, 1, 1)
    assert '<ReferenciaSIGPAC>31:201:0:0:1:2:1</ReferenciaSIGPAC>' in body['xml']
    assert '<SuperficieAdmisibleHA>1.5</SuperficieAdmisibleHA>' in body['xml']
    assert [t['id'] for t in seen['treatments']] == ['urn:ngsi-ld:AgriPhytosanitary:acme:t1']


def test_the_siex_document_refuses_a_farm_reference_of_another_type(client, broker, monkeypatch):
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    r = client.get(f'{API}/serialize/{p(PARCEL)}', headers=admin)
    assert r.status_code == 400 and r.get_json() == {'error': 'wrong_entity_type'}


# -- after the independent review ----------------------------------------------------------------------------------

@pytest.mark.parametrize('body', [{'nombre': 'urn:ngsi-ld:null'}, {'nombre': ' URN:NGSI-LD:NULL '},
                                  {'explotacion_id': 'urn:ngsi-ld:null'}])
def test_the_null_shorthand_is_refused_before_any_write(client, broker, h, body):
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json=body, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': 'null_value'}
    assert not broker.writes


def test_a_partial_answer_of_the_first_write_is_an_error_and_stops(client, broker, h):
    broker.fail[('PATCH', '/attrs')] = 207
    r = client.put(f'{API}/parcelas/{p(PARCEL)}', json={'nombre': 'x', 'explotacion_id': FARM}, headers=h)
    assert r.status_code == 502 and r.get_json()['saved'] == []
    assert [w[0] for w in broker.writes] == ['PATCH']


@pytest.mark.parametrize('farm, status', [('nope', 404), (FARM, 201), ('urn:ngsi-ld:AgriParcel:x', 400)])
def test_a_new_parcel_links_only_an_existing_farm(client, broker, h, farm, status):
    r = client.post(f'{API}/parcelas', json={'nombre': 'Nueva', 'explotacion_id': farm}, headers=h)
    assert r.status_code == status, r.get_json()
    created = [e for e in broker.store('acme').values() if e['type'] == 'AgriParcel' and e['id'] != PARCEL]
    assert len(created) == (1 if status == 201 else 0)
    if created:
        assert created[0]['hasAgriFarm']['object'] == FARM


@pytest.mark.parametrize('path, body', [('/parcelas', {'nombre': None}),
                                        ('/recintos', {'referencia_sigpac': None, 'geometria': POLYGON})])
def test_a_null_on_create_is_refused_before_any_write(client, broker, h, path, body):
    r = client.post(f'{API}{path}', json=body, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': 'null_value'}
    assert not broker.writes


def test_a_copy_past_the_last_campaign_is_refused(client, broker, h):
    decl = _stored_declaration(broker, 2100)
    r = client.post(f'{API}/declaraciones/{decl}/duplicar', json={}, headers=h)
    assert r.status_code == 400 and r.get_json() == {'error': 'campaign_required'}


def test_a_listed_parcel_whose_id_cannot_be_queried_stops_the_document(client, broker, monkeypatch):
    from unittest.mock import patch

    odd = 'urn:ngsi-ld:AgriParcel:a"b'
    broker.put('acme', {'id': odd, 'type': 'AgriParcel', 'hasAgriFarm': {'type': 'Relationship', 'object': FARM}})
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    with patch('app.cue_api._holder_nif', return_value=''):
        r = client.get(f'{API}/serialize/{p(FARM)}?validate=false', headers=admin)
    assert r.status_code == 500 and 'xml' not in r.get_json()  # never a document without that parcel's records


def test_a_dotted_platform_parcel_id_keeps_its_records_in_the_document(client, broker, monkeypatch):
    from unittest.mock import patch

    dotted = 'urn:ngsi-ld:AgriParcel:31.001'
    broker.put('acme', {'id': dotted, 'type': 'AgriParcel', 'hasAgriFarm': {'type': 'Relationship', 'object': FARM}})
    broker.put('acme', {'id': 'urn:ngsi-ld:AgriPhytosanitary:acme:t9', 'type': 'AgriPhytosanitary',
                        'hasAgriParcel': {'type': 'Relationship', 'object': dotted}})
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    with patch('app.siex_records.require_current'), \
            patch('app.siex_records.without_seed_uses', side_effect=lambda t, tr: (tr, [])), \
            patch('app.siex_records.require_submittable'), patch('app.cue_api._holder_nif', return_value=''):
        r = client.get(f'{API}/serialize/{p(FARM)}?validate=false', headers=admin)
    assert r.status_code == 200 and r.get_json()['tratamientos'] == 1


def test_a_batch_refuses_only_the_rows_with_a_null(client, broker, h):
    rows = [{'id': 'b1', 'geometria': POLYGON, 'referencia_sigpac': 'urn:ngsi-ld:null'},
            {'id': 'b2', 'geometria': POLYGON, 'referencia_sigpac': None},
            'not-a-row',
            {'id': 'b3', 'geometria': POLYGON, 'referencia_sigpac': '31:1'}]
    r = client.post(f'{API}/recintos/batch', json={'recintos': rows}, headers=h)
    assert r.status_code == 201
    assert r.get_json()['error_details'] == [{'index': 0, 'error': 'null_value'}, {'index': 1, 'error': 'null_value'},
                                             {'index': 2, 'error': 'invalid_row'}]
    assert [w for w in broker.writes if w[0] == 'POST'] == [('POST', '/ngsi-ld/v1/entities', 'acme')]


@pytest.mark.parametrize('field', ['nombre', 'municipio'])
def test_a_farm_text_refuses_the_null_shorthand(client, broker, monkeypatch, no_holders, field):
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    r = client.put(f'{API}/explotaciones/{p(FARM)}', json={field: 'urn:ngsi-ld:null'}, headers=admin)
    assert r.status_code == 422 and r.get_json() == {'error': f'{field}_invalido'}
    assert not broker.writes


def test_a_listed_parcel_id_with_a_trailing_newline_stops_the_document(client, broker, monkeypatch):
    from unittest.mock import patch

    broker.put('acme', {'id': 'urn:ngsi-ld:AgriParcel:p1\n', 'type': 'AgriParcel',
                        'hasAgriFarm': {'type': 'Relationship', 'object': FARM}})
    admin = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
    with patch('app.cue_api._holder_nif', return_value=''):
        r = client.get(f'{API}/serialize/{p(FARM)}?validate=false', headers=admin)
    assert r.status_code == 500
