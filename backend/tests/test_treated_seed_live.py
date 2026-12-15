"""Uses of treated seed against a real PostgreSQL (migrations 001-011) and a real Orion-LD.

Skipped unless CUE_TEST_POSTGRES_URL, CUE_TEST_ORION_URL and CUE_TEST_CONTEXT_URL are set
(local containers only; never a shared or production service). Synthetic ids only.
"""

import uuid
from datetime import date

import pytest
import requests

from app import notebook_aggregator as na
from app import siex_records as sr
from tests.test_siex_records_live import (  # noqa: F401  (live_env is an autouse fixture)
    CTX, ORION, PARCEL, PG, TENANT, VALIDATIONS, _ensure_parcel, _headers, broker_get, complete_op, db, live_env, make_crop,
)

pytestmark = pytest.mark.skipif(not (PG and ORION and CTX), reason='live services not configured')

MAPA_APP = f'urn:ngsi-ld:AgriApp:{TENANT}:mapa-rpf'


def _post(body):
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities', json=body, headers=_headers(), timeout=10)
    assert r.status_code == 201, r.text
    return body['id']


def _prop(v):
    return {'type': 'Property', 'value': v}


def _rel(o):
    return {'type': 'Relationship', 'object': o}


def make_product(number='ES-00599', category=('cropProtection',), name='HILEO NT'):
    key = uuid.uuid4().hex[:8]
    body = {'id': f'urn:ngsi-ld:AgriProductType:{TENANT}:ppp-{key}', 'type': 'AgriProductType',
            'name': _prop(name), 'category': _prop(list(category)), 'root': _prop(True)}
    if number:
        body['relatedSource'] = _prop([{'application': MAPA_APP, 'applicationEntityId': number}])
    return _post(body)


def make_sowing(crop, quantity=180, batch='L-2026-11'):
    body = {'id': f'urn:ngsi-ld:AgriParcelOperation:{TENANT}:sow-{uuid.uuid4().hex[:8]}', 'type': 'AgriParcelOperation',
            'operationType': _prop('sowing'), 'status': _prop('completed'), 'hasAgriParcel': _rel(PARCEL),
            'hasAgriCrop': _rel(crop),
            'endedAt': _prop({'@type': 'DateTime', '@value': '2026-11-20T09:00:00Z'})}
    if quantity is not None:
        body['quantity'] = _prop(quantity)
    if batch is not None:
        body['batch'] = _prop(batch)
    return _post(body)


def make_use(sowing, product, crop, linked=True):
    stamp = _prop({'@type': 'DateTime', '@value': '2026-11-20T09:00:00Z'})
    body = {'id': f'{sowing}-seed-{uuid.uuid4().hex[:6]}', 'type': 'AgriParcelOperation',
            'operationType': _prop('pesticide'), 'status': _prop('completed'), 'hasAgriParcel': _rel(PARCEL),
            'hasAgriCrop': _rel(crop), 'hasAgriProductType': _rel(product),
            'startedAt': stamp, 'endedAt': stamp, 'plannedStartAt': stamp, 'plannedEndAt': stamp}
    if linked:
        body['hasSowingOperation'] = _rel(sowing)
    return _post(body)


def _in_catalogue(number):
    db('INSERT INTO cue_producto_ropo (numero_registro, nombre_comercial) VALUES (%s, %s)', (number, 'HILEO NT'))


def _ledger(urn):
    rows = db('SELECT validacion_estado, aplicador_id, campos_legales FROM cue_registro_siex WHERE urn = %s', (urn,))
    return rows[0] if rows else None


