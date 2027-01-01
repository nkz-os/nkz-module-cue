"""Uses of treated seed (RD 1311/2012 annex III I.B.e): read, recorded, exported, kept out of SIEX sends.

A use is a `pesticide` AgriParcelOperation linked to its sowing (`hasSowingOperation`) and to a
`cropProtection` AgriProductType whose MAPA registry number is in `relatedSource`. Synthetic ids only.
"""

from datetime import date

import pytest

from app import exporters
from app import legal_copy as lc
from app import notebook_aggregator as na
from app import siex_records as sr
from app.cue_api import app

T = 'acme'
PARCEL = f'urn:ngsi-ld:AgriParcel:{T}:p-1'
CROP = f'urn:ngsi-ld:AgriCrop:{T}:crop-1'
SOWING = f'urn:ngsi-ld:AgriParcelOperation:{T}:sow-1'
PRODUCT = f'urn:ngsi-ld:AgriProductType:{T}:ppp-es-00599'
USE = f'urn:ngsi-ld:AgriParcelOperation:{T}:sow-1-seed-es-00599'
MAPA_APP = f'urn:ngsi-ld:AgriApp:{T}:mapa-rpf'


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


def use_op(**over):
    op = {
        'id': USE, 'type': 'AgriParcelOperation',
        'operationType': {'type': 'Property', 'value': 'pesticide'},
        'status': {'type': 'Property', 'value': 'completed'},
        'hasAgriParcel': {'type': 'Relationship', 'object': PARCEL},
        'hasAgriCrop': {'type': 'Relationship', 'object': CROP},
        'hasSowingOperation': {'type': 'Relationship', 'object': SOWING},
        'hasAgriProductType': {'type': 'Relationship', 'object': PRODUCT},
        'startedAt': {'type': 'Property', 'value': {'@type': 'DateTime', '@value': '2026-11-20T09:00:00Z'}},
        'endedAt': {'type': 'Property', 'value': {'@type': 'DateTime', '@value': '2026-11-20T09:00:00Z'}},
    }
    op.update(over)
    return {k: v for k, v in op.items() if v is not None}


def product(**over):
    p = {'id': PRODUCT, 'type': 'AgriProductType',
         'name': {'type': 'Property', 'value': 'HILEO NT'},
         'category': {'type': 'Property', 'value': ['cropProtection']},
         'root': {'type': 'Property', 'value': True},
         'relatedSource': {'type': 'Property', 'value': [{'application': MAPA_APP, 'applicationEntityId': 'ES-00599'}]}}
    p.update(over)
    return {k: v for k, v in p.items() if v is not None}


def sowing(**over):
    s = {'id': SOWING, 'type': 'AgriParcelOperation', 'operationType': {'type': 'Property', 'value': 'sowing'},
         'quantity': {'type': 'Property', 'value': 180}, 'batch': {'type': 'Property', 'value': 'L-2026-11'}}
    s.update(over)
    return {k: v for k, v in s.items() if v is not None}


CROP_ENTITY = {'id': CROP, 'type': 'AgriCrop', 'name': {'type': 'Property', 'value': 'trigo blando'},
               'relatedSource': {'type': 'Property', 'value': {
                   'application': f'urn:ngsi-ld:AgriApp:{T}:eppo-gd', 'applicationEntityId': 'TRZAX'}}}


def build(op=None, prod=None, sow=None, in_catalogue=True, **kw):
    return lc.build_seed_use(op or use_op(), parcel={'id': PARCEL}, crop=kw.pop('crop', CROP_ENTITY), crop_ref=CROP,
                             sowing=sow or sowing(), product=prod or product(), enclosures=None, version=1,
                             in_catalogue=in_catalogue, **kw)


