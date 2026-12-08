"""The treatment verdict against a real MAPA catalogue (migrations 001-011, loaded by the loader).

One test per row of the frozen contract (phase A v3 + its four adjustments), each with a negative
control. Skipped unless CUE_TEST_POSTGRES_URL (module role) and CUE_TEST_POSTGRES_ADMIN_URL are
set: local containers only, never a shared or production service.
"""

import os
from datetime import date

import psycopg2
import pytest

from app.etl import mapa_catalog as mc
from app.rules import engine
from tests.mapa_fixtures import (CROPS, GARLIC, SMALL, WHEAT, WINTER_CEREALS, cex_product, exports,
                                 registry_product, uso)

PG = os.getenv('CUE_TEST_POSTGRES_URL')
ADMIN = os.getenv('CUE_TEST_POSTGRES_ADMIN_URL')
pytestmark = pytest.mark.skipif(not (PG and ADMIN), reason='live PostgreSQL not configured')

V1, V2 = '2026-12-04T00:00:00', '2026-12-11T00:00:00'
DAY = date(2026, 12, 5)  # after the first load


@pytest.fixture(autouse=True)
def catalogue(monkeypatch):
    admin = psycopg2.connect(ADMIN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('TRUNCATE cue_producto_ropo, cue_producto_ropo_uso, cue_cultivo_mapa, cue_catalogo_carga')
    admin.close()
    monkeypatch.setattr(engine, '_get_pg_conn', lambda: psycopg2.connect(PG))


SOFT_WHEAT = '0102020101000000'    # below wheat, same EPPO code (species + group in the MAPA list)
LUPIN, LUPIN_FORAGE = '0102030100000000', '0102030200000000'  # siblings sharing an EPPO code
WHEAT_GRAIN = '0213010000000000'  # the harvested product, same EPPO code as the growing crop
CROPS_PLUS = CROPS + [
    {'NombreComun': 'Trigo blando', 'NombreLatin': 'Triticum aestivum', 'TipoCultivo': 'Vegetal',
     'CodigoEppo': 'TRZAX', 'CodigoCultivo': SOFT_WHEAT},
    {'NombreComun': 'Altramuz', 'NombreLatin': 'Lupinus albus', 'TipoCultivo': 'Vegetal',
     'CodigoEppo': 'LUPAL', 'CodigoCultivo': LUPIN},
    {'NombreComun': 'Altramuz forrajero', 'NombreLatin': 'Lupinus albus', 'TipoCultivo': 'Vegetal',
     'CodigoEppo': 'LUPAL', 'CodigoCultivo': LUPIN_FORAGE},
    {'NombreComun': 'Granos de trigo', 'NombreLatin': None, 'TipoCultivo': 'Producto  ',
     'CodigoEppo': 'TRZAX', 'CodigoCultivo': WHEAT_GRAIN},
]


def load(fecha=V1, cex=None, registry=None, crops=None, **kw):
    conn = psycopg2.connect(PG)
    try:
        return mc.load(conn, mc.parse(exports(fecha, cex=cex, registry=registry, crops=crops), **SMALL), **kw)
    finally:
        conn.close()


def judge(numero='ES-00001', dosis=11.5, unidad='Kg/ha', eppo='TRZAX', nombre=None, plaga='Caracoles', day=DAY,
          cosecha=None):
    return engine.assess_tratamiento(numero, dosis, eppo, nombre, plaga, day, fecha_cosecha=cosecha,
                                     fecha_registro=day, unidad_dosis=unidad)


def state(v):
    return v['estado'], v['causa']


def rules(items):
    return [i['rule'] for i in items]


def one_product(usos, num='ES-00001', estado='Vigente', limite='', **datos):
    """A catalogue with a single product (plus the registry rows the parser needs)."""
    product = cex_product(num, 'PRODUCTO A', usos, estado=estado, limite=limite)
    product['DATOSPRODUCTO'].update(datos)
    # An authorised filler: the parser refuses an export without authorised products.
    filler = cex_product('ES-09999', 'RELLENO', [uso()])
    registry = [registry_product(num, 'PRODUCTO A', estado=estado), registry_product('ES-09999', 'RELLENO')]
    return {'cex': [product, filler], 'registry': registry}


# --- not judged before anything is known ------------------------------------------------------

def test_no_registry_number_is_not_validated():
    assert state(judge(numero='  ')) == ('no_validado', 'sin_numero_registro')


def test_empty_catalogue_is_not_validated():
    assert state(judge()) == ('no_validado', 'catalogo_vacio')
    load()
    assert judge()['estado'] == 'valido'  # control: the same treatment once a catalogue is loaded


def test_a_treatment_before_the_first_load_is_not_validated_with_a_hint():
    load()
    v = judge(day=date(2026, 12, 3))
    assert state(v) == ('no_validado', 'catalogo_posterior')
    assert v['avisos'][0]['rule'] == 'catalogo_actual' and v['avisos'][0]['estado'] == 'valido'
    assert judge(day=date(2026, 12, 4))['estado'] == 'valido'  # control: on the load day it is judged


def test_unknown_registry_number_is_not_validated_and_numbers_are_normalised():
    load()
    assert state(judge(numero='ES-99999')) == ('no_validado', 'registro_no_encontrado')
    assert judge(numero='es 00001')['estado'] == 'valido'  # control: same product, other spelling


def test_rows_not_loaded_from_the_mapa_are_ignored():
    load()
    admin = psycopg2.connect(ADMIN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("INSERT INTO cue_producto_ropo (numero_registro, nombre_comercial, estado, fecha_inicio_validez) "
                    "VALUES ('ES-77777', 'Manual', 'autorizado', '2000-01-01')")
    admin.close()
    assert state(judge(numero='ES-77777')) == ('no_validado', 'registro_no_encontrado')


# --- product state on the treatment day -------------------------------------------------------

def test_a_treatment_before_the_registration_date_is_not_valid():
    load(**one_product([uso()], Fecha_Registro='2027-01-10T00:00:00'))
    v = judge()
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['producto_autorizado']
    assert judge(day=date(2027, 1, 11))['estado'] == 'valido'  # control: after registration


def test_a_cancelled_product_within_its_sale_limit_is_judged():
    load(**one_product([uso()], estado='Cancelado', limite='2026/12/31'))
    assert judge()['estado'] == 'valido'


def test_a_cancelled_product_in_its_use_grace_period_is_not_validated():
    load(**one_product([uso()], estado='Cancelado', limite='2026/12/01'))
    assert state(judge()) == ('no_validado', 'periodo_gracia_uso')


def test_a_cancelled_product_past_its_use_grace_period_is_not_valid():
    load(**one_product([uso()], estado='Cancelado', limite='2025/12/04'))
    v = judge()
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['producto_autorizado']
    assert v['motivos'][0]['fecha_fin_uso'] == '2026-12-04'
    assert judge(day=date(2026, 12, 4))['estado'] == 'no_validado'  # control: the last day of grace


def test_a_cancelled_product_without_sale_limit_is_not_validated():
    load(**one_product([uso()], estado='Cancelado', limite=''))
    assert state(judge()) == ('no_validado', 'fecha_limite_venta_ausente')


def test_a_suspended_product_is_not_validated():
    load(**one_product([uso()], estado='Suspendido'))
    assert state(judge()) == ('no_validado', 'producto_suspendido')


def test_a_product_without_loaded_uses_is_never_refused():
    # One authorised product out of the CEX is tolerated only among enough others (loader guard).
    nums = ['ES-00001'] + [f'ES-0100{i}' for i in range(10)]
    cex = [cex_product(n, 'PRODUCTO', [uso()]) for n in nums]
    registry = [registry_product(n, 'PRODUCTO') for n in nums] + [registry_product('22222', 'PRODUCTO D')]
    load(cex=cex, registry=registry)
    assert state(judge(numero='22222')) == ('no_validado', 'usos_no_cargados')
    assert judge()['estado'] == 'valido'  # control


# --- crop -------------------------------------------------------------------------------------

def test_no_crop_is_not_validated():
    load()
    assert state(judge(eppo=None)) == ('no_validado', 'sin_cultivo')


def test_a_crop_the_mapa_does_not_list_is_not_validated():
    load()
    assert state(judge(eppo='ZEAMX', nombre='Maíz')) == ('no_validado', 'cultivo_no_mapeado')


def test_the_crop_is_found_by_name_without_an_eppo_match():
    load()
    assert judge(eppo=None, nombre='  TRIGO ')['estado'] == 'valido'
    assert judge(eppo='XXXXX', nombre='trigo')['estado'] == 'valido'


def test_a_use_on_a_crop_group_applies_to_its_crops():
    load()
    v = judge(numero='12345', dosis=1.0, unidad='L/ha', plaga='dicotiledoneas')
    assert v['estado'] == 'valido'


def test_a_product_without_any_use_for_the_crop_or_its_groups_is_not_valid():
    load()
    v = judge(numero='12345', dosis=1.0, unidad='l/ha', eppo=None, nombre='Ajo', plaga='Dicotiledóneas')
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['producto_autorizado_cultivo']


def test_uses_only_on_a_more_specific_crop_are_ambiguous():
    load()
    v = judge(eppo='NNNGS')  # the cereal group; product A is authorised on wheat only
    assert state(v) == ('no_validado', 'cultivo_ambiguo')


def test_an_eppo_code_on_a_crop_and_its_group_is_judged_on_the_crop():
    load(crops=CROPS_PLUS)  # TRZAX names wheat and soft wheat; product A has a use on wheat
    assert judge()['estado'] == 'valido'


def test_a_treatment_is_on_the_growing_crop_not_on_the_harvested_product():
    load(crops=CROPS_PLUS)  # TRZAX also names the stored grain, on which product A has no use
    assert judge()['estado'] == 'valido'
    post = one_product([uso(WHEAT_GRAIN, 'Granos de trigo')])  # a post-harvest use only
    load(V2, crops=CROPS_PLUS, max_drop=0.9, **post)
    v = judge(day=date(2026, 12, 12))
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['producto_autorizado_cultivo']


def test_an_eppo_code_on_sibling_crops_needs_a_use_on_each():
    one = one_product([uso(LUPIN_FORAGE, 'Altramuz forrajero')])
    load(crops=CROPS_PLUS, **one)
    assert state(judge(eppo='LUPAL')) == ('no_validado', 'cultivo_ambiguo')
    both = one_product([uso(LUPIN, 'Altramuz'), uso(LUPIN_FORAGE, 'Altramuz forrajero')])
    load(V2, crops=CROPS_PLUS, max_drop=0.9, **both)
    assert judge(eppo='LUPAL', day=date(2026, 12, 12))['estado'] == 'valido'  # control: both covered


def test_sibling_crops_need_the_use_for_the_pest_on_each():
    # Lupin holds the pest, its forage form only another one: the treated sibling may lack it.
    one = one_product([uso(LUPIN, 'Altramuz'), uso(LUPIN_FORAGE, 'Altramuz forrajero', agente='Pulgones')])
    load(crops=CROPS_PLUS, **one)
    assert state(judge(eppo='LUPAL')) == ('no_validado', 'cultivo_ambiguo')
    assert state(judge(eppo=None, nombre='Altramuz')) == ('valido', None)  # control: the crop is named


def test_rows_on_the_crop_and_on_its_group_share_one_dose_pool():
    rows = [uso(WHEAT, 'Trigo', dmin=1.0, dmax=2.0), uso(WINTER_CEREALS, 'Cereales', dmin=1.0, dmax=3.0)]
    load(**one_product(rows))
    assert judge(dosis=2.0)['estado'] == 'valido'
    assert state(judge(dosis=2.5)) == ('no_validado', 'uso_ambiguo')
    assert judge(dosis=3.5)['estado'] == 'no_valido'


# --- pest -------------------------------------------------------------------------------------

def test_no_pest_is_not_validated_with_the_crop_maxima():
    load()
    v = judge(plaga='')
    assert state(v) == ('no_validado', 'sin_plaga')
    assert v['avisos'][0]['rule'] == 'dosis_maxima_cultivo' and v['avisos'][0]['valores'] == ['11.5 Kg/ha']


def test_a_pest_the_uses_do_not_name_is_not_validated():
    load()
    assert state(judge(plaga='Pulgón')) == ('no_validado', 'plaga_no_mapeada')
    assert judge(plaga=' CARACOLES ')['estado'] == 'valido'  # control: case and spacing


def pests(v):
    return [a['valores'] for a in v['avisos'] if a['rule'] == 'plagas_cultivo']


def test_without_a_pest_the_verdict_names_the_pests_the_crop_uses_accept():
    rows = [uso(agente='Caracoles'), uso(WINTER_CEREALS, 'Cereales', agente='Pulgones'),
            uso(agente='caracoles'), uso(GARLIC, 'Ajo', agente='Mildiu')]
    load(**one_product(rows))
    v = judge(plaga='')
    assert state(v) == ('no_validado', 'sin_plaga')
    # The crop and its group, once per folded name, in MAPA's spelling; garlic's pest is not offered.
    assert pests(v) == [['Caracoles', 'Pulgones']]
    for name in pests(v)[0]:  # every offered name is one the engine accepts
        assert judge(plaga=name)['causa'] not in ('plaga_no_mapeada', 'cultivo_ambiguo', 'sin_plaga')
    assert state(judge(plaga='Mildiu')) == ('no_validado', 'plaga_no_mapeada')  # control: garlic only


def test_an_unmapped_pest_also_gets_the_accepted_names():
    load()
    v = judge(plaga='Pulgón')
    assert state(v) == ('no_validado', 'plaga_no_mapeada')
    assert pests(v) == [['Caracoles']]
    assert pests(judge(plaga='Caracoles')) == []  # control: a matched pest needs no list


def test_a_pest_held_by_only_one_sibling_crop_is_not_offered():
    one = one_product([uso(LUPIN, 'Altramuz', agente='Caracoles'),
                       uso(LUPIN_FORAGE, 'Altramuz forrajero', agente='Caracoles'),
                       uso(LUPIN_FORAGE, 'Altramuz forrajero', agente='Pulgones')])
    load(crops=CROPS_PLUS, **one)
    v = judge(eppo='LUPAL', plaga='')
    assert pests(v) == [['Caracoles']]  # Pulgones would come back cultivo_ambiguo
    assert state(judge(eppo='LUPAL', plaga='Pulgones')) == ('no_validado', 'cultivo_ambiguo')


# --- dose (adjustment 3) ----------------------------------------------------------------------

def test_a_dose_over_the_maximum_is_not_valid():
    load()
    v = judge(dosis=11.6)
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['dosis_legal']
    assert judge(dosis=11.5, unidad='kg/ha')['estado'] == 'valido'  # control: at the maximum


def test_a_dose_in_another_unit_is_not_validated():
    load()
    assert state(judge(unidad='L/ha')) == ('no_validado', 'unidad_no_comparable')


def test_an_empty_unit_on_both_sides_proves_nothing():
    load(**one_product([uso(unidad='')]))
    assert state(judge(unidad=None)) == ('no_validado', 'unidad_no_comparable')
    assert state(judge(unidad='')) == ('no_validado', 'unidad_no_comparable')


def test_a_missing_dose_is_not_validated():
    load()
    assert state(judge(dosis=None)) == ('no_validado', 'sin_dosis')


def test_a_single_dose_written_as_min_is_the_maximum():
    load(**one_product([uso(dmin=1.25, dmax=0.0, unidad='l/ha')]))
    assert judge(dosis=1.25, unidad='L/ha')['estado'] == 'valido'
    assert judge(dosis=1.3, unidad='L/ha')['estado'] == 'no_valido'


def test_a_use_without_any_maximum_is_not_validated():
    load(**one_product([uso(dmin=0.0, dmax=0.0)]))
    assert state(judge(dosis=1.0)) == ('no_validado', 'dosis_maxima_desconocida')


def test_several_rows_of_one_use_follow_the_min_max_rule():
    rows = [uso(dmin=1.0, dmax=2.0, CondicionamientoEspecifico='Aire libre'),
            uso(dmin=1.0, dmax=4.0, CondicionamientoEspecifico='Invernadero')]
    load(**one_product(rows))
    assert judge(dosis=2.0)['estado'] == 'valido'
    v = judge(dosis=3.0)
    assert state(v) == ('no_validado', 'uso_ambiguo')
    assert next(a for a in v['avisos'] if a['rule'] == 'dosis_segun_condiciones')['condicionamientos'] == \
        ['Aire libre', 'Invernadero']
    assert judge(dosis=4.1)['estado'] == 'no_valido'


def test_a_minimum_over_the_maximum_counts_both_as_possible_maxima():
    load(**one_product([uso(dmin=3.0, dmax=2.0)]))
    assert judge(dosis=2.0)['estado'] == 'valido'
    assert state(judge(dosis=2.5)) == ('no_validado', 'uso_ambiguo')
    assert judge(dosis=3.1)['estado'] == 'no_valido'


# --- safety interval (adjustment 2) -----------------------------------------------------------

def test_without_harvest_a_numeric_interval_is_valid_with_a_warning():
    load()
    v = judge()
    assert v['estado'] == 'valido'
    pending = next(a for a in v['avisos'] if a['rule'] == 'plazo_seguridad_pendiente')
    assert (pending['plazo_dias'], pending['cosecha_no_antes_de']) == (60, '2027-02-03')


def test_a_harvest_inside_the_interval_is_not_valid():
    load()
    v = judge(cosecha=date(2027, 2, 2))
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['plazo_seguridad']
    assert judge(cosecha=date(2027, 2, 3))['estado'] == 'valido'  # control: on the 60th day


def test_a_harvest_before_the_treatment_is_an_earlier_crop():
    load()
    v = judge(cosecha=date(2026, 12, 1))
    assert v['estado'] == 'valido' and 'plazo_seguridad_pendiente' in rules(v['avisos'])


def test_a_harvest_on_the_treatment_day_is_not_validated():
    # Hours are not compared: the harvest may have come before the treatment.
    load()
    assert state(judge(cosecha=DAY)) == ('no_validado', 'cosecha_mismo_dia')
    assert judge(cosecha=date(2026, 12, 6))['estado'] == 'no_valido'  # control: the next day is proof


def test_no_interval_applies_when_the_mapa_says_no_procede():
    load()
    v = judge(eppo=None, nombre='Ajo', cosecha=DAY)
    assert v['estado'] == 'valido' and 'plazo_seguridad_pendiente' not in rules(v['avisos'])


def test_an_interval_in_free_text_is_a_warning_until_there_is_a_harvest():
    load(**one_product([uso(plazo='10 (AIRE LIBRE) 3 (INVERNADERO)')]))
    v = judge()
    assert v['estado'] == 'valido' and 'plazo_seguridad_texto' in rules(v['avisos'])
    assert state(judge(cosecha=date(2027, 3, 1))) == ('no_validado', 'plazo_no_interpretable')


def test_a_dose_refusal_wins_over_an_unjudged_interval():
    load(**one_product([uso(plazo='NA')]))
    v = judge(dosis=20.0, cosecha=date(2027, 3, 1))
    assert v['estado'] == 'no_valido' and rules(v['motivos']) == ['dosis_legal']


# --- catalogue versions -------------------------------------------------------------------------

def test_a_treatment_is_judged_against_the_catalogue_of_its_date():
    load()
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso()]),  # v2 withdraws the garlic use
           cex_product('12345', 'PRODUCTO B', [uso(WINTER_CEREALS, 'Cereales de invierno / primavera',
                                                    'Dicotiledóneas', 1.25, 0.0, 'l/ha', 'NO PROCEDE')])]
    load(V2, cex=cex, max_drop=0.5)
    before = judge(eppo=None, nombre='Ajo', day=date(2026, 12, 8))
    after = judge(eppo=None, nombre='Ajo', day=date(2026, 12, 12))
    assert (before['estado'], before['version_catalogo']) == ('valido', '2026-12-04')
    assert (after['estado'], after['version_catalogo']) == ('no_valido', '2026-12-11')


