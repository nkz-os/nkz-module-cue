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
         patch('app.notebook_aggregator._fetch_record_states', return_value={}), \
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


