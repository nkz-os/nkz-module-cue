"""PND-747/748: treatments of seed and of closed spaces (Reg. (UE) 2023/564 annex rows 3 and 2) in the notebook and
its exports, read from the ledger's legal copy (they have no field operation)."""
import io
import zipfile

from app import exporters
from app import notebook_aggregator as na
from app import siex_records as sr
from tests import notebook_env

T = 'acme'

SEED = {'tipo': 'tratamiento_semilla', 'dia': '2026-12-20', 'producto': 'PRODUCTO X', 'numero_registro': 'ES-00599',
        'dosis': 2.5, 'unidad_dosis': 'L/t', 'cantidad_tratada': 3, 'unidad_cantidad': 't', 'lote': 'LOTE-SEM-1',
        'cultivo_nombre': 'trigo blando', 'cultivo_eppo': 'TRZAX',
        'explotacion': {'nombre': 'Explotacion Ejemplo'}, 'aplicador': {'nombre': 'Ana', 'numero_carne_ropo': 'R-1'},
        'observaciones': 'nota', 'faltan': []}
SPACE = {'tipo': 'espacio_cerrado', 'dia': '2026-12-21', 'producto': 'PRODUCTO X', 'numero_registro': 'ES-00599',
         'dosis': 0.5, 'unidad_dosis': 'L/m3', 'volumen_m3': 800, 'superficie_m2': None,
         'situacion_tierra': 'almacen de grano vacio', 'bbch': None,
         'instalacion': {'tipo': 'Building', 'nombre': 'Almacen 1', 'categoria': ['warehouse']},
         'aplicador': None, 'faltan': ['aplicador']}
GREENHOUSE = dict(SPACE, volumen_m3=None, superficie_m2=1100, unidad_dosis='L/m2', situacion_tierra=None,
                  cultivo_nombre='tomate', cultivo_eppo='LYPES', bbch='65',
                  instalacion={'tipo': 'AgriGreenhouse', 'nombre': 'Invernadero 3', 'area_m2': 1200})


def _rows(*copies):
    """Ledger rows of these legal copies, as the export reads them."""
    return [sr._export_row(dict(notebook_env.record(None), urn=f'u{i}', campos_legales=dict(c, version=1)))
            for i, c in enumerate(copies, 1)]


def test_direct_records_become_rows_of_their_own_blocks():
    seed, spaces = na.direct_record_rows(_rows(SEED, SPACE, GREENHOUSE))
    [s] = seed
    assert (s['fecha'], s['explotacion'], s['cultivo'], s['producto'], s['numero_registro']) == \
        ('2026-12-20', 'Explotacion Ejemplo', 'trigo blando (TRZAX)', 'PRODUCTO X', 'ES-00599')
    assert (s['dosis'], s['cantidad_tratada'], s['lote'], s['aplicador']) == ('2.5 L/t', '3 t', 'LOTE-SEM-1', 'Ana · ROPO R-1')
    store, greenhouse = spaces
    assert (store['instalacion'], store['dimension'], store['dosis'], store['cultivo']) == \
        ('Almacen 1 (almacén)', '800 m³', '0.5 L/m3', 'almacen de grano vacio')
    assert (greenhouse['instalacion'], greenhouse['dimension'], greenhouse['cultivo'], greenhouse['bbch']) == \
        ('Invernadero 3 (invernadero)', '1100 m²', 'tomate (LYPES)', '65')
    assert store['faltan'] == ['aplicador']


def test_only_current_direct_records_are_rows():
    rows = _rows(SEED, SPACE)
    rows[1]['estado_registro'] = 'anulado'
    seed, spaces = na.direct_record_rows(rows)
    assert len(seed) == 1 and spaces == []


def test_the_place_is_its_address_else_its_point_else_nothing():
    address = {'streetAddress': 'Camino 2', 'postalCode': '31001', 'addressLocality': 'Villa', 'addressRegion': 'Navarra'}
    point = {'type': 'Point', 'coordinates': [-1.6, 42.8]}
    assert na.place_text({'direccion': address, 'ubicacion': point}) == 'Camino 2, 31001 Villa (Navarra)'
    assert na.place_text({'direccion': None, 'ubicacion': point}) == '42.8, -1.6'
    assert na.place_text({'nombre': 'Almacen 1'}) == '' and na.place_text(None) == ''
    space = dict(SPACE, instalacion=dict(SPACE['instalacion'], direccion=address), equipo_roma='ROMA-9')
    [seed_row, space_row] = _rows(dict(SEED, explotacion={'nombre': 'E', 'ubicacion': point}), space)
    assert (seed_row['explotacion_direccion'], space_row['instalacion_direccion']) == \
        ('42.8, -1.6', 'Camino 2, 31001 Villa (Navarra)')
    seed, spaces = na.direct_record_rows([seed_row, space_row])
    html = exporters.export_notebook_html({'tratamientos_semilla': seed, 'tratamientos_espacios_cerrados': spaces})
    assert '<td>42.8, -1.6</td>' in html and '<td>Camino 2, 31001 Villa (Navarra)</td>' in html
    assert '<td>ROMA-9</td>' in html


def test_the_exports_print_both_blocks():
    seed, spaces = na.direct_record_rows(_rows(SEED, SPACE))
    nb = {'tratamientos_semilla': seed, 'tratamientos_espacios_cerrados': spaces}
    html = exporters.export_notebook_html(nb)
    assert 'Tratamiento de semillas' in html and 'Tratamiento de espacios cerrados' in html
    assert '<td>LOTE-SEM-1</td>' in html and '<td>3 t</td>' in html and '<td>800 m³</td>' in html
    assert '<td>Almacen 1 (almacén)</td>' in html
    with zipfile.ZipFile(io.BytesIO(exporters.export_notebook_xlsx(nb))) as z:
        names = z.read('xl/workbook.xml').decode()
        sheets = ''.join(z.read(n).decode() for n in z.namelist() if n.startswith('xl/worksheets/'))
    assert 'Trat_Semillas' in names and 'Trat_Espacios' in names
    assert 'LOTE-SEM-1' in sheets and 'Almacen 1' in sheets


def test_without_records_the_sections_still_say_so():
    html = exporters.export_notebook_html({})
    assert 'Tratamiento de semillas' in html and 'Tratamiento de espacios cerrados' in html


def test_large_quantities_print_exactly():
    assert na._amount(5000000, 'semillas') == '5000000 semillas'
    assert na._amount(1234567.5, 'kg') == '1234567.5 kg'
    assert na._amount(0.25, 'L/kg') == '0.25 L/kg'
    assert na._amount(2.0, 't') == '2 t'
