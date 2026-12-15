"""PND-773: block 1 of the notebook names the farm and its holder (RD 1311/2012 annex III part I.A.1): name,
address and registry code of the farm; name and NIF of the holder, from CUE's holder table, never from an id."""
import io
import zipfile

import pytest

from app.exporters import export_notebook_html, export_notebook_xlsx
from app.farm_routes import HolderStoreError
from app.orion_client import SourceReadError
from tests import notebook_env
from tests.test_block_b_notebook_and_maestros import _sample_orion_data

FARM = {'id': 'urn:ngsi-ld:AgriFarm:acme:f1', 'type': 'AgriFarm', 'name': {'type': 'Property', 'value': 'Finca Uno'},
        'regepa': {'type': 'Property', 'value': 'ES310000000001'},
        'address': {'type': 'Property', 'value': {'streetAddress': 'Camino 2', 'postalCode': '31001',
                                                  'addressLocality': 'Villa', 'addressRegion': 'Navarra'}},
        # A legacy NIF-in-id link must never be printed.
        'ownedBy': {'type': 'Relationship', 'object': 'urn:ngsi-ld:Person:acme:99999999R'}}
HOLDER = {'tipo_persona': 'fisica', 'nif': '12345678Z', 'nombre_o_razon_social': 'Ana', 'apellidos': 'Prueba',
          'representante_nif': None, 'representante_nombre': None}


def _notebook(holders):
    _, parcels, ops = _sample_orion_data()
    data = {'AgriFarm': [FARM], 'AgriParcel': parcels, 'AgriParcelOperation': ops}
    loader = holders if callable(holders) else (lambda tenant, ids: holders)
    return notebook_env.build(data, holders={'side_effect': loader})


def test_block_one_names_the_farm_and_its_holder():
    [farm] = _notebook({FARM['id']: HOLDER})['explotaciones']
    assert (farm['nombre'], farm['regepa'], farm['direccion'], farm['titular'], farm['nif_titular']) == \
        ('Finca Uno', 'ES310000000001', 'Camino 2, 31001 Villa (Navarra)', 'Ana Prueba', '12345678Z')
    html = export_notebook_html({'explotaciones': [farm]})
    assert 'Ana Prueba' in html and '12345678Z' in html and 'Camino 2, 31001 Villa (Navarra)' in html
    with zipfile.ZipFile(io.BytesIO(export_notebook_xlsx({'explotaciones': [farm]}))) as z:
        assert 'Explotacion' in z.read('xl/workbook.xml').decode()
        sheets = ''.join(z.read(n).decode() for n in z.namelist() if n.startswith('xl/worksheets/'))
    assert 'Ana Prueba' in sheets and '12345678Z' in sheets


def test_without_a_holder_the_nif_is_empty_never_taken_from_an_id():
    [farm] = _notebook({})['explotaciones']
    assert farm['nif_titular'] == '' and farm['titular'] == '' and '99999999R' not in export_notebook_html({'explotaciones': [farm]})


def test_an_unreadable_holder_table_fails_the_notebook():
    def broken(tenant, ids):
        raise HolderStoreError('holder_store_unavailable')
    with pytest.raises(SourceReadError):
        _notebook(broken)
