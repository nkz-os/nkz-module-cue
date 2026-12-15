"""PND-581: the PDF, the workbook, the CSV and the JSON of a campaign hold the same register.

A withdrawn record is in the CSV and JSON with its state and never printed as a treatment; finished work nobody
recorded has a table of its own; what a record does not state is printed empty, never taken from the parcel.
"""
import csv
import io
import json
import re
import zipfile
from unittest.mock import patch

import pytest

from app import exporters
from app import siex_records as sr
from app.cue_api import app
from app.orion_client import SourceReadError
from tests import notebook_env as env
from tests.auth_helpers import user_headers

OP = 'urn:ngsi-ld:AgriParcelOperation:acme:'
PARCEL = {'id': 'urn:ngsi-ld:AgriParcel:acme:p1', 'name': 'Parcela Norte', 'area': 10.0}
APPLICATOR = {'id': 1, 'nombre': 'Ana', 'nif': '12345678Z', 'numero_carne_ropo': 'NA-1'}


def _op(name, kind='spraying', status='completed', day='2026-04-15', **over):
    return {'id': OP + name, 'operationType': kind, 'status': status, 'hasAgriParcel': PARCEL['id'],
            'endedAt': f'{day}T08:00:00Z', 'productName': f'PRODUCTO {name}', **over}


def _legal(name, **over):
    return {'producto': f'PRODUCTO {name}', 'parcela_id': PARCEL['id'], 'parcela_nombre': 'Parcela Norte', **over}


def _direct(name, **legal):
    return dict(env.record(None), urn=f'urn:ngsi-ld:AgriPhytosanitary:acme:{name}',
                campos_legales=dict(_legal(name), dia='2026-12-01', version=1, faltan=[], **legal))


LEDGER = [
    env.record(OP + 'current', legal=_legal('current', hora_inicio='09:30', bbch='31', aplicador=APPLICATOR,
                                            recintos_sigpac=['31:1:0:0:1:1:1'], superficie_tratada_ha=5.0)),
    env.record(OP + 'withdrawn', 'anulado', _legal('withdrawn')),
    env.record(OP + 'noarea', legal=_legal('noarea', superficie_tratada_ha=None, faltan=['superficie_tratada_ha'])),
    # Its operation is no longer in the broker: the register still holds it.
    env.record(OP + 'deleted', legal=_legal('deleted')),
    # 31 December at 23:30 at the farm, already 2027 in UTC.
    env.record(OP + 'newyear', legal=_legal('newyear', dia='2026-12-31')),
    env.record(OP + 'lastyear', legal=_legal('lastyear', dia='2025-12-31')),
    env.record(OP + 'use', legal=_legal('use', tipo='uso_semilla_tratada', lote='L-1', siembra_id=OP + 'sow')),
    _direct('seed', tipo='tratamiento_semilla', cantidad_tratada=3, unidad_cantidad='t'),
    _direct('space', tipo='espacio_cerrado', volumen_m3=800, instalacion={'tipo': 'Building', 'nombre': 'Almacen 1'}),
]
BROKER = {'AgriParcel': [PARCEL], 'AgriParcelOperation': [
    _op('current'), _op('withdrawn'), _op('noarea'), _op('newyear', day='2027-01-01'), _op('lastyear', day='2025-12-31'),
    _op('unrecorded'), _op('unfinished', status='ended'), _op('sow', 'sowing'),
    _op('use', 'pesticide', hasSowingOperation=OP + 'sow')]}
# The block of the notebook and the sheet of each kind of record.
PLACES = {'tratamiento': ('3. Tratamientos Fitosanitarios', 'Fitosanitarios'),
          'uso_semilla_tratada': ('Uso de semilla tratada', 'Semilla_Tratada'),
          'tratamiento_semilla': ('Tratamiento de semillas', 'Trat_Semillas'),
          'espacio_cerrado': ('Tratamiento de espacios cerrados', 'Trat_Espacios')}


def _html_rows(html, title):
    block = re.split(r'<h[23]>', html.split(f'>{title}<', 1)[1], maxsplit=1)[0]
    return [re.findall(r'<td>(.*?)</td>', tr, re.S) for tr in re.findall(r'<tr>(.*?)</tr>', block, re.S)][1:]


