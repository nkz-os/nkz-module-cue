"""Legal copy of a phytosanitary record: day and hour in the parcel zone, crop of the day, missing fields."""

import pytest

from app import legal_copy as lc

OP = 'urn:ngsi-ld:AgriParcelOperation:acme:op-1'
PARCEL = 'urn:ngsi-ld:AgriParcel:acme:p-1'
CROP = 'urn:ngsi-ld:AgriCrop:acme:p-1:declared-2026'
APPLICATOR = {'id': 1, 'nombre': 'Ana', 'numero_carne_ropo': 'NA-1', 'nivel_capacitacion': 'cualificado'}


def D(v):
    return {'type': 'Property', 'value': {'@type': 'DateTime', '@value': v}}


def P(v):
    return {'type': 'Property', 'value': v}


def op(**over):
    base = {
        'id': OP, 'type': 'AgriParcelOperation', 'operationType': P('spraying'), 'status': P('completed'),
        'startedAt': D('2026-05-01T12:00:00Z'), 'endedAt': D('2026-05-01T12:00:00Z'),
        'refAgriParcel': {'type': 'Relationship', 'object': PARCEL},
        'productName': P('Producto A'), 'productRegistryRef': P('ES-00001'),
        'productRate': P(1.5), 'productRateUnit': P('L/ha'), 'treatedAreaHa': P(2.5), 'targetPest': P('Oidio'),
        'machine': P([{'idmachine': 'ROMA-1'}]),
    }
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


def parcel(zone='Europe/Madrid', term='timeZone'):
    p = {'id': PARCEL, 'type': 'AgriParcel'}
    if zone:
        p[term] = P(zone)
    return p


def crop(**over):
    c = {'id': CROP, 'type': 'AgriCrop', 'name': P('trigo blando'),
         'relatedSource': P({'application': 'urn:ngsi-ld:AgriApp:acme:eppo-gd', 'applicationEntityId': 'TRZAX'})}
    c.update(over)
    return {k: v for k, v in c.items() if v is not None}


def build(o=None, **kw):
    args = {'parcel': parcel(), 'crop': crop(), 'crop_ref': CROP, 'enclosures': None, 'applicator': APPLICATOR,
            'version': 1}
    args.update(kw)
    return lc.build(o or op(), **args)


class TestDayAndHour:
    def test_user_time_gives_local_day_and_hour(self):
        o = op(timeSource=P('user'), startedAt=D('2026-05-01T06:30:00Z'))
        assert lc.day_and_hour(o, lc.parcel_zone(parcel())) == ('2026-05-01', '08:30')

    def test_west_of_utc_late_start_keeps_the_local_day(self):
        # 10-11 at 23:30 in the Azores (UTC-1) is 11-11 00:30 UTC; endedAt carries the next UTC date.
        o = op(timeSource=P('user'), startedAt=D('2026-11-11T00:30:00Z'), endedAt=D('2026-11-11T00:30:00Z'))
        assert lc.day_and_hour(o, lc.parcel_zone(parcel('Atlantic/Azores'))) == ('2026-11-10', '23:30')

    def test_without_user_time_the_hour_is_unknown_and_the_day_is_endedat(self):
        o = op(startedAt=D('2026-05-01T06:30:00Z'), endedAt=D('2026-05-01T12:00:00Z'))
        assert lc.day_and_hour(o, lc.parcel_zone(parcel())) == ('2026-05-01', None)

    def test_user_time_without_zone_falls_back_to_the_day_without_hour(self):
        o = op(timeSource=P('user'), startedAt=D('2026-11-11T00:30:00Z'), endedAt=D('2026-11-11T00:30:00Z'))
        assert lc.day_and_hour(o, None) == ('2026-11-11', None)

    @pytest.mark.parametrize('term', ['timeZone', 'nkz:timeZone', 'https://nkz-os.org/ns/timeZone'])
    def test_zone_read_in_any_spelling(self, term):
        assert lc.parcel_zone(parcel('Europe/Madrid', term)).key == 'Europe/Madrid'

    def test_invalid_zone_is_none(self):
        assert lc.parcel_zone(parcel('Mars/Olympus')) is None

    def test_time_source_in_full_iri(self):
        o = op(**{'https://nkz-os.org/ns/timeSource': P('user')}, startedAt=D('2026-05-01T06:30:00Z'))
        assert lc.day_and_hour(o, lc.parcel_zone(parcel()))[1] == '08:30'

    def test_key_values_operation(self):
        o = {'timeSource': 'user', 'startedAt': '2026-05-01T06:30:00Z', 'endedAt': '2026-05-01T12:00:00Z'}
        assert lc.day_and_hour(o, lc.parcel_zone(parcel())) == ('2026-05-01', '08:30')


