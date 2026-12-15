"""PND-768: the notebook prints the crop (Orden APA/204/2023 annex) for parcels and treatments, read as the legal
copy reads it: the AgriCrop the parcel or the operation links (EPPO code from relatedSource or species, variety),
and for a treatment with a current record the crop its legal copy fixed."""
from unittest.mock import patch

from app import notebook_aggregator as na
from app.exporters import export_notebook_html
from tests import notebook_env
from tests.test_block_b_notebook_and_maestros import _sample_orion_data

CROP = 'urn:ngsi-ld:AgriCrop:acme:c1:2027:1'
SPRAY = 'urn:ngsi-ld:AgriParcelOperation:acme:op-spray'


def _notebook(parcels, ops, crops, ledger=()):
    farms = _sample_orion_data()[0]
    return notebook_env.build({'AgriFarm': farms, 'AgriParcel': parcels, 'AgriParcelOperation': ops, 'AgriCrop': crops},
                              ledger)


def _data():
    _, parcels, ops = _sample_orion_data()
    for p in parcels:
        p.pop('cropType', None)
        p['refAgriCrop'] = CROP  # the parcel's current cycle
    ops[0]['refAgriCrop'] = CROP  # the spraying's crop, as field operations links it
    crops = [{'id': CROP, 'type': 'AgriCrop', 'species': 'TRZDU', 'variety': 'RGT ELECTRODUR'}]
    return parcels, ops, crops


def test_parcels_print_the_linked_crop():
    parcels, ops, crops = _data()
    nb = _notebook(parcels, ops, crops)
    assert nb['parcelas'][0]['cultivo'] == 'TRZDU · RGT ELECTRODUR'
    assert 'TRZDU · RGT ELECTRODUR' in export_notebook_html(nb)


def test_a_treatment_prints_the_crop_its_record_fixed_and_no_other():
    parcels, ops, crops = _data()
    legal = {'cultivo_nombre': 'Trigo duro', 'cultivo_eppo': 'TRZDU', 'cultivo_variedad': 'SIMETO'}
    [t] = _notebook(parcels, ops, crops, [notebook_env.record(SPRAY, legal=legal)])['tratamientos_fitosanitarios']
    assert t['cultivo'] == 'Trigo duro (TRZDU) · SIMETO'
    # A record without a crop has none: neither the operation's, nor the parcel's cycle, nor its legacy text.
    parcels[0]['cropType'] = 'Trigo'
    [t] = _notebook(parcels, ops, crops, [notebook_env.record(SPRAY)])['tratamientos_fitosanitarios']
    assert t['cultivo'] == ''


def test_a_harvest_prints_the_crop_it_links():
    parcels, ops, crops = _data()
    # The harvest links another crop than the parcel's cycle: the harvest's own crop is printed.
    crops.append({'id': 'urn:ngsi-ld:AgriCrop:acme:c2', 'type': 'AgriCrop', 'species': 'HORVX'})
    ops[0] = dict(ops[0], operationType={'type': 'Property', 'value': 'harvesting'},
                  refAgriCrop='urn:ngsi-ld:AgriCrop:acme:c2')
    assert _notebook(parcels, ops, crops)['cosechas'][0]['cultivo'] == 'HORVX'


def test_a_link_with_several_crops_is_ambiguous_and_prints_no_crop():
    parcels, ops, crops = _data()
    parcels[0]['refAgriCrop'] = [CROP, 'urn:ngsi-ld:AgriCrop:acme:c2']
    assert _notebook(parcels, ops, crops)['parcelas'][0]['cultivo'] == ''


def test_a_failed_crop_read_fails_the_notebook():
    import pytest
    from app.orion_client import SourceReadError
    parcels, ops, crops = _data()
    data = {'AgriFarm': [], 'AgriParcel': parcels, 'AgriParcelOperation': ops}
    def answer(entity_type, *a):
        return (503, {}) if entity_type == 'AgriCrop' else (200, data.get(entity_type, []))
    with patch('app.orion_client.query_entities', side_effect=answer), \
         patch('app.notebook_aggregator._fetch_legal_masters', return_value=([], [])), \
         patch('app.notebook_aggregator.load_holders', return_value={}), \
         patch('app.notebook_aggregator._fetch_record_states', return_value={}), \
         patch('app.notebook_aggregator.fetch_fast_plan_summary', return_value=None):
        with pytest.raises(SourceReadError):
            na.build_campaign_notebook('acme', 2026, vulnerable_zone=False)


def test_without_a_crop_nothing_is_invented():
    # Negative control: no link and no legacy cropType → empty, never a guess.
    parcels, ops, crops = _data()
    parcels[0].pop('refAgriCrop')
    ops[0].pop('refAgriCrop')
    nb = _notebook(parcels, ops, crops)
    assert nb['parcelas'][0]['cultivo'] == ''
    # A link to a crop that does not exist prints nothing either.
    parcels[0]['refAgriCrop'] = 'urn:ngsi-ld:AgriCrop:acme:gone'
    assert _notebook(parcels, ops, crops)['parcelas'][0]['cultivo'] == ''


def test_a_legacy_crop_type_still_prints():
    parcels, ops, crops = _data()
    parcels[0].pop('refAgriCrop')
    parcels[0]['cropType'] = 'Trigo'
    assert _notebook(parcels, ops, crops)['parcelas'][0]['cultivo'] == 'Trigo'


def test_a_named_crop_prints_name_and_code_and_a_species_that_is_no_code_prints_as_text():
    parcels, ops, crops = _data()
    crops[0]['name'] = 'Trigo duro'
    assert _notebook(parcels, ops, crops)['parcelas'][0]['cultivo'] == 'Trigo duro (TRZDU) · RGT ELECTRODUR'
    crops[0] = {'id': CROP, 'type': 'AgriCrop', 'species': 'trigo'}
    assert _notebook(parcels, ops, crops)['parcelas'][0]['cultivo'] == 'trigo'