def _html_column(html, title, name):
    block = html.split(f'>{title}<', 1)[1]
    return re.findall(r'<th>(.*?)</th>', block.split('</thead>', 1)[0]).index(name)


def _sheet_rows(xlsx, name):
    with zipfile.ZipFile(io.BytesIO(xlsx)) as z:
        names = re.findall(r'<sheet name="([^"]+)"', z.read('xl/workbook.xml').decode())
        xml = z.read(f'xl/worksheets/sheet{names.index(name) + 1}.xml').decode()
    return [[a or b for a, b in re.findall(r'<c [^>]*>(?:<is><t>(.*?)</t></is>|<v>(.*?)</v>)</c>', row, re.S)]
            for row in re.findall(r'<row [^>]*>(.*?)</row>', xml, re.S)]


@pytest.fixture
def outputs(monkeypatch):
    nb = env.build(BROKER, LEDGER)
    app.config['TESTING'] = True
    out = {'nb': nb, 'html': exporters.export_notebook_html(nb), 'xlsx': exporters.export_notebook_xlsx(nb)}
    states = {r['operation_urn']: r['estado'] for r in LEDGER}
    with patch('app.siex_records.export_register', side_effect=lambda t, a, b: env.export(LEDGER, a, b)), \
         patch('app.siex_records._fetch_record_states',
               side_effect=lambda t, e, urns: {u: states[u] for u in urns if u in states}), \
         patch('app.orion_client.query_entities', side_effect=lambda t, *a: (200, BROKER.get(t, []))), \
         app.test_client() as client:
        for fmt in ('csv', 'json'):
            r = client.get(f'/api/modules/cue/registro-fitosanitario/export?formato={fmt}&campana=2026',
                           headers=user_headers(monkeypatch, tenant='acme'))
            assert r.status_code == 200
            out[fmt] = r.get_data(as_text=True)
    return out


def _csv(outputs, kind, state='vigente'):
    rows = csv.DictReader(io.StringIO(outputs['csv'].lstrip('﻿')), delimiter=';')
    return [r for r in rows if r['tipo_registro'] == kind and r['estado_registro'] == state]


@pytest.mark.parametrize('kind', PLACES)
def test_every_output_holds_the_same_current_records(outputs, kind):
    title, sheet = PLACES[kind]
    expected = sorted(r['producto'] for r in _csv(outputs, kind))
    assert expected  # never an empty comparison
    in_json = [r['producto'] for r in json.loads(outputs['json'])['registros']
               if r['tipo_registro'] == kind and r['estado_registro'] == 'vigente']
    assert sorted(in_json) == expected

    def products(rows, column):
        return sorted(row[column] for row in rows)
    html = _html_rows(outputs['html'], title)
    head, *cells = _sheet_rows(outputs['xlsx'], sheet)
    assert products(html, _html_column(outputs['html'], title, 'Producto')) == expected
    assert products(cells, head.index('Producto')) == expected


def test_a_withdrawn_record_is_in_the_csv_and_only_counted_in_the_notebook(outputs):
    assert [r['producto'] for r in _csv(outputs, 'tratamiento', 'anulado')] == ['PRODUCTO withdrawn']
    assert 'PRODUCTO withdrawn' not in outputs['html'] and 'Registros anulados en la campaña: 1' in outputs['html']
    assert all('PRODUCTO withdrawn' not in row for name in ('Fitosanitarios', 'Sin_Registrar')
               for row in _sheet_rows(outputs['xlsx'], name))


def test_finished_work_nobody_recorded_has_its_own_table(outputs):
    rows = _html_rows(outputs['html'], 'Sin registrar en el CUE: no forman parte del registro')
    assert [(r[2], r[4]) for r in rows] == [('PRODUCTO unfinished', 'Terminado, sin completar'),
                                            ('PRODUCTO unrecorded', 'Completado, sin registrar')]
    assert len(_sheet_rows(outputs['xlsx'], 'Sin_Registrar')) == 1 + len(rows)
    assert 'PRODUCTO unrecorded' not in str(_html_rows(outputs['html'], PLACES['tratamiento'][0]))
    body = json.loads(outputs['json'])
    assert len(body['sin_registrar']) + len(body['sin_completar']) == len(rows)