class TestCrop:
    def test_eppo_from_related_source(self):
        c = build()
        assert (c['cultivo_eppo'], c['cultivo_nombre'], c['cultivo_fuente'], c['cultivo_ref']) == \
               ('TRZAX', 'trigo blando', 'relatedSource', CROP)

    def test_related_source_as_a_list(self):
        rs = P([{'application': 'urn:ngsi-ld:AgriApp:acme:field-client', 'applicationEntityId': 'c-123'},
                {'application': 'urn:ngsi-ld:AgriApp:acme:eppo-gd', 'applicationEntityId': 'zeamx'}])
        assert build(crop=crop(relatedSource=rs))['cultivo_eppo'] == 'ZEAMX'

    def test_other_application_is_not_eppo(self):
        rs = P({'application': 'urn:ngsi-ld:AgriApp:acme:field-client', 'applicationEntityId': 'TRZAX'})
        c = build(crop=crop(relatedSource=rs))
        assert c['cultivo_eppo'] is None and c['cultivo_fuente'] is None

    def test_species_when_no_related_source(self):
        c = build(crop=crop(relatedSource=None, species=P('HORDV')))
        assert (c['cultivo_eppo'], c['cultivo_fuente']) == ('HORDV', 'species')

    def test_free_text_species_is_not_an_eppo_code(self):
        c = build(crop=crop(relatedSource=None, species=P('Triticum aestivum')))
        assert (c['cultivo_eppo'], c['cultivo_fuente'], c['cultivo_nombre']) == (None, None, 'trigo blando')

    @pytest.mark.parametrize('word', ['trigo', 'olivo', 'maize', 'Wheat'])
    def test_a_short_lower_case_species_name_is_not_an_eppo_code(self, word):
        c = build(crop=crop(relatedSource=None, species=P(word)))
        assert c['cultivo_eppo'] is None and c['cultivo_fuente'] is None

    def test_never_from_the_id(self):
        c = build(crop={'id': 'urn:ngsi-ld:AgriCrop:acme:TRZAX', 'type': 'AgriCrop'}, crop_ref='urn:ngsi-ld:AgriCrop:acme:TRZAX')
        assert c['cultivo_eppo'] is None and 'cultivo_o_situacion' in c['faltan']

    def test_no_crop_needs_crop_or_land_situation(self):
        assert 'cultivo_o_situacion' in build(crop=None, crop_ref=None)['faltan']
        c = build(crop=None, crop_ref=None, land_situation='barbecho')
        assert c['situacion_tierra'] == 'barbecho' and c['faltan'] == []

    def test_a_crop_overrides_a_kept_land_situation(self):
        c = build(land_situation='barbecho')
        assert c['situacion_tierra'] is None and c['cultivo_eppo'] == 'TRZAX'

    @pytest.mark.parametrize('link', [
        {'hasAgriCrop': {'type': 'Relationship', 'object': CROP}},
        {'refAgriCrop': {'type': 'Relationship', 'object': CROP}},
        {'refAgriCrop': {'type': 'Relationship', 'object': [CROP]}},
        {'hasAgriCrop': [{'type': 'Relationship', 'object': CROP}]},
        {'refAgriCrop': CROP},
    ])
    def test_crop_link_any_shape(self, link):
        assert lc.relationship(op(**link), 'hasAgriCrop', 'refAgriCrop') == CROP

    def test_several_crops_is_ambiguous(self):
        o = op(refAgriCrop={'type': 'Relationship', 'object': [CROP, CROP + 'b']})
        assert lc.relationship(o, 'hasAgriCrop', 'refAgriCrop') is None