class TestWhatIsAUse:
    def test_pesticide_linked_to_a_sowing(self):
        assert lc.is_seed_use(use_op())

    def test_a_bare_pesticide_is_not_one(self):
        # Robotics writes `pesticide` without a sowing: never a use.
        assert not lc.is_seed_use(use_op(hasSowingOperation=None))

    def test_a_spraying_linked_to_a_sowing_is_not_one(self):
        assert not lc.is_seed_use(use_op(operationType={'type': 'Property', 'value': 'spraying'}))

    def test_the_link_is_read_under_its_prefixed_name(self):
        op = use_op(hasSowingOperation=None)
        op['nkz:hasSowingOperation'] = {'type': 'Relationship', 'object': SOWING}
        assert lc.is_seed_use(op)

    def test_check_operation_refuses_a_bare_pesticide(self):
        assert sr._check_operation(use_op(), 'AgriPhytosanitary') == 'pesticide'
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(use_op(hasSowingOperation=None), 'AgriPhytosanitary')
        assert (e.value.status, e.value.code) == (422, 'operation_type_mismatch')

    def test_a_use_is_never_a_fertilization(self):
        with pytest.raises(sr.RecordError) as e:
            sr._check_operation(use_op(), 'AgriFertilize')
        assert e.value.code == 'operation_type_mismatch'


class TestProduct:
    @pytest.mark.parametrize('source', [
        {'type': 'Property', 'value': [{'application': MAPA_APP, 'applicationEntityId': 'ES-00599'}]},
        {'type': 'Property', 'value': {'application': MAPA_APP, 'applicationEntityId': 'ES-00599'}},  # collapsed
        [{'application': MAPA_APP, 'applicationEntityId': 'ES-00599'}],                               # keyValues
        {'application': MAPA_APP, 'applicationEntityId': 'ES-00599'},
    ])
    def test_the_number_is_read_from_related_source(self, source):
        assert lc.registry_number(product(relatedSource=source)) == 'ES-00599'

    def test_another_application_gives_no_number(self):
        other = [{'application': f'urn:ngsi-ld:AgriApp:{T}:eppo-gd', 'applicationEntityId': 'TRZAX'}]
        assert lc.registry_number(product(relatedSource={'type': 'Property', 'value': other})) is None

    def test_never_from_the_id(self):
        assert lc.registry_number(product(relatedSource=None)) is None

    @pytest.mark.parametrize('category,expected', [
        ({'type': 'Property', 'value': ['cropProtection']}, True),
        ({'type': 'Property', 'value': 'cropProtection'}, True),           # one-item list collapsed
        (['cropProtection', 'other'], True),
        ({'type': 'Property', 'value': ['cropVariety']}, False),           # a variety
        (None, False),
    ])
    def test_crop_protection(self, category, expected):
        assert lc.is_crop_protection(product(category=category)) is expected


class TestLegalCopy:
    def test_a_complete_use(self):
        copy = build()
        assert copy['tipo'] == 'uso_semilla_tratada' and copy['dia'] == '2026-11-20'
        assert (copy['producto'], copy['numero_registro'], copy['numero_en_catalogo']) == ('HILEO NT', 'ES-00599', True)
        assert (copy['lote'], copy['cantidad_semilla_kg']) == ('L-2026-11', 180.0)
        assert (copy['siembra_id'], copy['producto_ref'], copy['cultivo_ref']) == (SOWING, PRODUCT, CROP)
        assert copy['cultivo_eppo'] == 'TRZAX' and copy['faltan'] == []
        # Nothing of a spraying: no dose, area, applicator or equipment is asked for.
        assert 'dosis' not in copy and 'aplicador' not in copy

    def test_free_text_product_lacks_the_number_and_is_still_recorded(self):
        copy = build(prod=product(id=f'urn:ngsi-ld:AgriProductType:{T}:ppp-x-semilla-z', relatedSource=None,
                                  name={'type': 'Property', 'value': 'Semilla Z'}), in_catalogue=None)
        assert copy['numero_registro'] is None and copy['faltan'] == ['numero_registro']

    def test_lot_kilograms_and_crop_are_required(self):
        copy = build(sow=sowing(batch=None, quantity={'type': 'Property', 'value': 0}), crop=None)
        assert copy['faltan'] == ['lote', 'cantidad_semilla_kg', 'cultivo']

    def test_a_crop_cycle_named_only_by_its_eppo_species_has_its_crop(self):
        # A field-ops crop cycle carries the EPPO code in species, without relatedSource or name.
        cycle = {'id': CROP, 'type': 'AgriCrop', 'species': {'type': 'Property', 'value': 'TRZDU'}}
        copy = build(crop=cycle)
        assert (copy['cultivo_eppo'], copy['cultivo_fuente'], copy['faltan']) == ('TRZDU', 'species', [])

    def test_a_species_that_is_not_a_code_is_still_a_missing_crop(self):
        cycle = {'id': CROP, 'type': 'AgriCrop', 'species': {'type': 'Property', 'value': 'trigo duro'}}
        assert build(crop=cycle)['faltan'] == ['cultivo']

    @pytest.mark.parametrize('kg', ['lots', True, float('nan')])
    def test_kilograms_that_are_not_a_number_are_missing(self, kg):
        assert build(sow=sowing(quantity={'type': 'Property', 'value': kg}))['cantidad_semilla_kg'] is None

    def test_missing_of_a_spraying_is_unchanged(self):
        # Negative control: the dispatch never applies the use's list to a spraying copy.
        spraying = {'numero_registro': 'ES-1', 'dosis': 1.0, 'unidad_dosis': 'L/ha', 'superficie_tratada_ha': 1.0,
                    'cultivo_eppo': 'TRZAX'}
        assert lc.missing(spraying) == ['aplicador', 'equipo']
        assert lc.missing(dict(spraying, tipo='uso_semilla_tratada', lote='L', cantidad_semilla_kg=1)) == []