def test_a_use_is_recorded_and_named_by_the_later_treatments_of_its_crop():
    number = f'ES-T{uuid.uuid4().hex[:6]}'
    _in_catalogue(number)
    crop = make_crop()
    sowing = make_sowing(crop)
    use = make_use(sowing, make_product(number), crop)

    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use})
    assert status == 201 and body['validacion_estado'] is None and body['faltan'] == []
    assert VALIDATIONS == []  # the spraying rules never judge a use
    urn = body['id']

    b_status, rec = broker_get(urn)
    assert b_status == 200 and rec['type'] == 'AgriPhytosanitary'
    assert rec['name'] == 'HILEO NT' and rec['subtype'] == {'code': number, 'name': 'HILEO NT'}
    assert rec['batch'] == 'L-2026-11' and rec['dt'] == '2026-11-20'
    # The broker compacts the crop link to either alias of the same IRI.
    assert (rec.get('hasAgriCrop') or rec.get('refAgriCrop')) == crop
    assert not {'dose', 'measure', 'surface', 'soup', 'machine'} & set(rec)

    row = _ledger(urn)
    legal = row['campos_legales']
    assert row['validacion_estado'] is None and row['aplicador_id'] is None
    assert (legal['tipo'], legal['siembra_id'], legal['lote'], legal['cantidad_semilla_kg']) == \
        ('uso_semilla_tratada', sowing, 'L-2026-11', 180)
    assert legal['numero_registro'] == number and legal['numero_en_catalogo'] is True
    assert legal['cultivo_ref'] == crop and legal['cultivo_eppo'] == 'TRZAX'

    # Idempotent: the same request again changes nothing.
    status2, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use})
    assert status2 == 200 and again['created'] is False

    # A later treatment of the same crop on the same parcel names the treated seed.
    def treat(day, parcel=PARCEL, with_crop=True):
        op = complete_op(treatedAreaHa=1.0, endedAt=f'{day}T10:00:00Z', parcel=parcel)
        if with_crop:
            requests.post(f'{ORION}/ngsi-ld/v1/entities/{op}/attrs', json={'hasAgriCrop': _rel(crop)},
                          headers=_headers(), timeout=10).raise_for_status()
        _, rec = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
        return rec, _ledger(rec['id'])['campos_legales']
    sprayed, legal = treat('2026-12-01')
    assert legal['semilla_tratada'] == [{'producto': 'HILEO NT', 'numero_registro': number}]
    # Negative controls: no crop, a day before the sowing, the same catalogue crop on another parcel.
    other_parcel = f'urn:ngsi-ld:AgriParcel:{TENANT}:p-2'
    _ensure_parcel(other_parcel)
    for rec_legal in (treat('2026-12-01', with_crop=False)[1], treat('2026-11-01')[1],
                      treat('2026-12-01', parcel=other_parcel)[1]):
        assert 'semilla_tratada' not in rec_legal

    # Kept out of a SIEX submission, by the ledger.
    kept, left = sr.without_seed_uses(TENANT, [{'id': sprayed['id']}, {'id': urn}])
    assert kept == [{'id': sprayed['id']}] and left == [urn]

    # The register export: the use is a row of its own; the treatment names the seed.
    rows = {r['registro_id']: r for r in sr.export_register(TENANT, date(2026, 1, 1), date(2026, 12, 31))}
    assert rows[urn]['tipo_registro'] == 'uso_semilla_tratada' and rows[urn]['semilla_kg'] == 180
    assert rows[sprayed['id']]['semilla_tratada'] == [f'HILEO NT ({number})']

    # Recorded: no longer unregistered. The notebook reads the frozen copy.
    pending = sr.unregistered(TENANT, date(2026, 1, 1), date(2026, 12, 31))['sin_registrar']
    assert use not in [p['operacion_id'] for p in pending]
    uses = {u['operation_id']: u for u in na.seed_use_rows(na._read_register(TENANT, 2026)[0], {})}
    assert uses[use]['lote'] == 'L-2026-11'

    # The efficacy of a use is not assessed.
    with pytest.raises(sr.RecordError) as e:
        sr.update_assessment(TENANT, use, 'user-1')
    assert e.value.code == 'not_a_spraying'