def test_what_the_engine_does_not_judge_is_shown_as_warnings():
    load()
    v = judge()
    assert {'aplicaciones', 'intervalo_aplicaciones', 'condicionamiento'} <= set(rules(v['avisos']))


def test_the_precheck_gives_the_same_verdict():
    load()
    assert engine.validate_tratamiento('ES-00001', 11.5, 'TRZAX', 'Caracoles', DAY, unidad_dosis='Kg/ha')['valid']
    r = engine.validate_tratamiento('ES-00001', 11.6, 'trigo', 'Caracoles', DAY, unidad_dosis='Kg/ha')
    assert (r['valid'], r['estado'], rules(r['errors'])) == (False, 'no_valido', ['dosis_legal'])
    r = engine.validate_tratamiento('ES-00001', 11.5, 'trigo', 'Pulgón', DAY, unidad_dosis='Kg/ha')
    assert (r['valid'], r['estado'], r['causa']) == (False, 'no_validado', 'plaga_no_mapeada')


def test_wheat_and_garlic_codes_are_where_the_fixtures_say():
    # Guard for the tests above: the fixture tree must keep wheat under the cereal group.
    assert engine._covers(WINTER_CEREALS, WHEAT) and not engine._covers(WHEAT, WINTER_CEREALS)
    assert not engine._covers(WINTER_CEREALS, GARLIC)