class TestReadSources:
    def _get(self, answers):
        def get(tenant, urn):
            assert tenant == T
            return answers[urn]
        return get

    def test_reads_the_sowing_and_the_product(self):
        got = lc.read_seed_use_sources(T, use_op(), self._get({SOWING: (200, sowing()), PRODUCT: (200, product())}))
        assert got['sowing']['id'] == SOWING and got['product']['id'] == PRODUCT

    @pytest.mark.parametrize('answers,code,status', [
        ({SOWING: (404, None), PRODUCT: (200, product())}, 'sowing_not_found', 422),
        ({SOWING: (500, None), PRODUCT: (200, product())}, 'sowing_unreadable', 503),
        ({SOWING: (200, sowing()), PRODUCT: (404, None)}, 'product_not_found', 422),
        ({SOWING: (200, sowing()), PRODUCT: (502, None)}, 'product_unreadable', 503),
        ({SOWING: (200, sowing()), PRODUCT: (200, product(category={'type': 'Property', 'value': ['cropVariety']}))},
         'product_not_crop_protection', 422),
        ({SOWING: (200, sowing()), PRODUCT: (200, product(name=None))}, 'product_name_missing', 422),
    ])
    def test_fails_closed(self, answers, code, status):
        with pytest.raises(lc.LegalCopyError) as e:
            lc.read_seed_use_sources(T, use_op(), self._get(answers))
        assert (e.value.code, e.value.status) == (code, status)

    def test_a_use_without_a_product_link(self):
        with pytest.raises(lc.LegalCopyError) as e:
            lc.read_seed_use_sources(T, use_op(hasAgriProductType=None), self._get({SOWING: (200, sowing())}))
        assert (e.value.code, e.value.status) == ('product_missing', 422)


class TestBrokerRecord:
    def test_official_attributes_only(self):
        attrs = sr.build_seed_use_attrs(use_op(), build())
        assert set(attrs) == {'name', 'subtype', 'batch', 'dt', 'hasAgriParcel', 'hasAgriCrop'}
        assert attrs['subtype']['value'] == {'code': 'ES-00599', 'name': 'HILEO NT'}
        assert attrs['batch']['value'] == 'L-2026-11' and attrs['dt']['value'] == '2026-11-20'
        assert attrs['hasAgriCrop'] == {'type': 'Relationship', 'object': CROP}

    def test_without_number_the_subtype_has_only_the_name(self):
        copy = build(prod=product(relatedSource=None), in_catalogue=None)
        assert sr.build_seed_use_attrs(use_op(), copy)['subtype']['value'] == {'name': 'HILEO NT'}


