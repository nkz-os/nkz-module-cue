"""Treated seed uses as rows of their own in the notebook (Orden APA/204/2023 annex II §II.3; RD 1311/2012 annex III
part I.B.e), besides the sowing's column. Only what the register holds is printed: the sown area and the kind of
seed treatment the annex lists are not captured yet."""
import io
import zipfile

from app import exporters
from app import notebook_aggregator as na
from tests.test_treated_seed import SOWING, T, USE, build, use_op


def _sowing_row(op_id=SOWING):
    return {'operation_id': op_id, 'tipo': 'sowing', 'parcela_nombre': 'P1', 'lote_semilla': 'L-live',
            'cantidad_semilla_kg': 175.0}


def test_each_recorded_use_is_a_row_with_the_register_data(monkeypatch):
    legal = build()
    monkeypatch.setattr(na, '_fetch_record_copies', lambda t, urns: {USE: {'estado': 'vigente', 'campos_legales': legal}})
    rows = [_sowing_row()]
    [use] = na._attach_seed_uses(T, rows, [use_op()], [])
    assert (use['fecha'], use['producto'], use['numero_registro'], use['lote'], use['cantidad_kg'], use['registro_siex']) == \
        (legal['dia'], 'HILEO NT', 'ES-00599', 'L-2026-11', 180.0, 'vigente')
    assert use['parcela_nombre'] == (legal.get('parcela_nombre') or 'P1')
    assert use['cultivo'] == na.crop_text(legal.get('cultivo_nombre'), legal.get('cultivo_eppo'), legal.get('cultivo_variedad'))
    # The sowing keeps its column.
    assert rows[0]['semilla_tratada'][0]['producto'] == 'HILEO NT'


def test_a_withdrawn_use_is_not_a_row_and_an_unrecorded_one_is_pending(monkeypatch):
    legal = build()
    monkeypatch.setattr(na, '_fetch_record_copies', lambda t, urns: {USE: {'estado': 'anulado', 'campos_legales': legal}})
    assert na._attach_seed_uses(T, [_sowing_row()], [use_op()], []) == []
    monkeypatch.setattr(na, '_fetch_record_copies', lambda t, urns: {})
    [use] = na._attach_seed_uses(T, [_sowing_row()], [use_op()], [])
    # Without a record: the operation's own day and the sowing's lot and kilograms, marked pending.
    assert (use['fecha'], use['lote'], use['cantidad_kg'], use['registro_siex'], use['parcela_nombre']) == \
        ('2026-11-20', 'L-live', 175.0, 'pendiente', 'P1')


def test_a_use_whose_sowing_is_not_in_the_campaign_is_still_a_row(monkeypatch):
    monkeypatch.setattr(na, '_fetch_record_copies', lambda t, urns: {})
    incid = []
    usos = na._attach_seed_uses(T, [], [use_op()], incid)
    assert len(usos) == 1 and 'USO_SEMILLA_SIN_SIEMBRA' in [i['codigo'] for i in incid]


def test_the_exports_print_the_seed_table():
    nb = {'usos_semilla_tratada': [{'fecha': '2026-11-20', 'parcela_nombre': 'P1', 'cultivo': 'TRZDU',
                                    'producto': 'HILEO NT', 'numero_registro': 'ES-00599', 'lote': 'L-2026-11',
                                    'cantidad_kg': 180.0, 'registro_siex': 'vigente'}]}
    html = exporters.export_notebook_html(nb)
    assert 'Uso de semilla tratada' in html and '<td>HILEO NT</td>' in html and '<td>L-2026-11</td>' in html
    assert '<td>Registrado</td>' in html
    with zipfile.ZipFile(io.BytesIO(exporters.export_notebook_xlsx(nb))) as z:
        names = z.read('xl/workbook.xml').decode()
        sheets = ''.join(z.read(n).decode() for n in z.namelist() if n.startswith('xl/worksheets/'))
    assert 'Semilla_Tratada' in names and 'HILEO NT' in sheets and 'L-2026-11' in sheets


def test_without_uses_the_section_says_so():
    assert 'Uso de semilla tratada' in exporters.export_notebook_html({})
