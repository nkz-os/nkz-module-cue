"""PND-587: the SIGPAC reference is never the land category."""
import io
import zipfile
from unittest.mock import patch

import pytest

from app import notebook_aggregator as na
from app.exporters import export_notebook_html, export_notebook_xlsx
from tests.test_block_b_notebook_and_maestros import _sample_orion_data

SPRAY = 'urn:ngsi-ld:AgriParcelOperation:acme:op-spray'
LEGAL = {'eficacia': 'fair', 'observaciones': 'Repetir en 10 días',
         'asesor': {'nombre': 'Ana Asesora', 'nif': '12345678Z', 'numero_carne_ropo': 'NA-ASE-1'}}


def _notebook(parcels=None, ops=None, copies=None):
    farms, sample_parcels, sample_ops = _sample_orion_data()
    data = {'AgriFarm': farms, 'AgriParcel': parcels if parcels is not None else sample_parcels,
            'AgriParcelOperation': ops if ops is not None else sample_ops}
    with patch('app.orion_client.query_entities', side_effect=lambda t, *a: (200, data.get(t, []))), \
         patch('app.notebook_aggregator._fetch_legal_masters', return_value=([], [])), \
         patch('app.notebook_aggregator.load_holders', return_value={}), \
         patch('app.notebook_aggregator._fetch_record_states', return_value={}), \
         patch('app.notebook_aggregator._fetch_direct_records', return_value=[]), \
         patch('app.notebook_aggregator._fetch_record_copies',
               side_effect=lambda tenant, urns: {u: c for u, c in (copies or {}).items() if u in urns}), \
         patch('app.notebook_aggregator.fetch_fast_plan_summary', return_value=None):
        return na.build_campaign_notebook('acme', 2026, vulnerable_zone=False)


# --- PND-587 ---------------------------------------------------------------------------------------

def test_the_land_category_is_never_printed_as_the_sigpac_reference():
    _, parcels, _ = _sample_orion_data()
    parcels[0]['category'] = 'arable'
    assert _notebook(parcels=parcels)['parcelas'][0]['sigpac'] == ''
    # Control: a real reference is printed.
    parcels[0]['sigpacReference'] = '31:12:0:0:2:1519:1'
    assert _notebook(parcels=parcels)['parcelas'][0]['sigpac'] == '31:12:0:0:2:1519:1'




# --- PND-770 ---------------------------------------------------------------------------------------

ENCLOSURES = [{'reference': '31:125:0:0:3:536:1', 'overlapAreaHa': 3.5, 'sigpacUse': 'FO'},
              {'reference': '31:125:0:0:2:789:1', 'overlapAreaHa': 7.7, 'sigpacUse': 'TA'}]


def test_the_sigpac_references_computed_from_the_geometry_are_printed():
    _, parcels, _ = _sample_orion_data()
    parcels[0]['sigpacEnclosures'] = {'type': 'Property', 'value': ENCLOSURES}
    parcels[0]['category'] = 'arable'
    nb = _notebook(parcels=parcels)
    assert nb['parcelas'][0]['sigpac'] == '31:125:0:0:2:789:1, 31:125:0:0:3:536:1'
    assert '31:125:0:0:2:789:1, 31:125:0:0:3:536:1' in export_notebook_html(nb)
    # A declared reference rules, as in the legal copy.
    parcels[0]['sigpacReference'] = '31:12:0:0:2:1519:1'
    assert _notebook(parcels=parcels)['parcelas'][0]['sigpac'] == '31:12:0:0:2:1519:1'


def test_sowing_type_and_method_print_in_spanish_and_unknown_values_pass_through():
    from app.exporters import operation_text, sowing_method_text
    assert operation_text('sowing') == 'Siembra' and operation_text('tillage') == 'Labor'
    assert operation_text('harvesting') == 'Cosecha'
    assert sowing_method_text('direct') == 'Siembra directa'
    assert sowing_method_text('conventional') == 'Siembra tradicional'
    assert sowing_method_text('strip-till') == 'strip-till' and sowing_method_text('') == ''
    nb = {'siembras_y_labores': [{'fecha': '2026-12-12', 'parcela_nombre': 'P1', 'tipo': 'sowing',
                                  'detalle': 'TRZDU', 'metodo_siembra': 'direct', 'semilla_tratada': []}],
          'cosechas': [{'fecha': '2026-07-01', 'parcela_nombre': 'P1', 'tipo': 'harvesting', 'cultivo': 'TRZDU'}]}
    html = export_notebook_html(nb)
    assert 'Siembra directa' in html and '<td>sowing</td>' not in html and '<td>direct</td>' not in html
    assert 'Cosecha' in html and '<td>harvesting</td>' not in html
    with zipfile.ZipFile(io.BytesIO(export_notebook_xlsx(nb))) as z:
        sheets = ''.join(z.read(n).decode() for n in z.namelist() if n.startswith('xl/worksheets/'))
    assert 'Siembra directa' in sheets and '>sowing<' not in sheets and '>direct<' not in sheets