class _Cur:
    """A cursor that answers the treated seed of a crop (and records the SQL)."""

    def __init__(self, rows=()):
        self.rows, self.sql = list(rows), []

    def execute(self, sql, args=()):
        self.sql.append((sql, args))

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class TestLaterTreatments:
    COPY = {'cultivo_ref': CROP, 'parcela_id': PARCEL, 'dia': '2026-12-01'}

    def test_a_treatment_names_the_treated_seed_of_its_crop(self):
        cur = _Cur([{'producto': 'HILEO NT', 'numero_registro': 'ES-00599', 'siembra_id': SOWING, 'dia': '2026-11-20'}])
        assert sr._treated_seed_of_crop(cur, T, self.COPY) == [{'producto': 'HILEO NT', 'numero_registro': 'ES-00599'}]
        sql, args = cur.sql[0]
        assert "estado = 'vigente'" in sql and "<= %s" in sql
        assert args == (T, 'uso_semilla_tratada', CROP, PARCEL, '2026-12-01')

    def test_only_the_latest_sowing_counts(self):
        cur = _Cur([{'producto': 'OLD', 'numero_registro': 'ES-1', 'siembra_id': 'urn:sow-2025', 'dia': '2025-11-02'},
                    {'producto': 'A', 'numero_registro': 'ES-2', 'siembra_id': SOWING, 'dia': '2026-11-20'},
                    {'producto': 'B', 'numero_registro': None, 'siembra_id': SOWING, 'dia': '2026-11-20'}])
        assert [s['producto'] for s in sr._treated_seed_of_crop(cur, T, self.COPY)] == ['A', 'B']

    @pytest.mark.parametrize('missing', ['cultivo_ref', 'parcela_id', 'dia'])
    def test_without_crop_parcel_or_day_nothing_is_read(self, missing):
        cur = _Cur()
        assert sr._treated_seed_of_crop(cur, T, dict(self.COPY, **{missing: None})) == [] and cur.sql == []

    def test_the_key_is_absent_without_treated_seed(self, monkeypatch):
        # An older copy rebuilt without any use stays the same: no new key, no spurious version.
        monkeypatch.setattr(lc, 'read_sources', lambda *a: {'parcel': None, 'crop': None, 'crop_ref': None,
                                                            'enclosures': None})
        op = {'id': 'urn:ngsi-ld:AgriParcelOperation:acme:op-1', 'type': 'AgriParcelOperation',
              'operationType': 'spraying', 'endedAt': '2026-05-01T10:00:00Z'}
        copy = sr._legal_copy(_Cur(), T, op, None, 1, None)
        assert 'semilla_tratada' not in copy

    def test_in_catalogue(self):
        assert sr._in_catalogue(_Cur([{'?column?': 1}]), 'ES-00599') is True
        assert sr._in_catalogue(_Cur(), 'ES-00599') is False
        cur = _Cur()
        assert sr._in_catalogue(cur, None) is None and cur.sql == []


class _LedgerCur:
    def __init__(self, row):
        self.row, self.sql = row, []

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def execute(self, sql, args=()):
        self.sql.append((sql, args))

    def fetchone(self):
        return self.row

    def updates(self):
        return [a for s, a in self.sql if s.startswith('UPDATE')]


@pytest.fixture
def use_ledger(monkeypatch):
    row = {'urn': f'urn:ngsi-ld:AgriPhytosanitary:{T}:sow-1-seed-es-00599', 'estado': 'vigente', 'version': 1,
           'aplicador_id': None, 'snapshot': {}, 'validacion_estado': None, 'campos_legales': dict(build(), version=1)}
    cur = _LedgerCur(row)

    class Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def cursor(self): return cur
        def close(self): pass
    monkeypatch.setattr(sr, '_conn', Conn)
    monkeypatch.setattr(sr, '_locking_submission', lambda c, urn: None)
    return cur


