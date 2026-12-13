"""PND-773 against a real PostgreSQL (migrations 001-012, as CUE's role) and a real Orion-LD: the farm and its
holder are saved together, read back with the screen's keys, edited (adding attributes the farm lacked), the
second farm is refused, and the notebook's block 1 prints the holder. Skipped unless the live services are set
(local containers only). Synthetic ids only; each test uses its own tenant and removes what it wrote."""
import uuid

import pytest
import requests

from app import notebook_aggregator as na
from app import orion_client
from tests.auth_helpers import user_headers
from tests.test_siex_records import client  # noqa: F401 — fixture
from tests.test_siex_records_live import CTX, ORION, PG, db, live_env  # noqa: F401 — live_env is autouse

pytestmark = pytest.mark.skipif(not (PG and ORION and CTX), reason='live services not configured')

URL = '/api/modules/cue/explotaciones'
HOLDER = {'tipo_persona': 'juridica', 'nif': 'B12345674', 'nombre_o_razon_social': 'Demo Coop SL',
          'domicilio': 'Plaza 1', 'cp': '31000', 'municipio': 'Villa', 'provincia': 'Navarra',
          'representante_nif': '12345678Z', 'representante_nombre': 'Ana Prueba'}


@pytest.fixture
def tenant():
    t = f'farm{uuid.uuid4().hex[:8]}'
    yield t
    h = orion_client._ngsi_ld_headers(t, with_content_type=False)
    r = requests.get(f'{ORION}/ngsi-ld/v1/entities', params={'type': 'AgriFarm', 'limit': 100}, headers=h, timeout=10)
    for e in r.json() if r.status_code == 200 else []:
        requests.delete(f"{ORION}/ngsi-ld/v1/entities/{e['id']}", headers=h, timeout=10)
    db('DELETE FROM cue_titular_explotacion WHERE tenant_id = %s', (t,))


def test_farm_and_holder_round_trip_one_farm_and_block_one(client, monkeypatch, tenant):
    admin = user_headers(monkeypatch, tenant, roles=['TenantAdmin'])
    body = {'nombre': 'Finca Demo', 'calle': 'Camino 2', 'cp': '31001', 'municipio': 'Villa', 'provincia': 'Navarra',
            'titular': HOLDER}
    r = client.post(URL, json=body, headers=admin)
    assert r.status_code == 201, r.get_json()
    farm = r.get_json()['id']
    [row] = db('SELECT tenant_id, farm_id, nif, representante_nif FROM cue_titular_explotacion WHERE tenant_id = %s', (tenant,))
    assert (row['farm_id'], row['nif'], row['representante_nif']) == (farm, 'B12345674', '12345678Z')

    # An edit adds what the farm did not have (registry code, location) and keeps the rest.
    r = client.put(f'{URL}/{farm}', json={'regepa': 'ES310000000001', 'coordenadas': [-1.6, 42.8]}, headers=admin)
    assert r.status_code == 200, r.get_json()
    view = client.get(f'{URL}/{farm}', headers=admin).get_json()
    assert (view['nombre'], view['calle'], view['regepa'], view['coordenadas']) == \
        ('Finca Demo', 'Camino 2', 'ES310000000001', [-1.6, 42.8])
    assert view['titular']['nif'] == 'B12345674'

    # A farmer of the tenant sees the farm, never the holder; a second farm is refused.
    farmer = user_headers(monkeypatch, tenant, roles=['Farmer'])
    assert 'titular' not in client.get(f'{URL}/{farm}', headers=farmer).get_json()
    again = client.post(URL, json=dict(body, nombre='Otra'), headers=admin)
    assert again.status_code == 409 and again.get_json()['id'] == farm

    # Block 1 of the notebook prints the holder from the table.
    rows = na.build_campaign_notebook(tenant, 2026, vulnerable_zone=False)['explotaciones']
    assert [(f['titular'], f['nif_titular'], f['regepa']) for f in rows] == \
        [('Demo Coop SL', 'B12345674', 'ES310000000001')]
