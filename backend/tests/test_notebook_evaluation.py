"""PND-738: the notebook prints the efficacy, the observations and the adviser the record holds."""
import io
import zipfile

from app.exporters import export_notebook_html, export_notebook_xlsx
from tests import notebook_env
from tests.test_block_b_notebook_and_maestros import _sample_orion_data

SPRAY = 'urn:ngsi-ld:AgriParcelOperation:acme:op-spray'
LEGAL = {'eficacia': 'fair', 'observaciones': 'Repetir en 10 días',
         'asesor': {'nombre': 'Ana Asesora', 'nif': '12345678Z', 'numero_carne_ropo': 'NA-ASE-1'}}


def _notebook(ops=None, ledger=()):
    farms, parcels, sample_ops = _sample_orion_data()
    return notebook_env.build({'AgriFarm': farms, 'AgriParcel': parcels,
                               'AgriParcelOperation': sample_ops if ops is None else ops}, ledger)


# --- PND-738 ---------------------------------------------------------------------------------------

def test_a_treatment_prints_the_evaluation_and_adviser_of_its_current_record():
    nb = _notebook(ledger=[notebook_env.record(SPRAY, legal=LEGAL)])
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


def test_the_operation_never_completes_what_its_record_lacks():
    _, _, ops = _sample_orion_data()
    ops[0].update({'efficacy': 'good', 'notes': 'Sin viento', 'advisorRopo': 'NA-OLD'})
    [t] = _notebook(ops, [notebook_env.record(SPRAY)])['tratamientos_fitosanitarios']
    assert (t['eficacia'], t['observaciones'], t['asesor']) == ('', '', '')


def test_an_unregistered_treatment_is_flagged_pending():
    def flagged(nb):
        return [i['bloque'] for i in nb['incidencias'] if i['codigo'] == 'PENDIENTE_REGISTRAR']
    assert 'tratamientos_fitosanitarios' in flagged(_notebook())
    assert 'tratamientos_fitosanitarios' not in flagged(_notebook(ledger=[notebook_env.record(SPRAY)]))
    # A withdrawn record was recorded: nothing is pending.
    assert 'tratamientos_fitosanitarios' not in flagged(_notebook(ledger=[notebook_env.record(SPRAY, 'anulado')]))