def test_an_unrecorded_use_is_listed_and_a_bare_pesticide_is_refused_and_never_listed():
    crop = make_crop()
    sowing = make_sowing(crop)
    product = make_product()
    use = make_use(sowing, product, crop)
    bare = make_use(sowing, product, crop, linked=False)
    pending = {p['operacion_id']: p for p in sr.unregistered(TENANT, date(2026, 1, 1), date(2026, 12, 31))['sin_registrar']}
    assert pending[use]['tipo'] == 'uso_semilla_tratada' and pending[use]['siembra_id'] == sowing
    assert bare not in pending

    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': bare})
    assert (e.value.status, e.value.code) == (422, 'operation_type_mismatch')
    urn = bare.replace('AgriParcelOperation', 'AgriPhytosanitary')
    assert broker_get(urn)[0] == 404 and _ledger(urn) is None


def test_a_variety_is_not_a_plant_protection_product():
    crop = make_crop()
    use = make_use(make_sowing(crop), make_product(category=('cropVariety',)), crop)
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use})
    assert (e.value.status, e.value.code) == (422, 'product_not_crop_protection')
    urn = use.replace('AgriParcelOperation', 'AgriPhytosanitary')
    assert broker_get(urn)[0] == 404 and _ledger(urn) is None


def test_free_text_product_and_missing_seed_data_are_recorded_with_what_they_lack():
    crop = make_crop()
    use = make_use(make_sowing(crop, quantity=None, batch=None), make_product(number=None, name='Semilla Z'), crop)
    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use})
    assert status == 201 and body['faltan'] == ['numero_registro', 'lote', 'cantidad_semilla_kg']
    legal = _ledger(body['id'])['campos_legales']
    assert legal['producto'] == 'Semilla Z' and legal['numero_en_catalogo'] is None
    rec = broker_get(body['id'])[1]
    assert rec['subtype'] == {'name': 'Semilla Z'} and 'batch' not in rec


def test_a_number_not_in_the_catalogue_is_recorded_and_flagged():
    crop = make_crop()
    use = make_use(make_sowing(crop), make_product(number=f'ES-NONE{uuid.uuid4().hex[:4]}'), crop)
    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use})
    assert status == 201 and _ledger(body['id'])['campos_legales']['numero_en_catalogo'] is False


def _registered_use(batch='L-2026-11'):
    crop = make_crop()
    sowing = make_sowing(crop, batch=batch)
    use = make_use(sowing, make_product(), crop)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use})
    return sowing, use, body['id'], body['id'].rsplit(':', 1)[1]


def test_only_a_use_can_be_withdrawn_for_field_operations():
    _, _, urn, entity_id = _registered_use()
    assert sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'producto quitado', 'u-7', seed_use_only=True)[0] == 200
    assert sr.state(TENANT, urn)[1]['estado'] == 'anulado' and broker_get(urn)[0] == 404
    assert _ledger(urn) and db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s',
                               (urn,))[0]['validacion_detalle']['baja']['por'] == 'u-7'

    # Negative control: a spraying is never withdrawn that way, and stays as it was.
    spraying = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': spraying})
    with pytest.raises(sr.RecordError) as e:
        sr.withdraw(TENANT, 'AgriPhytosanitary', body['id'].rsplit(':', 1)[1], 'm', 'u-7', seed_use_only=True)
    assert (e.value.status, e.value.code) == (403, 'record_manager_required')
    assert sr.state(TENANT, body['id'])[1]['estado'] == 'vigente' and broker_get(body['id'])[0] == 200


