"""Parsing and validation of the MAPA registry exports (no database, no network)."""

from datetime import date

import pytest

from app.etl import mapa_catalog as mc
from tests.mapa_fixtures import GARLIC, SMALL, WHEAT, WINTER_CEREALS, cex_product, exports, registry_product, uso


def test_the_catalogue_version_is_the_date_of_the_cex_export():
    cat = mc.parse(exports(), **SMALL)
    assert cat.version == date(2026, 12, 4)
    assert cat.conteos() == {'productos': 3, 'vigentes': 2, 'con_usos': 2, 'usos': 3, 'cultivos': 3}


def test_uses_keep_the_mapa_values_as_published():
    cat = mc.parse(exports(), **SMALL)
    wheat, garlic = cat.usos['ES-00001']
    assert (wheat['codigo_cultivo'], wheat['plaga'], wheat['dosis_maxima'], wheat['unidad_dosis']) == \
        (WHEAT, 'Caracoles', 11.5, 'Kg/ha')
    assert (wheat['plazo_seguridad_dias'], wheat['max_aplicaciones']) == (60, 2)
    # "not applicable" is kept as text, never turned into a number
    assert (garlic['plazo_seguridad_dias'], garlic['plazo_seguridad_texto']) == (None, 'NP')
    # a single dose comes as Min with Max 0: both kept raw, the rules derive the maximum
    group = cat.usos['12345'][0]
    assert (group['codigo_cultivo'], group['dosis_minima'], group['dosis_maxima']) == (WINTER_CEREALS, 1.25, 0.0)


def test_products_carry_their_legal_dates_and_whether_their_uses_are_loaded():
    cat = mc.parse(exports(), **SMALL)
    a, c = cat.productos['ES-00001'], cat.productos['11111']
    assert (a['estado'], a['fecha_registro'], a['usos_cargados']) == ('autorizado', date(2020, 3, 30), True)
    assert a['fecha_modificacion_mapa'] == date(2026, 8, 27)
    assert (c['estado'], c['fecha_limite_venta'], c['usos_cargados']) == ('cancelado', date(2018, 4, 30), False)
    assert 'SUSTANCIA X' in a['ingrediente_activo']


def test_eppo_codes_are_split_and_free_text_is_dropped():
    cat = mc.parse(exports(), **SMALL)
    assert cat.cultivos[WHEAT]['eppo'] == ['TRZAX', 'TRZDU']
    assert cat.cultivos[WINTER_CEREALS]['eppo'] == ['NNNGS']
    assert cat.cultivos[GARLIC]['eppo'] == []


@pytest.mark.parametrize('typed,expected', [
    ('ES-00849', 'ES-00849'), ('es 00849', 'ES-00849'), ('ES00849', 'ES-00849'), (' 25454 ', '25454'),
])
def test_registry_numbers_are_normalised(typed, expected):
    assert mc.norm_registro(typed) == expected


def test_an_export_below_the_minimums_is_rejected():
    with pytest.raises(mc.CatalogueInvalid, match='below minimums'):
        mc.parse(exports())  # real minimums: 1,500 authorised products, 40,000 uses


def test_a_use_on_an_unknown_crop_rejects_the_export():
    cex = [cex_product('ES-00001', 'PRODUCTO A', [uso('9999999999999999', 'Nada')])]
    with pytest.raises(mc.CatalogueInvalid, match='unknown crops'):
        mc.parse(exports(cex=cex), **SMALL)


def test_a_repeated_product_rejects_the_export():
    registry = [registry_product('ES-00001', 'PRODUCTO A'), registry_product('ES 00001', 'PRODUCTO A BIS')]
    with pytest.raises(mc.CatalogueInvalid, match='repeated'):
        mc.parse(exports(registry=registry), **SMALL)


def test_an_unknown_state_rejects_the_export():
    registry = [registry_product('ES-00001', 'PRODUCTO A', estado='Retirado')]
    with pytest.raises(mc.CatalogueInvalid, match='unknown-state'):
        mc.parse(exports(registry=registry), **SMALL)


def test_a_product_authorised_after_the_cex_date_is_kept_without_uses():
    registry = [registry_product(f'2{i:04d}', f'P{i}') for i in range(30)] + \
               [registry_product('ES-00001', 'PRODUCTO A'), registry_product('12345', 'PRODUCTO B')]
    cex = [cex_product(f'2{i:04d}', f'P{i}', [uso()]) for i in range(30)] + \
          [cex_product('ES-00001', 'PRODUCTO A', [uso()])]
    cat = mc.parse(exports(cex=cex, registry=registry), **SMALL)
    assert cat.productos['12345']['usos_cargados'] is False and '12345' not in cat.usos


def test_many_authorised_products_missing_from_the_cex_reject_the_export():
    registry = [registry_product(f'2{i:04d}', f'P{i}') for i in range(10)]
    cex = [cex_product('20000', 'P0', [uso()])]
    with pytest.raises(mc.CatalogueInvalid, match='missing from the CEX'):
        mc.parse(exports(cex=cex, registry=registry), **SMALL)


def test_not_an_envelope_is_rejected():
    raw = {**exports(), 'cultivos': b'<html>maintenance</html>'}
    with pytest.raises(mc.CatalogueInvalid, match='cultivos'):
        mc.parse(raw, **SMALL)


class _Resp:
    def __init__(self, content=b'{}', status=200):
        self.content, self.status = content, status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f'HTTP {self.status}')


def test_downloads_post_each_export_and_retry_a_failure(monkeypatch):
    monkeypatch.setattr(mc.time, 'sleep', lambda s: None)
    calls, failures = [], {'Exportaciones/ExportJsonCultivos': 1}

    def post(url, data, timeout, headers):
        path = url.split('/regfiweb/')[1]
        calls.append((path, data))
        if failures.get(path):
            failures[path] -= 1
            return _Resp(status=503)
        return _Resp(path.encode())

    raw = mc.fetch_exports(post, base_url='https://example.invalid/regfiweb')
    assert set(raw) == {'autorizados', 'productos', 'cultivos'}
    assert ('Exportaciones/ExportJsonProductosAutorizados',
            {'tipoExportacion': 'ProductosAutorizados', 'dataDto': '{}'}) in calls
    assert [p for p, _ in calls].count('Exportaciones/ExportJsonCultivos') == 2


def test_downloads_give_up_after_the_last_attempt(monkeypatch):
    monkeypatch.setattr(mc.time, 'sleep', lambda s: None)
    with pytest.raises(RuntimeError, match='HTTP 503'):
        mc.fetch_exports(lambda *a, **k: _Resp(status=503), base_url='https://example.invalid/regfiweb')


def test_downloading_without_a_configured_url_fails_loudly(monkeypatch):
    monkeypatch.setattr(mc, 'MAPA_REGFIWEB_URL', '')
    with pytest.raises(RuntimeError, match='MAPA_REGFIWEB_URL'):
        mc.fetch_exports(lambda *a, **k: _Resp())


def test_registry_numbers_sharing_their_digits_are_reported(caplog):
    registry = [registry_product('ES-00849', 'PRODUCTO A'), registry_product('849', 'PRODUCTO B')]
    cex = [cex_product('ES-00849', 'PRODUCTO A', [uso()]), cex_product('849', 'PRODUCTO B', [uso()])]
    mc.parse(exports(cex=cex, registry=registry), **SMALL)
    assert [r.sample for r in caplog.records if 'share their digits' in r.message] == [[['ES-00849', '849']]]
    caplog.clear()
    mc.parse(exports(), **SMALL)  # control
    assert not [r for r in caplog.records if 'share their digits' in r.message]