def test_an_area_the_record_lacks_is_empty_and_flagged_never_the_parcels(outputs):
    [row] = [r for r in _html_rows(outputs['html'], PLACES['tratamiento'][0]) if r[3] == 'PRODUCTO noarea']
    assert row[7] == ''
    head, *cells = _sheet_rows(outputs['xlsx'], 'Fitosanitarios')
    [cell] = [c for c in cells if c[3] == 'PRODUCTO noarea']
    assert cell[head.index('Sup_Tratada_ha')] == '' and cell[head.index('Total')] == ''
    assert any('superficie tratada' in i['mensaje'] for i in outputs['nb']['incidencias'])


def test_a_treatment_prints_the_annex_fields(outputs):
    [row] = [r for r in _html_rows(outputs['html'], PLACES['tratamiento'][0]) if r[3] == 'PRODUCTO current']
    assert row[0] == '2026-04-15 09:30' and row[1] == 'Parcela Norte · 31:1:0:0:1:1:1' and row[2] == 'BBCH 31'
    assert row[6] == '1.2 L/ha · total 6 L' and row[9] == 'Ana · NIF 12345678Z · ROPO NA-1'


def test_the_campaign_is_the_day_at_the_farm(outputs):
    assert 'PRODUCTO newyear' in outputs['html'] and 'PRODUCTO lastyear' not in outputs['html']


def test_an_unreadable_register_gives_no_notebook():
    with patch.object(env, 'export', side_effect=sr.RecordError(503, 'ledger_unavailable')):
        with pytest.raises(SourceReadError) as e:
            env.build(BROKER, LEDGER)
    assert e.value.entity_type == 'cue_registro_siex'


@pytest.mark.parametrize('change,state', [({'version': 3}, 'DESFASADA'), ({'campos_legales': None}, 'AUSENTE')])
def test_a_current_record_without_an_up_to_date_copy_is_printed_and_flagged(change, state):
    snapshot = {'name': {'value': 'PRODUCTO old'}, 'dt': {'value': '2026-04-15'}, 'hasAgriParcel': {'object': PARCEL['id']}}
    nb = env.build(BROKER, [dict(env.record(OP + 'current', legal=_legal('old'), snapshot=snapshot), **change)])
    [row] = nb['tratamientos_fitosanitarios']
    assert (row['producto'], row['fecha'], row['parcela_nombre']) == ('PRODUCTO old', '2026-04-15', 'Parcela Norte')
    assert f'COPIA_LEGAL_{state}' in [i['codigo'] for i in nb['incidencias']]


def test_free_text_is_never_a_formula_in_the_workbook():
    nb = env.build(BROKER, [env.record(OP + 'current', legal=_legal('current', observaciones='=1+1', plaga='@SUM(A1)'))])
    with zipfile.ZipFile(io.BytesIO(exporters.export_notebook_xlsx(nb))) as z:
        xml = z.read('xl/worksheets/sheet4.xml').decode()
    # An inline string is text to a spreadsheet, whatever it starts with; only an <f> element is a formula.
    assert re.search(r't="inlineStr"><is><t>=1\+1</t>', xml) and re.search(r't="inlineStr"><is><t>@SUM\(A1\)</t>', xml)
    assert '<f>' not in xml


def test_notices_are_worked_out_on_reading_and_hold_nothing_back():
    row = env.record(OP + 'x', legal=dict(plaga=None, cultivo_nombre='Trigo', cultivo_eppo=None), validacion_estado='valido')
    assert sr._export_row(row)['avisos_registro'] == ['plaga', 'cultivo_sin_eppo']
    assert sr.not_submittable(row) == []  # `faltan` alone holds a submission back
    assert sr._export_row(env.record(OP + 'x', legal={'cultivo_nombre': 'Trigo', 'cultivo_eppo': 'TRZAX'}))['avisos_registro'] is None
    seed = _direct('seed', tipo='tratamiento_semilla')
    seed['campos_legales'].update(plaga=None, equipo_roma=None)
    assert sr._export_row(seed)['avisos_registro'] == ['plaga', 'equipo']
    seed['campos_legales'].update(plaga='Carbon', equipo_descripcion='Mezcladora')  # no ROMA number, but identified
    assert sr._export_row(seed)['avisos_registro'] is None