class TestFields:
    def test_complete_copy(self):
        o = op(timeSource=P('user'), startedAt=D('2026-05-01T06:30:00Z'), phenologicalStage=P('07'))
        c = build(o, enclosures=[{'sigpacReference': P('31:201:0:0:5:12:1')}, {'sigpacReference': P('31:201:0:0:5:11:1')}],
                  applicator={'id': 3, 'nombre': 'Ana', 'numero_carne_ropo': 'R-1'}, version=4)
        assert c['faltan'] == []
        assert c['version'] == 4 and c['bbch'] == '07' and c['hora_inicio'] == '08:30'
        assert c['zona_horaria'] == 'Europe/Madrid'
        assert c['recintos_sigpac'] == ['31:201:0:0:5:11:1', '31:201:0:0:5:12:1']
        assert (c['dosis'], c['unidad_dosis'], c['superficie_tratada_ha']) == (1.5, 'L/ha', 2.5)

    def test_parcel_sigpac_reference_when_there_are_no_enclosures(self):
        p = dict(parcel(), sigpacReference=P('31:201:0:0:5:12:1'), name=P('La Huerta'))
        c = build(parcel=p)
        assert c['recintos_sigpac'] == ['31:201:0:0:5:12:1']
        assert (c['parcela_id'], c['parcela_nombre']) == (PARCEL, 'La Huerta')

    def test_enclosures_win_over_the_parcel_reference(self):
        p = dict(parcel(), sigpacReference=P('31:201:0:0:5:12:1'))
        assert build(parcel=p, enclosures=[{'sigpacReference': 'E'}])['recintos_sigpac'] == ['E']

    def test_sigpac_not_available_does_not_count_as_missing(self):
        c = build()
        assert c['recintos_sigpac'] == lc.NOT_AVAILABLE and c['faltan'] == []

    @pytest.mark.parametrize('field,attr', [
        ('numero_registro', 'productRegistryRef'), ('dosis', 'productRate'), ('superficie_tratada_ha', 'treatedAreaHa'),
    ])
    def test_missing_required_fields(self, field, attr):
        assert build(op(**{attr: None}))['faltan'] == [field]

    def test_zero_dose_is_missing(self):
        assert 'dosis' in build(op(productRate=P(0)))['faltan']

    def test_a_dose_without_unit_is_missing_its_unit_and_gets_none(self):
        c = build(op(productRateUnit=None))
        assert c['dosis'] == 1.5 and c['unidad_dosis'] is None
        assert c['faltan'] == ['unidad_dosis']

    def test_without_a_dose_only_the_dose_is_missing(self):
        assert build(op(productRate=None, productRateUnit=None))['faltan'] == ['dosis']


class TestReadSources:
    def fake(self, answers):
        calls = []

        def get_entity(tenant, urn):
            calls.append(urn)
            return answers[urn]
        return get_entity, calls

    def test_reads_parcel_crop_and_enclosures(self):
        get, calls = self.fake({PARCEL: (200, parcel()), CROP: (200, crop())})
        o = op(refAgriCrop={'type': 'Relationship', 'object': CROP})
        src = lc.read_sources('acme', o, get, lambda t, ps: [{'sigpacReference': 'x'}])
        assert calls == [PARCEL, CROP] and src['crop']['id'] == CROP and src['enclosures'] == [{'sigpacReference': 'x'}]

    def test_unreadable_parcel_refuses(self):
        get, _ = self.fake({PARCEL: (500, {})})
        with pytest.raises(lc.LegalCopyError) as e:
            lc.read_sources('acme', op(), get, lambda t, ps: [])
        assert (e.value.code, e.value.status) == ('parcel_unreadable', 503)

    def test_unreadable_crop_refuses(self):
        get, _ = self.fake({PARCEL: (200, parcel()), CROP: (503, {})})
        with pytest.raises(lc.LegalCopyError) as e:
            lc.read_sources('acme', op(hasAgriCrop={'type': 'Relationship', 'object': CROP}), get, lambda t, ps: [])
        assert e.value.code == 'crop_unreadable'

    def test_deleted_crop_leaves_the_crop_missing(self):
        get, _ = self.fake({PARCEL: (200, parcel()), CROP: (404, {})})
        src = lc.read_sources('acme', op(hasAgriCrop={'type': 'Relationship', 'object': CROP}), get, lambda t, ps: [])
        assert src['crop'] is None and src['enclosures'] is None

    def test_missing_parcel_is_422(self):
        get, _ = self.fake({PARCEL: (404, {})})
        with pytest.raises(lc.LegalCopyError) as e:
            lc.read_sources('acme', op(), get, lambda t, ps: [])
        assert (e.value.code, e.value.status) == ('parcel_not_found', 422)


class TestApplicatorAndEquipment:
    """Orden APA/204/2023 annex II §II.3: the applicator and the equipment are part of the record."""

    def test_complete_copy_lacks_nothing(self):
        assert build()['faltan'] == []

    def test_without_an_applicator_of_the_master(self):
        assert build(applicator=None)['faltan'] == ['aplicador']

    def test_a_declared_free_text_applicator_is_not_enough(self):
        c = build(op(applicatorRopo=P('NA-9')), applicator=None)
        assert c['aplicador_declarado'] == 'NA-9' and c['faltan'] == ['aplicador']

    def test_the_user_who_recorded_it_is_not_the_applicator(self):
        c = build(op(operator=P('6f1c2a9e-0000-4000-8000-000000000001')), applicator=None)
        assert c['aplicador_declarado'] is None and 'aplicador' in c['faltan']

    def test_without_equipment(self):
        assert build(op(machine=None))['faltan'] == ['equipo']

    def test_legacy_equipment_name_still_counts(self):
        assert build(op(machine=None, equipmentRoma=P('ROMA-2')))['faltan'] == []