def test_a_withdrawn_use_is_revived_with_todays_data_and_its_history():
    sowing, use, urn, entity_id = _registered_use()
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'producto quitado', 'u-7', seed_use_only=True)
    requests.post(f'{ORION}/ngsi-ld/v1/entities/{sowing}/attrs', json={'batch': _prop('L-NUEVO')},
                  headers=_headers(), timeout=10).raise_for_status()
    body = {'operation_id': use, 'reemplazar': True, 'motivo': 'vuelve el producto'}

    # Without the right, or without a reason, it stays withdrawn (410 as before).
    for kwargs, request in (({}, body), ({'revive': True}, {**body, 'motivo': None}),
                            ({'revive': True}, {k: v for k, v in body.items() if k != 'reemplazar'})):
        with pytest.raises(sr.RecordError) as e:
            sr.register(TENANT, 'AgriPhytosanitary', {k: v for k, v in request.items() if v is not None}, 'u-7',
                        **kwargs)
        assert e.value.status == 410
    assert sr.state(TENANT, urn)[1]['estado'] == 'anulado' and broker_get(urn)[0] == 404

    status, answer = sr.register(TENANT, 'AgriPhytosanitary', body, 'u-7', revive=True)
    assert status == 200 and answer['estado'] == 'vigente' and answer['version'] == 2
    assert _ledger(urn)['campos_legales']['lote'] == 'L-NUEVO'
    b_status, rec = broker_get(urn)
    assert b_status == 200 and rec['batch'] == 'L-NUEVO'
    row = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (urn,))[0]
    assert 'baja' not in (row['validacion_detalle'] or {})
    versions = db('SELECT motivo, validacion_detalle FROM cue_registro_siex_version WHERE urn = %s ORDER BY id', (urn,))
    assert [v['motivo'] for v in versions] == ['baja', 'restauracion']
    assert versions[-1]['validacion_detalle']['restauracion']['motivo'] == 'vuelve el producto'
    assert versions[-1]['validacion_detalle']['sustituida_por']['motivo'] == 'vuelve el producto'
    assert versions[-1]['validacion_detalle']['sustituida_por']['por'] == 'u-7'


def test_a_withdrawn_spraying_is_never_revived():
    spraying = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': spraying})
    sr.withdraw(TENANT, 'AgriPhytosanitary', body['id'].rsplit(':', 1)[1], 'm', 'admin-1')
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': spraying, 'reemplazar': True, 'motivo': 'm'},
                    'u-7', revive=True)
    assert e.value.status == 410 and broker_get(body['id'])[0] == 404


def test_a_use_revived_unchanged_is_current_again():
    _, use, urn, entity_id = _registered_use()
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'por error', 'u-7', seed_use_only=True)
    status, answer = sr.register(TENANT, 'AgriPhytosanitary',
                                 {'operation_id': use, 'reemplazar': True, 'motivo': 'era correcto'}, 'u-7', revive=True)
    assert status == 200 and answer['estado'] == 'vigente' and not answer.get('sin_cambios')
    assert sr.state(TENANT, urn)[1]['estado'] == 'vigente' and broker_get(urn)[0] == 200


def test_a_withdrawn_use_whose_operation_is_no_longer_a_use_stays_withdrawn():
    _, use, urn, entity_id = _registered_use()
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'm', 'u-7', seed_use_only=True)
    # Now a plain spraying: reviving would rebuild it as one, so it stays withdrawn.
    requests.delete(f'{ORION}/ngsi-ld/v1/entities/{use}/attrs/hasSowingOperation', headers=_headers(),
                    timeout=10).raise_for_status()
    requests.post(f'{ORION}/ngsi-ld/v1/entities/{use}/attrs', json={'operationType': _prop('spraying')},
                  headers=_headers(), timeout=10).raise_for_status()
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': use, 'reemplazar': True, 'motivo': 'm'}, 'u-7',
                    revive=True)
    assert e.value.status == 410 and sr.state(TENANT, urn)[1]['estado'] == 'anulado'


def test_a_withdrawn_spraying_turned_into_a_use_is_never_revived():
    crop = make_crop()
    sowing = make_sowing(crop)
    spraying = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': spraying})
    sr.withdraw(TENANT, 'AgriPhytosanitary', body['id'].rsplit(':', 1)[1], 'm', 'admin-1')
    requests.post(f'{ORION}/ngsi-ld/v1/entities/{spraying}/attrs', json={
        'operationType': _prop('pesticide'), 'hasSowingOperation': _rel(sowing),
        'hasAgriProductType': _rel(make_product())}, headers=_headers(), timeout=10).raise_for_status()
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': spraying, 'reemplazar': True, 'motivo': 'm'},
                    'u-7', revive=True)
    assert e.value.status == 410 and broker_get(body['id'])[0] == 404