class TestNotForAUse:
    def test_no_efficacy_assessment(self, use_ledger, monkeypatch):
        monkeypatch.setattr(sr, '_read_operation', lambda *a: pytest.fail('the operation must not be read'))
        with pytest.raises(sr.RecordError) as e:
            sr.update_assessment(T, USE, 'user-1')
        assert (e.value.status, e.value.code) == (422, 'not_a_spraying') and use_ledger.updates() == []

    def test_no_adviser(self, use_ledger, monkeypatch):
        rows = iter([{'id': 7, 'nombre': 'A', 'nif': 'X', 'numero_carne_ropo': 'R'}, use_ledger.row])
        monkeypatch.setattr(use_ledger, 'fetchone', lambda: next(rows))
        with pytest.raises(sr.RecordError) as e:
            sr.complete_adviser(T, 'sow-1-seed-es-00599', {'asesor_id': 7, 'asesor_validado_el': '2026-11-20'}, 'u')
        assert e.value.code == 'not_a_spraying' and use_ledger.updates() == []

    def test_no_land_situation(self, use_ledger):
        with pytest.raises(sr.RecordError) as e:
            sr.complete_land_situation(T, 'sow-1-seed-es-00599', {'situacion_tierra': 'barbecho'})
        assert e.value.code == 'land_situation_not_needed'


class TestExport:
    def _row(self, legal, **over):
        r = {'urn': 'urn:ngsi-ld:AgriPhytosanitary:acme:x', 'operation_urn': 'urn:op', 'version': 1,
             'estado': 'vigente', 'validacion_estado': None, 'validacion_detalle': None, 'snapshot': {},
             'campos_legales': legal}
        r.update(over)
        return sr._export_row(r)

    def test_a_use_is_a_row_of_its_own(self):
        row = self._row(build())
        assert row['tipo_registro'] == 'uso_semilla_tratada' and row['siembra_id'] == SOWING
        assert (row['producto'], row['numero_registro'], row['semilla_lote'], row['semilla_kg']) == \
            ('HILEO NT', 'ES-00599', 'L-2026-11', 180.0)
        assert row['semilla_numero_en_catalogo'] is True
        assert row['cantidad_total'] is None and row['dosis'] is None  # never a spraying's total
        assert len(sr.csv_row(row)) == len(sr.EXPORT_COLUMNS)

    def test_a_treatment_names_its_treated_seed(self):
        legal = {'version': 1, 'dia': '2026-12-01', 'producto': 'P', 'numero_registro': 'ES-1',
                 'semilla_tratada': [{'producto': 'HILEO NT', 'numero_registro': 'ES-00599'},
                                     {'producto': 'Semilla Z', 'numero_registro': None}]}
        row = self._row(legal)
        assert row['tipo_registro'] == 'tratamiento' and row['semilla_lote'] is None
        assert row['semilla_tratada'] == ['HILEO NT (ES-00599)', 'Semilla Z']
        assert 'HILEO NT (ES-00599)|Semilla Z' in sr.csv_row(row)

    def test_a_treatment_without_treated_seed(self):
        assert self._row({'version': 1, 'dia': '2026-12-01'})['semilla_tratada'] is None

    def test_columns_are_only_appended(self):
        # The treated seed block follows the adviser's; later blocks (PND-747/748) come after it.
        start = sr.EXPORT_COLUMNS.index('asesor_validado_el') + 1
        assert sr.EXPORT_COLUMNS[start:start + 6] == ('tipo_registro', 'siembra_id', 'semilla_lote', 'semilla_kg',
                                                      'semilla_numero_en_catalogo', 'semilla_tratada')


class TestUnregistered:
    RANGE = (date(2026, 1, 1), date(2026, 12, 31))

    def test_a_use_never_recorded_is_listed_and_a_bare_pesticide_never(self, monkeypatch):
        bare = use_op(id=f'urn:ngsi-ld:AgriParcelOperation:{T}:robot-1', hasSowingOperation=None)
        seen = {}

        def query(etype, tenant, params=None):
            if etype == 'AgriParcel':
                return [{'id': PARCEL, 'name': 'Parcela A'}]
            seen['q'] = params['q']
            return [use_op(), bare]
        monkeypatch.setattr(sr, 'query_all', query)
        monkeypatch.setattr(sr, '_fetch_record_states', lambda t, e, urns: {})
        got = sr.unregistered(T, *self.RANGE)
        assert seen['q'] == 'operationType=="spraying"|operationType=="pesticide"'
        assert [(r['operacion_id'], r['tipo'], r['siembra_id']) for r in got['sin_registrar']] == \
            [(USE, 'uso_semilla_tratada', SOWING)]


