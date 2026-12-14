"""PND-738: the notebook prints the efficacy, the observations and the adviser the record holds."""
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


# --- PND-738 ---------------------------------------------------------------------------------------

def test_a_treatment_prints_the_evaluation_and_adviser_of_its_current_record():
    nb = _notebook(copies={SPRAY: {'estado': 'vigente', 'campos_legales': LEGAL}})
    t = nb['tratamientos_fitosanitarios'][0]
    assert t['registro_siex'] == 'vigente'
    assert (t['eficacia'], t['observaciones']) == ('Regular', 'Repetir en 10 días')
    assert t['asesor'] == 'Ana Asesora · NIF 12345678Z · ROPO NA-ASE-1'
    html = export_notebook_html(nb)
    for text in ('Eficacia', 'Observaciones', 'Asesor', 'Regular', 'Repetir en 10 días', 'Ana Asesora'):
        assert text in html
    with zipfile.ZipFile(io.BytesIO(export_notebook_xlsx(nb))) as zf:
        sheet = zf.read('xl/worksheets/sheet4.xml').decode('utf-8')
    for text in ('Eficacia', 'Observaciones', 'Asesor', 'Regular', 'Repetir en 10 días', 'Ana Asesora'):
        assert text in sheet


def test_without_a_current_record_the_operation_values_stand():
    _, _, ops = _sample_orion_data()
    ops[0].update({'efficacy': 'good', 'notes': 'Sin viento', 'advisorRopo': 'NA-OLD'})
    # A withdrawn record is not the register any more: its copy is not printed.
    t = _notebook(ops=ops, copies={SPRAY: {'estado': 'anulado', 'campos_legales': LEGAL}})['tratamientos_fitosanitarios'][0]
    assert (t['eficacia'], t['observaciones'], t['asesor']) == ('Buena', 'Sin viento', 'NA-OLD')
    assert t['registro_siex'] == 'anulado'
    t = _notebook(ops=ops)['tratamientos_fitosanitarios'][0]
    assert (t['eficacia'], t['observaciones'], t['asesor'], t['registro_siex']) == ('Buena', 'Sin viento', 'NA-OLD', 'pendiente')


def test_an_unregistered_treatment_is_still_flagged_pending():
    nb = _notebook()
    assert any(i['codigo'] == 'PENDIENTE_REGISTRAR' and i['bloque'] == 'tratamientos_fitosanitarios'
               for i in nb['incidencias'])
    nb = _notebook(copies={SPRAY: {'estado': 'vigente', 'campos_legales': {}}})
    assert not any(i['codigo'] == 'PENDIENTE_REGISTRAR' and i['bloque'] == 'tratamientos_fitosanitarios'
                   for i in nb['incidencias'])
