"""Three-state qualification of a recorded treatment (contract v2.2 §1): the record is kept, the verdict is stored."""

from datetime import date

import pytest

from app.rules import engine

DAY = date(2026, 5, 1)
PRODUCT = (1, 'autorizado', 'Producto A')


class FakeCursor:
    def __init__(self, db):
        self.db, self.last = db, None

    def execute(self, sql, args=()):
        if self.db.get('fail'):
            raise RuntimeError('connection lost')
        self.last = sql

    def fetchone(self):
        sql = self.last
        if 'count(*)' in sql:
            return (self.db.get('catalog', 1),)
        if 'FROM cue_producto_ropo_uso' in sql:
            return self.db.get('uso')
        if 'cultivos_autorizados' in sql:
            return self.db.get('uses', (['TRZAX'], ['Oidio'], 'Producto A'))
        if 'dosis_maxima' in sql:
            return self.db.get('dose', (2.0, 'L/ha', 'Producto A'))
        if 'plazo_seguridad_dias' in sql:
            return self.db.get('safety', (0, 'Producto A'))
        return self.db.get('product', PRODUCT)

    def close(self):
        pass


class FakeConn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return FakeCursor(self.db)

    def close(self):
        pass


@pytest.fixture
def db(monkeypatch):
    state = {}
    monkeypatch.setattr(engine, '_get_pg_conn', lambda: FakeConn(state))
    return state


def assess(**kw):
    args = {'numero_registro': 'ES-00001', 'dosis': 1.5, 'cultivo': 'TRZAX', 'plaga': 'Oidio', 'fecha_aplicacion': DAY,
            'unidad_dosis': 'L/ha'}
    args.update(kw)
    return engine.assess_tratamiento(**args)


def test_valid_treatment(db):
    r = assess()
    assert (r['estado'], r['causa'], r['motivos']) == ('valido', None, [])


def test_empty_catalogue_is_not_validated_not_refused(db):
    db['catalog'] = 0
    assert assess()['estado'] == 'no_validado' and assess()['causa'] == 'catalogo_vacio'


def test_missing_registry_number_is_not_validated(db):
    r = assess(numero_registro=' ')
    assert (r['estado'], r['causa']) == ('no_validado', 'sin_numero_registro')


def test_product_not_found_in_a_loaded_catalogue_is_not_valid(db):
    db['product'] = None
    r = assess()
    assert r['estado'] == 'no_valido' and r['motivos'][0]['rule'] == 'producto_autorizado'


def test_revoked_product_is_not_valid_even_without_crop(db):
    db['product'] = (1, 'revocado', 'Producto A')
    assert assess(cultivo='')['estado'] == 'no_valido'


def test_no_crop_is_not_validated(db):
    r = assess(cultivo='')
    assert (r['estado'], r['causa']) == ('no_validado', 'sin_cultivo')


def test_rule_failures_are_not_valid_with_reasons(db):
    db['dose'] = (1.0, 'L/ha', 'Producto A')
    r = assess(dosis=3.0)
    assert r['estado'] == 'no_valido' and [m['rule'] for m in r['motivos']] == ['dosis_legal']


def test_a_masters_read_error_is_never_a_verdict(db):
    db['fail'] = True
    with pytest.raises(engine.RulesUnavailable):
        assess()


def test_a_per_use_read_error_does_not_fall_back_to_the_product_default(db, monkeypatch):
    real = FakeCursor.execute

    def flaky(self, sql, args=()):
        if 'cue_producto_ropo_uso' in sql:
            raise RuntimeError('relation missing')
        real(self, sql, args)
    monkeypatch.setattr(FakeCursor, 'execute', flaky)
    with pytest.raises(engine.RulesUnavailable):
        assess()


def test_validate_endpoint_keeps_failing_closed_on_a_read_error(db):
    db['fail'] = True
    r = engine.validate_tratamiento('ES-00001', 1.5, 'TRZAX', 'Oidio', DAY)
    assert r['valid'] is False and r['errors'][0]['rule'] == 'maestros_no_disponibles'


def test_dose_in_another_unit_is_not_judged_by_numbers(db):
    # 2 kg/ha against a 500 g/ha maximum would pass a raw number comparison.
    db['dose'] = (500.0, 'g/ha', 'Producto A')
    r = assess(dosis=2.0, unidad_dosis='kg/ha')
    assert (r['estado'], r['causa']) == ('no_validado', 'unidad_no_comparable')


def test_same_unit_in_another_spelling_is_comparable(db):
    db['dose'] = (2.0, 'l / HA', 'Producto A')
    assert assess(dosis=1.5, unidad_dosis='L/ha')['estado'] == 'valido'
    assert assess(dosis=3.0, unidad_dosis='L/ha')['estado'] == 'no_valido'


def test_other_rule_failures_still_count_with_an_incomparable_unit(db):
    db['dose'] = (500.0, 'g/ha', 'Producto A')
    db['uses'] = (['ZEAMX'], ['Oidio'], 'Producto A')
    r = assess(dosis=2.0, unidad_dosis='kg/ha')
    assert r['estado'] == 'no_valido' and [m['rule'] for m in r['motivos']] == ['producto_autorizado_cultivo']