class TestSubmission:
    def test_uses_are_left_out_by_the_ledger(self, monkeypatch):
        spraying = {'id': 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1'}
        use = {'id': f'urn:ngsi-ld:AgriPhytosanitary:{T}:sow-1-seed-es-00599'}
        cur = _Cur([{'urn': use['id'], 'tipo': 'uso_semilla_tratada'}])

        class Conn:
            def cursor(self):
                class C:
                    def __enter__(s): return cur
                    def __exit__(s, *a): return False
                return C()
            def close(self): pass
        monkeypatch.setattr(sr, '_conn', Conn)
        kept, left = sr.without_seed_uses(T, [spraying, use])
        assert kept == [spraying] and left == [use['id']]
        assert cur.sql[0][1] == (T, [spraying['id'], use['id']],
                                 ['uso_semilla_tratada', 'tratamiento_semilla', 'espacio_cerrado'])

    def test_nothing_to_read_without_treatments(self, monkeypatch):
        monkeypatch.setattr(sr, '_conn', lambda: pytest.fail('no read'))
        assert sr.without_seed_uses(T, []) == ([], [])


class TestNotebook:
    def _sowing_row(self, op_id=SOWING):
        return {'operation_id': op_id, 'tipo': 'sowing', 'lote_semilla': 'L-live', 'cantidad_semilla_kg': 175.0}

    def _recorded(self, estado='vigente'):
        return na.seed_use_rows([sr._export_row({
            'urn': 'urn:r', 'operation_urn': USE, 'version': 1, 'estado': estado, 'validacion_estado': None,
            'validacion_detalle': None, 'campos_legales': build(), 'snapshot': {}})], {})

    def test_uses_go_under_their_sowing_as_recorded(self):
        rows, incid = [self._sowing_row(), {'operation_id': 'urn:till', 'tipo': 'tillage'}], []
        na._attach_seed_uses(rows, self._recorded(), [], incid)
        [item] = rows[0]['semilla_tratada']
        assert (item['producto'], item['numero_registro'], item['lote'], item['cantidad_kg'], item['registro_siex']) == \
            ('HILEO NT', 'ES-00599', 'L-2026-11', 180.0, 'vigente')
        assert 'semilla_tratada' not in rows[1] and incid == []
        # The register's lot and kilograms, not the sowing's current ones.
        assert exporters.seed_text(rows[0]) == 'HILEO NT (ES-00599); lote L-2026-11; 180 kg'

    def test_an_unrecorded_use_is_pending_and_an_orphan_is_flagged(self):
        def waiting(op, sowing):
            return {'operacion_id': op, 'fecha': '2026-11-20', 'parcela_id': PARCEL, 'parcela_nombre': None,
                    'producto': None, 'tipo': 'uso_semilla_tratada', 'siembra_id': sowing}
        rows, incid = [self._sowing_row()], []
        pending = na.unregistered_rows({'sin_registrar': [waiting(USE, SOWING), waiting(f'{USE}-b', 'urn:other')]}, incid)
        na._attach_seed_uses(rows, [], pending, incid)
        assert rows[0]['semilla_tratada'][0]['registro_siex'] == 'pendiente'
        assert [i['codigo'] for i in incid] == ['PENDIENTE_REGISTRAR', 'USO_SEMILLA_SIN_SIEMBRA']
        assert exporters.seed_text(rows[0]) == 'sin registrar; lote L-live; 175 kg'

    def test_a_withdrawn_use_is_never_printed_as_seed_sown(self):
        rows = [self._sowing_row()]
        na._attach_seed_uses(rows, self._recorded('anulado'), [], [])
        assert rows[0]['semilla_tratada'] == [] and exporters.seed_text(rows[0]) == ''

    def test_a_sowing_without_treated_seed_prints_nothing(self):
        assert exporters.seed_text(dict(self._sowing_row(), semilla_tratada=[])) == ''
        assert exporters.seed_text({'tipo': 'tillage'}) == ''


class TestSubmissionRoutes:
    """The serialized document and the IUWS send carry sprayings only."""

    def _run(self, client, monkeypatch, path, method):
        from unittest.mock import patch
        from tests.auth_helpers import user_headers
        monkeypatch.setenv('CUE_IUWS_SUBMIT_ENABLED', 'true')
        farm = {'id': f'urn:ngsi-ld:AgriFarm:{T}:farm1', 'regepa': '310000000001',
                'ownedBy': 'urn:ngsi-ld:Person:12345678Z'}
        spraying = {'id': f'urn:ngsi-ld:AgriPhytosanitary:{T}:op-1'}
        use = {'id': f'urn:ngsi-ld:AgriPhytosanitary:{T}:sow-1-seed-es-00599'}

        def query_all(etype, tenant, params=None):
            return {'AgriParcel': [{'id': PARCEL}], 'AgriPhytosanitary': [spraying, use]}.get(etype, [])
        with patch('app.cue_api.get_entity', return_value=(200, farm)), \
                patch('app.cue_api.read_ref', return_value=(200, farm)), \
                patch('app.cue_api.extract_province_from_regepa', return_value='31'), \
                patch('app.cue_api.resolve_iuws_url', return_value='https://iuws.example.org'), \
                patch('app.cue_api.query_all', side_effect=query_all), \
                patch('app.cue_api._fetch_enclosures_for_parcelas', return_value=[]), \
                patch('app.siex_records.require_current') as current, \
                patch('app.siex_records.without_seed_uses', return_value=([spraying], [use['id']])), \
                patch('app.siex_records.require_submittable') as gate, \
                patch('app.cue_api.serialize_explotacion_to_xml', return_value='<x/>') as ser, \
                patch('app.cue_api._holder_nif', return_value=''), \
                patch('app.cue_api.validate_against_xsd', return_value=(False, 'stop')):
            r = getattr(client, method)(path, headers=user_headers(monkeypatch, T, roles=['TenantAdmin']), json={} if method == 'post' else None)
        return r, current, gate, ser, spraying, use

    def test_serialize(self, client, monkeypatch):
        r, current, gate, ser, spraying, use = self._run(client, monkeypatch, '/api/modules/cue/serialize/farm1', 'get')
        assert r.status_code == 200 and r.get_json()['usos_semilla_tratada_no_incluidos'] == 1
        assert current.call_args[0][1] == [spraying, use]       # every record is still checked against the ledger
        assert gate.call_args[0][1] == [spraying] and ser.call_args[0][3] == [spraying]

    def test_submit(self, client, monkeypatch):
        r, _, gate, ser, spraying, _ = self._run(client, monkeypatch, '/api/modules/cue/submit/farm1', 'post')
        assert r.status_code == 422  # stopped at the XSD stub, after the document was built
        assert gate.call_args[0][1] == [spraying] and ser.call_args[0][3] == [spraying]


class TestSeedKilograms:
    @pytest.mark.parametrize('node,kg', [
        ({'type': 'Property', 'value': 180}, 180.0),                       # no unit: kilograms by contract
        ({'type': 'Property', 'value': 180, 'unitCode': 'KGM'}, 180.0),
        ({'type': 'Property', 'value': 1.5, 'unitCode': 'TNE'}, 1500.0),
        ({'type': 'Property', 'value': 500, 'unitCode': 'GRM'}, 0.5),
        ({'type': 'Property', 'value': 180, 'unitCode': 'LTR'}, None),     # not a mass: never guessed
        ({'type': 'Property', 'value': -3}, None),
        (180, 180.0),
    ])
    def test_units(self, node, kg):
        assert lc.seed_kilograms(node) == kg

    def test_a_sowing_in_another_unit_lacks_its_kilograms(self):
        copy = build(sow=sowing(quantity={'type': 'Property', 'value': 4, 'unitCode': 'H87'}))
        assert copy['cantidad_semilla_kg'] is None and 'cantidad_semilla_kg' in copy['faltan']
