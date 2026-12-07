"""Treatment verdict without a database: failures never become a verdict; the pure pieces of the rules.

The verdicts themselves are tested against a real catalogue in test_catalogue_engine_live.py.
"""

from datetime import date
from decimal import Decimal

import pytest

from app.rules import engine

DAY = date(2026, 12, 5)


def assess(**kw):
    args = {'numero_registro': 'ES-00001', 'dosis': 1.5, 'cultivo_eppo': 'TRZAX', 'cultivo_nombre': None,
            'plaga': 'Oidio', 'fecha_aplicacion': DAY, 'unidad_dosis': 'L/ha'}
    args.update(kw)
    return engine.assess_tratamiento(**args)


class _Cursor:
    def __init__(self, fail_on):
        self.fail_on = fail_on

    def execute(self, sql, args=()):
        if self.fail_on in sql:
            raise RuntimeError('relation missing')
        self.sql = sql

    def fetchone(self):
        return (date(2026, 12, 4), date(2026, 12, 4))

    def fetchall(self):
        # Enough for the engine to reach every table: one authorised product, wheat mapped.
        if 'FROM cue_producto_ropo WHERE' in self.sql:
            return [('ES-00001', 'A', 'autorizado', None, None, True, date(2026, 12, 4))]
        if 'FROM cue_cultivo_mapa' in self.sql:
            return [('0102020100000000',)]
        return []

    def close(self):
        pass


class _Conn:
    def __init__(self, fail_on):
        self.fail_on = fail_on

    def cursor(self):
        return _Cursor(self.fail_on)

    def close(self):
        pass


def test_no_registry_number_needs_no_database(monkeypatch):
    monkeypatch.setattr(engine, '_get_pg_conn', lambda: pytest.fail('no read expected'))
    assert assess(numero_registro=' ')['causa'] == 'sin_numero_registro'


def test_a_connection_failure_is_never_a_verdict(monkeypatch):
    def down():
        raise RuntimeError('connection refused')
    monkeypatch.setattr(engine, '_get_pg_conn', down)
    with pytest.raises(engine.RulesUnavailable):
        assess()


@pytest.mark.parametrize('table', ['cue_catalogo_carga', 'cue_producto_ropo ', 'cue_producto_ropo_uso'])
def test_a_read_failure_on_any_table_is_never_a_verdict(monkeypatch, table):
    monkeypatch.setattr(engine, '_get_pg_conn', lambda: _Conn(table))
    with pytest.raises(engine.RulesUnavailable):
        assess()


def test_the_precheck_fails_closed_when_the_catalogue_is_unreadable(monkeypatch):
    def down():
        raise RuntimeError('connection refused')
    monkeypatch.setattr(engine, '_get_pg_conn', down)
    r = engine.validate_tratamiento('ES-00001', 1.5, 'TRZAX', 'Oidio', DAY)
    assert r['valid'] is False and r['errors'][0]['rule'] == 'maestros_no_disponibles'


@pytest.mark.parametrize('text,expected', [
    ('60', ('dias', 60)), (' 7 ', ('dias', 7)), ('NO PROCEDE', ('no_aplica', None)), ('np', ('no_aplica', None)),
    ('N.P.', ('no_aplica', None)), ('NA', ('otro', None)), ('-', ('otro', None)), ('', ('otro', None)),
    (None, ('otro', None)), ('7 DÍAS', ('otro', None)), ('10 (AIRE LIBRE) 3 (INVERNADERO)', ('otro', None)),
    ('HASTA BBCH 69', ('otro', None)),
])
def test_safety_interval_texts(text, expected):
    assert engine._plazo(text) == expected


@pytest.mark.parametrize('lo,hi,expected', [
    (1.0, 2.0, [Decimal('2.0')]), (1.25, 0.0, [Decimal('1.25')]), (None, 2.0, [Decimal('2.0')]),
    (3.0, 2.0, [Decimal('2.0'), Decimal('3.0')]), (0.0, 0.0, None), (None, None, None),
])
def test_candidate_maxima_of_a_use_row(lo, hi, expected):
    assert engine._maxima({'dosis_minima': lo, 'dosis_maxima': hi}) == expected


def test_crop_tree_by_code_prefix():
    group, wheat, garlic = '0102020000000000', '0102020100000000', '0103010201000000'
    assert engine._covers(group, wheat) and engine._covers(wheat, wheat)
    assert not engine._covers(wheat, group) and not engine._covers(group, garlic)


def test_add_months_keeps_the_end_of_month():
    assert engine._add_months(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert engine._add_months(date(2025, 12, 4), 12) == date(2026, 12, 4)
