"""SIEX records against a real PostgreSQL (migrations 001-011) and a real Orion-LD.

Skipped unless CUE_TEST_POSTGRES_URL, CUE_TEST_ORION_URL and CUE_TEST_CONTEXT_URL
are set (local containers only; never a shared or production service). The tests with the real
rules also need CUE_TEST_POSTGRES_ADMIN_URL, to empty the catalogue that the loader fills.
"""

import json
import os
import uuid
from unittest.mock import patch

import psycopg2
import psycopg2.extras
import pytest
import requests

from app import orion_client
from app.applicator_ref import applicator_ref
from app import siex_records as sr
from app.etl import mapa_catalog as mc
from tests.mapa_fixtures import SMALL, cex_product, exports, registry_product, uso

PG = os.getenv('CUE_TEST_POSTGRES_URL')
ADMIN = os.getenv('CUE_TEST_POSTGRES_ADMIN_URL')
ORION = os.getenv('CUE_TEST_ORION_URL')
CTX = os.getenv('CUE_TEST_CONTEXT_URL')
TENANT = 'acme'

pytestmark = pytest.mark.skipif(not (PG and ORION and CTX), reason='live services not configured')


VALIDATIONS = []
REAL_ASSESS = sr.assess_tratamiento
PARCEL = f'urn:ngsi-ld:AgriParcel:{TENANT}:p-1'


@pytest.fixture(autouse=True)
def live_env(monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', PG or '')
    monkeypatch.setenv('CONTEXT_URL', CTX or '')
    monkeypatch.setattr(orion_client, 'ORION_URL', ORION)
    monkeypatch.setattr(orion_client, 'NGSI_LD_CONTEXT_URL', CTX)
    # The product masters are empty here: the legal rules are stubbed as valid,
    # except in the tests that exercise them for real.
    VALIDATIONS.clear()

    def passing(**kw):
        VALIDATIONS.append(kw)
        return {'estado': 'valido', 'causa': None, 'motivos': [], 'avisos': []}
    monkeypatch.setattr(sr, 'assess_tratamiento', passing)
    _ensure_parcel()


def _ensure_parcel(parcel=PARCEL):
    # cropType is the parcel's current crop: it must never reach the record (not the crop of the day).
    body = {'id': parcel, 'type': 'AgriParcel',
            'cropType': {'type': 'Property', 'value': 'trigo'},
            'timeZone': {'type': 'Property', 'value': 'Atlantic/Azores'}}
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities', json=body, headers=_headers(), timeout=10)
    assert r.status_code in (201, 409), r.text


def make_crop(eppo='TRZAX'):
    crop_id = f'urn:ngsi-ld:AgriCrop:{TENANT}:p-1:declared-{uuid.uuid4().hex[:8]}'
    body = {'id': crop_id, 'type': 'AgriCrop', 'name': {'type': 'Property', 'value': 'trigo blando'},
            'relatedSource': {'type': 'Property', 'value': {
                'application': f'urn:ngsi-ld:AgriApp:{TENANT}:eppo-gd', 'applicationEntityId': eppo}}}
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities', json=body, headers=_headers(), timeout=10)
    assert r.status_code == 201, r.text
    return crop_id


def _link():
    # The same Link header the module sends on reads (CONTEXT_URL is set by live_env).
    return orion_client._ngsi_ld_headers(TENANT, with_content_type=False)['Link']


def _headers():
    return {'NGSILD-Tenant': TENANT, 'Fiware-Service': TENANT, 'Content-Type': 'application/json', 'Link': _link()}


def make_op(op_type='spraying', status='completed', crop=None, parcel=PARCEL, **attrs):
    op_id = f'urn:ngsi-ld:AgriParcelOperation:{TENANT}:t-{uuid.uuid4().hex[:10]}'
    body = {
        'id': op_id, 'type': 'AgriParcelOperation',
        'operationType': {'type': 'Property', 'value': op_type},
        'status': {'type': 'Property', 'value': status},
        'endedAt': {'type': 'Property', 'value': {'@type': 'DateTime', '@value': '2026-05-01T10:00:00Z'}},
        'hasAgriParcel': {'type': 'Relationship', 'object': parcel},
    }
    defaults = {
        'spraying': {'productName': 'Producto A', 'productRegistryRef': 'ES-00001', 'productRate': 1.5,
                     'productRateUnit': 'L/ha', 'targetPest': 'Oidio', 'notes': 'nota'},
        'fertilization': {'fertilizerType': 'NPK', 'fertilizerRegistryRef': 'F-1', 'fertilizerRate': 200},
        'harvesting': {},
    }[op_type]
    defaults.update(attrs)
    for k, v in defaults.items():
        if k in ('startedAt', 'endedAt'):
            body[k] = {'type': 'Property', 'value': {'@type': 'DateTime', '@value': v}}
        else:
            body[k] = {'type': 'Property', 'value': v}
    if crop:
        body['hasAgriCrop'] = {'type': 'Relationship', 'object': crop}
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities', json=body, headers=_headers(), timeout=10)
    assert r.status_code == 201, r.text
    return op_id


def broker_get(urn):
    r = requests.get(f'{ORION}/ngsi-ld/v1/entities/{urn}', params={'options': 'keyValues'},
                     headers={'NGSILD-Tenant': TENANT, 'Link': _link()}, timeout=10)
    return r.status_code, (r.json() if r.status_code == 200 else None)


def db(sql, args=()):
    conn = psycopg2.connect(PG)
    conn.cursor_factory = psycopg2.extras.RealDictCursor
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


def test_create_is_idempotent_and_writes_official_record():
    op = make_op()
    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert status == 201 and body['created'] is True
    urn = body['id']
    assert urn == op.replace('AgriParcelOperation', 'AgriPhytosanitary')

    b_status, rec = broker_get(urn)
    assert b_status == 200
    assert rec['type'] == 'AgriPhytosanitary'
    assert rec['subtype'] == {'code': 'ES-00001', 'name': 'Producto A'}
    assert rec['dose'] == '1.5' and rec['infection'] == 'Oidio' and rec['dt'] == '2026-05-01'
    # The broker compacts the parcel link to either alias of the same IRI.
    assert (rec.get('hasAgriParcel') or rec.get('refAgriParcel')) == f'urn:ngsi-ld:AgriParcel:{TENANT}:p-1'

    # The rules never see the parcel's current crop: without a crop on the operation there is none.
    assert (VALIDATIONS[0]['cultivo_eppo'], VALIDATIONS[0]['cultivo_nombre']) == (None, None)
    assert VALIDATIONS[0]['numero_registro'] == 'ES-00001'
    assert body['validacion_estado'] == 'valido'
    assert body['faltan'] == ['superficie_tratada_ha', 'cultivo_o_situacion', 'aplicador', 'equipo']
    row = db('SELECT validacion_estado, campos_legales FROM cue_registro_siex WHERE urn = %s', (urn,))[0]
    assert row['validacion_estado'] == 'valido' and row['campos_legales']['version'] == 1

    status2, body2 = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert status2 == 200 and body2['created'] is False
    assert db('SELECT count(*) AS n FROM cue_registro_siex WHERE urn = %s', (urn,))[0]['n'] == 1


def test_operation_not_completed_leaves_nothing():
    op = make_op(status='incomplete')
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert e.value.status == 409
    urn = op.replace('AgriParcelOperation', 'AgriPhytosanitary')
    assert broker_get(urn)[0] == 404
    assert db('SELECT count(*) AS n FROM cue_registro_siex WHERE urn = %s', (urn,))[0]['n'] == 0


def test_withdraw_then_retry_is_gone_and_restore_brings_it_back():
    op = make_op('fertilization')
    _, body = sr.register(TENANT, 'AgriFertilize', {'operation_id': op})
    urn, entity_id = body['id'], body['id'].rsplit(':', 1)[1]

    assert sr.withdraw(TENANT, 'AgriFertilize', entity_id, 'prueba', 'user-1')[0] == 200
    assert broker_get(urn)[0] == 404
    assert sr.state(TENANT, urn)[1]['estado'] == 'anulado'
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriFertilize', {'operation_id': op})
    assert e.value.status == 410
    assert broker_get(urn)[0] == 404                       # the retry did not recreate it

    assert sr.restore(TENANT, 'AgriFertilize', entity_id, 'prueba', 'user-1')[0] == 200
    b_status, rec = broker_get(urn)
    assert b_status == 200 and rec['dose'] == 200
    motivos = [r['motivo'] for r in db('SELECT motivo FROM cue_registro_siex_version WHERE urn = %s ORDER BY id', (urn,))]
    assert motivos == ['baja', 'restauracion']


def test_replace_updates_and_drops_stale_attributes():
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    urn = body['id']
    assert 'detail' in broker_get(urn)[1]

    # The operation changes: new rate, notes removed.
    requests.patch(f'{ORION}/ngsi-ld/v1/entities/{op}', json={'productRate': {'type': 'Property', 'value': 2}},
                   headers=_headers(), timeout=10).raise_for_status()
    requests.delete(f'{ORION}/ngsi-ld/v1/entities/{op}/attrs/notes', headers=_headers(), timeout=10).raise_for_status()

    status, body2 = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert status == 200 and body2['version'] == 2
    rec = broker_get(urn)[1]
    assert rec['dose'] == '2' and 'detail' not in rec
    assert db('SELECT motivo, version FROM cue_registro_siex_version WHERE urn = %s', (urn,)) == [
        {'motivo': 'reemplazo', 'version': 1}]


def test_record_in_signed_submission_is_frozen():
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    urn, entity_id = body['id'], body['id'].rsplit(':', 1)[1]
    envio = db("INSERT INTO cue_estado_envio (tenant_id, farm_id, estado) VALUES (%s, 'f', 'firmado') RETURNING id",
               (TENANT,))[0]['id']
    sr.link_submission(envio, [{'id': urn}])

    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert (e.value.status, e.value.extra['estado_envio']) == (409, 'firmado')
    with pytest.raises(sr.RecordError) as e:
        sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'prueba', 'user-1')
    assert e.value.status == 409
    assert broker_get(urn)[0] == 200


def test_record_in_draft_submission_can_still_be_replaced():
    # Negative control for the freeze: a draft submission does not lock the record.
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    envio = db("INSERT INTO cue_estado_envio (tenant_id, farm_id, estado) VALUES (%s, 'f', 'validado') RETURNING id",
               (TENANT,))[0]['id']
    sr.link_submission(envio, [{'id': body['id']}])
    assert sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})[0] == 200


def test_failed_broker_delete_is_retriable():
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    urn, entity_id = body['id'], body['id'].rsplit(':', 1)[1]

    with patch('app.siex_records.remove_entity', return_value=(500, {})):
        with pytest.raises(sr.RecordError) as e:
            sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'prueba', 'user-1')
    assert e.value.status == 502 and e.value.extra['retry'] is True
    assert sr.state(TENANT, urn)[1]['estado'] == 'anulado'
    assert broker_get(urn)[0] == 200                       # still in the broker

    assert sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'prueba', 'user-1')[0] == 200
    assert broker_get(urn)[0] == 404
    # The retry did not write a second withdrawal version.
    assert db("SELECT count(*) AS n FROM cue_registro_siex_version WHERE urn = %s AND motivo = 'baja'",
              (urn,))[0]['n'] == 1


def test_applicator_of_another_tenant_is_rejected():
    aid = db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo) VALUES "
             "('tenant-b', 'X', %s) RETURNING id", (uuid.uuid4().hex[:12],))[0]['id']
    op = make_op()
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'aplicador_id': aid})
    assert e.value.status == 422
    assert broker_get(op.replace('AgriParcelOperation', 'AgriPhytosanitary'))[0] == 404


def test_broker_conflict_without_ledger_row_is_recovered():
    # Crash between the broker create and the ledger insert: the retry adopts the entity.
    op = make_op()
    entity_id = op.rsplit(':', 1)[1]
    orion_client.create_entity('AgriPhytosanitary', TENANT, entity_id, {'name': {'type': 'Property', 'value': 'old'}})
    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert status == 201
    assert broker_get(body['id'])[1]['name'] == 'Producto A'


def test_user_start_time_and_crop_of_the_day_are_fixed_in_the_legal_copy():
    crop = make_crop()
    # 10-11 at 23:30 in the Azores: the next UTC date.
    op = complete_op(crop=crop, timeSource='user', startedAt='2026-11-11T00:30:00Z', endedAt='2026-11-11T00:30:00Z',
                     phenologicalStage='07', treatedAreaHa=2.5)
    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert status == 201 and body['faltan'] == []
    rec = broker_get(body['id'])[1]
    assert rec['dt'] == '2026-11-10'
    assert (rec.get('hasAgriCrop') or rec.get('refAgriCrop')) == crop
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert (legal['dia'], legal['hora_inicio'], legal['zona_horaria']) == ('2026-11-10', '23:30', 'Atlantic/Azores')
    assert (legal['cultivo_eppo'], legal['cultivo_fuente'], legal['bbch']) == ('TRZAX', 'relatedSource', '07')
    # The rules got the EPPO code and the name, on the local day.
    assert (VALIDATIONS[0]['cultivo_eppo'], VALIDATIONS[0]['cultivo_nombre']) == ('TRZAX', 'trigo blando')
    assert str(VALIDATIONS[0]['fecha_aplicacion']) == '2026-11-10'


needs_admin = pytest.mark.skipif(not ADMIN, reason='catalogue tests need CUE_TEST_POSTGRES_ADMIN_URL')


def _empty_catalogue():
    admin = psycopg2.connect(ADMIN)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('TRUNCATE cue_producto_ropo, cue_producto_ropo_uso, cue_cultivo_mapa, cue_catalogo_carga')
    admin.close()


def _load_catalogue(usos, fecha='2026-01-01T00:00:00'):
    """A MAPA catalogue dated before the operations (2026-05-01), with ES-00001 and these uses."""
    raw = exports(fecha, cex=[cex_product('ES-00001', 'PRODUCTO A', usos)],
                  registry=[registry_product('ES-00001', 'PRODUCTO A')])
    conn = psycopg2.connect(PG)
    try:
        mc.load(conn, mc.parse(raw, **SMALL))
    finally:
        conn.close()


@needs_admin
def test_empty_catalogue_records_the_treatment_as_not_validated(monkeypatch):
    # Real rules over empty masters: the treatment is recorded, the verdict says why it was not judged.
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    status, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op()})
    assert status == 201 and body['validacion_estado'] == 'no_validado'
    row = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]
    assert row['validacion_detalle']['causa'] == 'catalogo_vacio'
    assert broker_get(body['id'])[0] == 200


@needs_admin
def test_unknown_product_in_a_loaded_catalogue_is_recorded_as_not_validated(monkeypatch):
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    _load_catalogue([uso(agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha', plazo='NP')])
    status, body = sr.register(TENANT, 'AgriPhytosanitary',
                               {'operation_id': make_op(productRegistryRef='ES-99999')})
    assert status == 201 and body['validacion_estado'] == 'no_validado'
    row = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]
    assert row['validacion_detalle']['causa'] == 'registro_no_encontrado'
    assert row['validacion_detalle']['version_catalogo'] == '2026-01-01'


def test_replace_keeps_the_whole_previous_version():
    op = make_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    _set_op(op, treatedAreaHa=2.0)
    _, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert again['version'] == 2
    old = db('SELECT version, validacion_estado, campos_legales FROM cue_registro_siex_version WHERE urn = %s',
             (body['id'],))[0]
    assert (old['version'], old['validacion_estado'], old['campos_legales']['version']) == (1, 'valido', 1)
    cur = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert cur['version'] == 2


def test_failed_send_without_ticket_does_not_freeze():
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    envio = db("INSERT INTO cue_estado_envio (tenant_id, farm_id, estado) VALUES (%s, 'f', 'rechazado_con_errores') "
               "RETURNING id", (TENANT,))[0]['id']
    sr.link_submission(envio, [{'id': body['id']}])
    assert sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})[0] == 200

    # With a ticket the administration holds it: frozen.
    db("UPDATE cue_estado_envio SET id_ticket = 'T-1' WHERE id = %s", (envio,))
    with pytest.raises(sr.RecordError) as e:
        sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert e.value.status == 409


def test_replace_keeps_applicator_when_omitted():
    aid = db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo) VALUES "
             "(%s, 'A', %s) RETURNING id", (TENANT, uuid.uuid4().hex[:12]))[0]['id']
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'aplicador_id': aid})
    _set_op(op, treatedAreaHa=2.0)
    sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert db('SELECT aplicador_id FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['aplicador_id'] == aid
    assert db('SELECT aplicador_id FROM cue_registro_siex_version WHERE urn = %s', (body['id'],))[0]['aplicador_id'] == aid


def _applicator(tenant=TENANT, activo=True):
    return db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo, activo) VALUES "
              "(%s, 'A', %s, %s) RETURNING id", (tenant, uuid.uuid4().hex[:12], activo))[0]['id']


def _operator(op, ref):
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities/{op}/attrs',
                      json={'hasOperator': {'type': 'Relationship', 'object': ref}}, headers=_headers(), timeout=10)
    assert r.status_code == 204, r.text


def complete_op(**attrs):
    """A spraying with the equipment and an applicator of the master (Orden APA/204/2023 annex II §II.3)."""
    op = make_op(machine=[{'idmachine': 'ROMA-1'}], **attrs)
    _operator(op, applicator_ref(TENANT, _applicator()))
    return op


def _ledger_applicator(urn):
    return db('SELECT aplicador_id FROM cue_registro_siex WHERE urn = %s', (urn,))[0]['aplicador_id']


def test_the_applicator_the_operation_names_is_recorded():
    from app.applicator_ref import applicator_ref
    left = _applicator(activo=False)  # made the treatment, has left since: still its applicator
    op = make_op()
    _operator(op, applicator_ref(TENANT, left))
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert _ledger_applicator(body['id']) == left
    copy = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert copy['aplicador']['id'] == left


def test_an_explicit_applicator_wins_and_a_foreign_reference_names_nobody():
    from app.applicator_ref import applicator_ref
    mine, foreign = _applicator(), _applicator(tenant='tenant-b')
    op = make_op()
    _operator(op, applicator_ref(TENANT, mine))
    other = _applicator()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'aplicador_id': other})
    assert _ledger_applicator(body['id']) == other
    op2 = make_op()
    _operator(op2, applicator_ref('tenant-b', foreign))  # another tenant's master row: never resolved
    _, body2 = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op2})
    assert _ledger_applicator(body2['id']) is None
    op3 = make_op()
    _operator(op3, applicator_ref(TENANT, foreign))  # this tenant's form, another tenant's row: the SQL refuses it
    _, body3 = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op3})
    assert _ledger_applicator(body3['id']) is None


def test_an_applicator_who_left_is_not_current_staff_and_stays_on_the_treatments_made():
    from app.notebook_aggregator import _fetch_legal_masters, _read_register, treatment_rows
    current = _applicator()
    left = _applicator()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op(), 'aplicador_id': left})
    db('UPDATE cue_aplicador_ropo SET activo = false WHERE id = %s', (left,))
    _, applicators = _fetch_legal_masters(TENANT)
    ids = [a['id'] for a in applicators]
    assert current in ids and left not in ids and all(a['tenant_id'] == TENANT for a in applicators)
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    rows = [r for year in {int(legal['dia'][:4])} for r in treatment_rows(_read_register(TENANT, year)[0], {})]
    [row] = [r for r in rows if r['registro_id'] == body['id']]
    assert legal['aplicador']['nombre'] and row['aplicador'].startswith(legal['aplicador']['nombre'])


def test_on_replace_the_operation_applicator_replaces_the_stored_one():
    from app.applicator_ref import applicator_ref
    first, second = _applicator(), _applicator()
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'aplicador_id': first})
    _operator(op, applicator_ref(TENANT, second))
    sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert _ledger_applicator(body['id']) == second


def test_withdrawn_record_left_in_broker_blocks_documents():
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id = body['id'].rsplit(':', 1)[1]
    with patch('app.siex_records.remove_entity', return_value=(500, {})):
        with pytest.raises(sr.RecordError):
            sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'prueba', 'user-1')
    in_broker = [{'id': body['id']}]
    with pytest.raises(sr.RecordError) as e:
        sr.require_current(TENANT, in_broker, [])
    assert (e.value.status, e.value.extra['urns']) == (409, [body['id']])
    # A current record passes.
    _, other = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op()})
    sr.require_current(TENANT, [{'id': other['id']}], [])


def test_notebook_reads_record_states_from_the_ledger():
    from app.notebook_aggregator import _fetch_record_states
    op = make_op()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    other = make_op()
    states = _fetch_record_states(TENANT, 'AgriPhytosanitary', [op, other])
    assert states == {op: 'vigente'}
    sr.withdraw(TENANT, 'AgriPhytosanitary', body['id'].rsplit(':', 1)[1], 'prueba', 'user-1')
    assert _fetch_record_states(TENANT, 'AgriPhytosanitary', [op]) == {op: 'anulado'}


def test_land_situation_completes_a_treatment_without_crop():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['faltan'] == ['cultivo_o_situacion']
    entity_id = body['id'].rsplit(':', 1)[1]
    before = broker_get(body['id'])[1]
    status, done = sr.complete_land_situation(TENANT, entity_id, {'situacion_tierra': ' barbecho '})
    assert status == 200 and done['version'] == 2 and done['faltan'] == []
    assert broker_get(body['id'])[1] == before            # nothing written to the broker
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert (legal['situacion_tierra'], legal['version']) == ('barbecho', 2)
    old = db('SELECT motivo, campos_legales FROM cue_registro_siex_version WHERE urn = %s', (body['id'],))
    assert [(o['motivo'], o['campos_legales']['situacion_tierra']) for o in old] == [('complecion', None)]
    # Not needed any more.
    with pytest.raises(sr.RecordError) as e:
        sr.complete_land_situation(TENANT, entity_id, {'situacion_tierra': 'otra'})
    assert (e.value.status, e.value.code) == (409, 'land_situation_not_needed')
    # A replacement while the operation still has no crop keeps it.
    _set_op(op, treatedAreaHa=2.0)
    _, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert again['faltan'] == []
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert (legal['situacion_tierra'], legal['version']) == ('barbecho', 3)


def test_land_situation_refused_when_a_crop_is_known_or_withdrawn():
    op = make_op(crop=make_crop(), treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id = body['id'].rsplit(':', 1)[1]
    with pytest.raises(sr.RecordError) as e:
        sr.complete_land_situation(TENANT, entity_id, {'situacion_tierra': 'barbecho'})
    assert e.value.code == 'land_situation_not_needed'
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'prueba', 'user-1')
    with pytest.raises(sr.RecordError) as e:
        sr.complete_land_situation(TENANT, entity_id, {'situacion_tierra': 'barbecho'})
    assert e.value.status == 410


@needs_admin
def test_revalidate_after_a_catalogue_load_changes_only_the_verdict(monkeypatch):
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    op = make_op(crop=make_crop(), treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['validacion_estado'] == 'no_validado'
    _load_catalogue([uso(agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha', plazo='NP')])
    status, out = sr.revalidate(TENANT)
    assert status == 200 and out['catalogo'] == '2026-01-01'
    assert {'id': body['id'], 'antes': 'no_validado', 'despues': 'valido'} in out['cambiados']
    row = db('SELECT validacion_estado, version FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]
    assert (row['validacion_estado'], row['version']) == ('valido', 1)
    assert db('SELECT count(*) AS n FROM cue_registro_siex_version WHERE urn = %s', (body['id'],))[0]['n'] == 0


@needs_admin
def test_a_valid_verdict_is_judged_again_when_a_load_dated_before_the_treatment_arrives(monkeypatch):
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    _load_catalogue([uso(agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha', plazo='NP')])
    op = make_op(crop=make_crop(), treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['validacion_estado'] == 'valido'
    # Control: with no newer load, a valid verdict is left alone.
    _, out = sr.revalidate(TENANT)
    assert body['id'] not in [c['id'] for c in out['cambiados']]
    # A later export dated before the treatment (2026-05-01) withdraws the wheat use.
    _load_catalogue([uso('0103010201000000', 'Ajo', agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha',
                         plazo='NP')], fecha='2026-04-01T00:00:00')
    _, out = sr.revalidate(TENANT)
    assert {'id': body['id'], 'antes': 'valido', 'despues': 'no_valido'} in out['cambiados']
    row = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]
    assert row['validacion_detalle']['version_catalogo'] == '2026-04-01'


@needs_admin
def test_a_harvest_inside_the_safety_interval_turns_a_valid_treatment_not_valid(monkeypatch):
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    _load_catalogue([uso(agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha', plazo='60')])
    parcel = f'urn:ngsi-ld:AgriParcel:{TENANT}:p-h{uuid.uuid4().hex[:6]}'
    _ensure_parcel(parcel)
    op = make_op(crop=make_crop(), treatedAreaHa=1.0, parcel=parcel)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['validacion_estado'] == 'valido'
    detail = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['validacion_detalle']
    assert [a['cosecha_no_antes_de'] for a in detail['avisos'] if a['rule'] == 'plazo_seguridad_pendiente'] == ['2026-06-30']
    # Control: a harvest on another parcel changes nothing.
    make_op('harvesting', endedAt='2026-05-20T10:00:00Z', parcel=PARCEL)
    _, out = sr.revalidate(TENANT)
    assert body['id'] not in [c['id'] for c in out['cambiados']]
    # A harvest of the treated parcel 19 days after the treatment.
    make_op('harvesting', endedAt='2026-05-20T10:00:00Z', parcel=parcel)
    _, out = sr.revalidate(TENANT)
    assert {'id': body['id'], 'antes': 'valido', 'despues': 'no_valido'} in out['cambiados']
    detail = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['validacion_detalle']
    assert [m['rule'] for m in detail['motivos']] == ['plazo_seguridad']
    # The next run keeps it: the harvest is read again, the verdict does not fall back to valid.
    _, out = sr.revalidate(TENANT)
    assert body['id'] not in [c['id'] for c in out['cambiados']]


@needs_admin
def test_a_treatment_recorded_after_its_harvest_is_judged_on_it(monkeypatch):
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    _load_catalogue([uso(agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha', plazo='60')])
    parcel = f'urn:ngsi-ld:AgriParcel:{TENANT}:p-r{uuid.uuid4().hex[:6]}'
    _ensure_parcel(parcel)
    make_op('harvesting', endedAt='2026-05-20T10:00:00Z', parcel=parcel)
    op = make_op(crop=make_crop(), treatedAreaHa=1.0, parcel=parcel)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['validacion_estado'] == 'no_valido'
    # Replacing it does not drop the harvest either.
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert body['validacion_estado'] == 'no_valido'


@needs_admin
def test_an_interval_in_text_is_judged_again_once_the_parcel_has_a_harvest(monkeypatch):
    monkeypatch.setattr(sr, 'assess_tratamiento', REAL_ASSESS)
    _empty_catalogue()
    _load_catalogue([uso(agente='Oidio', dmin=1.0, dmax=2.0, unidad='l/ha', plazo='HASTA BBCH 69')])
    parcel = f'urn:ngsi-ld:AgriParcel:{TENANT}:p-t{uuid.uuid4().hex[:6]}'
    _ensure_parcel(parcel)
    op = make_op(crop=make_crop(), treatedAreaHa=1.0, parcel=parcel)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['validacion_estado'] == 'valido'
    _, out = sr.revalidate(TENANT)
    assert body['id'] not in [c['id'] for c in out['cambiados']]  # control: no harvest yet
    make_op('harvesting', endedAt='2026-05-20T10:00:00Z', parcel=parcel)
    _, out = sr.revalidate(TENANT)
    assert {'id': body['id'], 'antes': 'valido', 'despues': 'no_validado'} in out['cambiados']
    detail = db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['validacion_detalle']
    assert detail['causa'] == 'plazo_no_interpretable'


def test_only_valid_complete_treatments_can_be_sent():
    ok_op = complete_op(crop=make_crop(), treatedAreaHa=1.0)
    _, ok = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': ok_op})
    _, incomplete = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op()})
    sr.require_submittable(TENANT, [{'id': ok['id']}])
    with pytest.raises(sr.RecordError) as e:
        sr.require_submittable(TENANT, [{'id': ok['id']}, {'id': incomplete['id']}])
    assert e.value.extra['registros'] == [{'id': incomplete['id'], 'motivos': [
        'falta_superficie_tratada_ha', 'falta_cultivo_o_situacion', 'falta_aplicador', 'falta_equipo']}]
    # A row written by an older cue (no legal copy) waits for a new registration.
    db('UPDATE cue_registro_siex SET campos_legales = NULL, validacion_estado = NULL WHERE urn = %s', (ok['id'],))
    with pytest.raises(sr.RecordError) as e:
        sr.require_submittable(TENANT, [{'id': ok['id']}])
    assert e.value.extra['registros'][0]['motivos'] == ['copia_legal_ausente']
    sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': ok_op, 'reemplazar': True})
    sr.require_submittable(TENANT, [{'id': ok['id']}])


def test_export_reads_the_ledger_with_withdrawn_and_legacy_rows():
    from datetime import date
    day = '2026-03-1' + str(uuid.uuid4().int % 10)
    ok_op = make_op(crop=make_crop(), treatedAreaHa=1.0, endedAt=f'{day}T12:00:00Z')
    _, ok = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': ok_op})
    _, gone = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op(endedAt=f'{day}T12:00:00Z')})
    sr.withdraw(TENANT, 'AgriPhytosanitary', gone['id'].rsplit(':', 1)[1], 'prueba', 'user-1')
    _, legacy = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op(endedAt=f'{day}T12:00:00Z')})
    db('UPDATE cue_registro_siex SET campos_legales = NULL, validacion_estado = NULL WHERE urn = %s', (legacy['id'],))
    rows = {r['registro_id']: r for r in sr.export_register(TENANT, date.fromisoformat(day), date.fromisoformat(day))}
    assert {ok['id'], gone['id'], legacy['id']} <= set(rows)
    assert (rows[ok['id']]['copia_legal'], rows[ok['id']]['cultivo_eppo']) == ('presente', 'TRZAX')
    assert rows[gone['id']]['estado_registro'] == 'anulado'
    assert (rows[legacy['id']]['copia_legal'], rows[legacy['id']]['fecha']) == ('ausente', day)
    # Other tenants never appear.
    assert all(r['registro_id'].startswith(f'urn:ngsi-ld:AgriPhytosanitary:{TENANT}:') for r in rows.values())


def test_state_tells_a_corrector_what_the_record_holds():
    from app.applicator_ref import applicator_ref
    op = make_op(machine=[{'idmachine': 'ROMA-5'}])
    mine = db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo, activo) VALUES "
              "(%s, 'A', %s, true) RETURNING id", (TENANT, uuid.uuid4().hex[:12]))[0]['id']
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities/{op}/attrs',
                      json={'hasOperator': {'type': 'Relationship', 'object': applicator_ref(TENANT, mine)}},
                      headers=_headers(), timeout=10)
    assert r.status_code == 204, r.text
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    status, st = sr.state(TENANT, body['id'])
    assert status == 200
    assert (st['estado'], st['bloqueo_envio'], st['validacion_estado']) == ('vigente', None, 'valido')
    assert (st['aplicador_ref'], st['equipo_roma']) == (applicator_ref(TENANT, mine), 'ROMA-5')
    assert 'nombre' not in st and 'nif' not in st  # never the applicator's personal data
    # A corrector finds the record from the operation id alone (the link may be missing): same id, record type.
    assert st['operation_id'] == op
    assert body['id'] == op.replace('urn:ngsi-ld:AgriParcelOperation:', 'urn:ngsi-ld:AgriPhytosanitary:', 1)

    # A submission the administration holds locks it; a draft one does not.
    draft = db("INSERT INTO cue_estado_envio (tenant_id, farm_id, estado) VALUES (%s, 'f', 'validado') RETURNING id",
               (TENANT,))[0]['id']
    sr.link_submission(draft, [{'id': body['id']}])
    assert sr.state(TENANT, body['id'])[1]['bloqueo_envio'] is None
    signed = db("INSERT INTO cue_estado_envio (tenant_id, farm_id, estado) VALUES (%s, 'f', 'firmado') RETURNING id",
                (TENANT,))[0]['id']
    sr.link_submission(signed, [{'id': body['id']}])
    assert sr.state(TENANT, body['id'])[1]['bloqueo_envio'] == 'firmado'


def test_state_of_a_record_without_applicator_or_equipment():
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op()})
    st = sr.state(TENANT, body['id'])[1]
    assert (st['aplicador_ref'], st['equipo_roma']) == (None, None)
    assert sr.state('tenant-b', body['id'])[0] == 404  # another tenant never reads it


def test_state_says_whether_a_proposed_applicator_is_in_the_master():
    from app.applicator_ref import applicator_ref
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': make_op()})
    left = db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo, activo) VALUES "
              "(%s, 'A', %s, false) RETURNING id", (TENANT, uuid.uuid4().hex[:12]))[0]['id']
    other = db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo, activo) VALUES "
               "('tenant-b', 'B', %s, true) RETURNING id", (uuid.uuid4().hex[:12],))[0]['id']
    valid = lambda ref: sr.state(TENANT, body['id'], ref)[1]['aplicador_propuesto_valido']  # noqa: E731
    assert valid(applicator_ref(TENANT, left)) is True             # left since: still who applied it
    assert valid(applicator_ref(TENANT, 999999999)) is False       # no such row
    assert valid(applicator_ref('tenant-b', other)) is False       # another tenant's reference
    assert valid(f'urn:nkz:cue:{TENANT}:aplicador:{other}') is False  # this tenant's form, another tenant's row
    assert valid('Ana') is False
    assert 'aplicador_propuesto_valido' not in sr.state(TENANT, body['id'])[1]
    # Without a record the answer still says it (a correction checks it before registering).
    missing = body['id'] + 'x'
    status, st = sr.state(TENANT, missing, applicator_ref(TENANT, left))
    assert status == 404 and st['aplicador_propuesto_valido'] is True


def _set_operator(op, ref):
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities/{op}/attrs',
                      json={'hasOperator': {'type': 'Relationship', 'object': ref}}, headers=_headers(), timeout=10)
    assert r.status_code == 204, r.text


def test_state_after_a_rebuild_is_what_a_corrector_predicts():
    """field-ops decides whether a record lags from state(): a rebuild must give what it predicts."""
    from app.applicator_ref import applicator_ref
    row_applicator = db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, numero_carne_ropo, activo) VALUES "
                        "(%s, 'A', %s, true) RETURNING id", (TENANT, uuid.uuid4().hex[:12]))[0]['id']
    # The operation names nobody and the row holds one: a rebuild keeps the row's.
    op = make_op(equipmentRoma='ROMA-L')
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'aplicador_id': row_applicator})
    sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    st = sr.state(TENANT, body['id'])[1]
    assert st['aplicador_ref'] == applicator_ref(TENANT, row_applicator)
    assert st['equipo_roma'] == 'ROMA-L'  # only the legacy name: read as the equipment
    # The operation names an id this tenant's master does not have: a rebuild records nobody.
    _set_operator(op, applicator_ref(TENANT, 999999999))
    sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert sr.state(TENANT, body['id'])[1]['aplicador_ref'] is None


def test_applicator_and_equipment_are_required_to_send():
    op = make_op(crop=make_crop(), treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['faltan'] == ['aplicador', 'equipo']
    with pytest.raises(sr.RecordError) as e:
        sr.require_submittable(TENANT, [{'id': body['id']}])
    assert e.value.extra['registros'][0]['motivos'] == ['falta_aplicador', 'falta_equipo']
    # Corrected on the operation and registered again: now it can be sent.
    _operator(op, applicator_ref(TENANT, _applicator()))
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities/{op}/attrs',
                      json={'machine': {'type': 'Property', 'value': [{'idmachine': 'ROMA-1'}]}},
                      headers=_headers(), timeout=10)
    assert r.status_code == 204, r.text
    _, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert again['faltan'] == []
    sr.require_submittable(TENANT, [{'id': body['id']}])


def test_a_stored_copy_keeps_what_it_lacked_when_it_was_built():
    """Owner decision (9-12): stored copies stay as they are; the new fields apply to new or re-registered ones."""
    op = complete_op(crop=make_crop(), treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    # A copy built before the rule: no applicator, nothing missing.
    db("UPDATE cue_registro_siex SET campos_legales = campos_legales - 'aplicador' - 'equipo_roma' "
       "WHERE urn = %s", (body['id'],))
    sr.require_submittable(TENANT, [{'id': body['id']}])
    # Control: the same copy with the rule applied cannot be sent.
    db("UPDATE cue_registro_siex SET campos_legales = jsonb_set(campos_legales, '{faltan}', '[\"aplicador\"]') "
       "WHERE urn = %s", (body['id'],))
    with pytest.raises(sr.RecordError):
        sr.require_submittable(TENANT, [{'id': body['id']}])


def test_completing_the_land_situation_applies_the_new_fields():
    """Owner decision (9-12): completing the land situation is a new version, judged by the current rules."""
    op = make_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['faltan'] == ['cultivo_o_situacion', 'aplicador', 'equipo']
    # Built under the old rules: only the land situation was missing.
    db("UPDATE cue_registro_siex SET campos_legales = jsonb_set(campos_legales, '{faltan}', '[\"cultivo_o_situacion\"]') "
       "WHERE urn = %s", (body['id'],))
    _, done = sr.complete_land_situation(TENANT, body['id'].rsplit(':', 1)[1], {'situacion_tierra': 'barbecho'})
    assert done['faltan'] == ['aplicador', 'equipo']


def test_treated_enclosures_are_confirmed_kept_and_offered_again():
    parcel = f'urn:ngsi-ld:AgriParcel:{TENANT}:p-{uuid.uuid4().hex[:8]}'
    _ensure_parcel(parcel)
    value = [{'reference': r, 'overlapAreaHa': 1.0, 'sigpacUse': 'TA'} for r in ('31:1:0:0:1:1:1', '31:1:0:0:1:1:2')]
    r = requests.post(f'{ORION}/ngsi-ld/v1/entities/{parcel}/attrs', headers=_headers(), timeout=10,
                      json={'sigpacEnclosures': {'type': 'Property', 'value': value}})
    assert r.status_code in (200, 204), r.text
    op = complete_op(parcel=parcel, treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert body['faltan'] == ['cultivo_o_situacion', 'recintos_tratados']
    assert sr.last_enclosures(TENANT, parcel) == []
    entity_id = body['id'].rsplit(':', 1)[1]
    status, done = sr.complete_enclosures(TENANT, entity_id, {'recintos': ['31:1:0:0:1:1:2']})
    assert status == 200 and done['version'] == 2 and done['faltan'] == ['cultivo_o_situacion']
    old = db('SELECT motivo, campos_legales FROM cue_registro_siex_version WHERE urn = %s', (body['id'],))
    assert [(o['motivo'], o['campos_legales']['recintos_sigpac']) for o in old] == [('complecion', 'sin_indicar')]
    assert sr.last_enclosures(TENANT, parcel) == ['31:1:0:0:1:1:2']
    assert sr.last_enclosures('other-tenant', parcel) == []
    _, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert again['faltan'] == ['cultivo_o_situacion']
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'prueba', 'user-1')
    assert sr.last_enclosures(TENANT, parcel) == []


def test_the_reason_of_a_withdrawal_is_kept_and_so_is_the_one_of_its_restoration():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id = body['id'].rsplit(':', 1)[1]

    def detail():
        return db('SELECT validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['validacion_detalle']
    before = detail()
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, ' duplicado ', 'user-1')
    gone = detail()
    assert (gone['baja']['motivo'], gone['baja']['por']) == ('duplicado', 'user-1') and gone['causa'] == before['causa']
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'otro', 'user-2')  # a retry keeps the first reason
    assert detail()['baja'] == gone['baja']
    sr.restore(TENANT, 'AgriPhytosanitary', entity_id, 'era bueno', 'user-2')
    assert detail() == before
    kept = db('SELECT motivo, validacion_detalle FROM cue_registro_siex_version WHERE urn = %s ORDER BY id', (body['id'],))
    assert [k['motivo'] for k in kept] == ['baja', 'restauracion']
    assert kept[1]['validacion_detalle']['baja']['motivo'] == 'duplicado'
    assert kept[1]['validacion_detalle']['restauracion']['motivo'] == 'era bueno'


def test_unregistered_lists_a_completed_spraying_until_it_is_recorded():
    from datetime import date
    op = complete_op(treatedAreaHa=1.0)
    ids = lambda: [r['operacion_id'] for r in sr.unregistered(TENANT, date(2026, 1, 1), date(2026, 12, 31))['sin_registrar']]
    assert op in ids()
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    assert op not in ids()
    sr.withdraw(TENANT, 'AgriPhytosanitary', body['id'].rsplit(':', 1)[1], 'prueba', 'user-1')
    assert op not in ids()


def _set_op(op, **values):
    requests.patch(f'{ORION}/ngsi-ld/v1/entities/{op}',
                   json={k: {'type': 'Property', 'value': v} for k, v in values.items()},
                   headers={**_headers(), 'Content-Type': 'application/merge-patch+json'}, timeout=10).raise_for_status()


def test_a_correction_is_a_new_version_and_the_old_one_is_kept_whole():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id = body['id'].rsplit(':', 1)[1]
    before = db('SELECT campos_legales, snapshot, validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]
    _set_op(op, productRate=1.25)
    status, again = sr.register(TENANT, 'AgriPhytosanitary',
                                {'operation_id': op, 'reemplazar': True, 'motivo': 'dosis mal escrita'}, 'user-1')
    assert (status, again['id'], again['version']) == (200, body['id'], 2)
    old = db('SELECT * FROM cue_registro_siex_version WHERE urn = %s', (body['id'],))[0]
    assert old['campos_legales'] == before['campos_legales'] and old['snapshot'] == before['snapshot']
    why = old['validacion_detalle'].pop('sustituida_por')
    assert (why['motivo'], why['por']) == ('dosis mal escrita', 'user-1') and old['validacion_detalle'] == before['validacion_detalle']
    now = db('SELECT campos_legales, validacion_detalle FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]
    assert now['campos_legales']['dosis'] == 1.25 and 'sustituida_por' not in (now['validacion_detalle'] or {})
    _, listed = sr.versions(TENANT, 'AgriPhytosanitary', entity_id)
    [v] = listed['versiones']
    assert (v['version'], v['cambio'], v['motivo'], v['dosis']) == (1, 'reemplazo', 'dosis mal escrita', before['campos_legales']['dosis'])
    assert 'user-1' not in json.dumps(listed)


def test_a_rebuild_that_changes_nothing_keeps_the_version():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    _, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True, 'motivo': 'x'}, 'user-1')
    assert again['sin_cambios'] is True and again['version'] == 1
    assert db('SELECT 1 FROM cue_registro_siex_version WHERE urn = %s', (body['id'],)) == []
    _set_op(op, productRate=3.0)
    _, changed = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True, 'motivo': 'x'}, 'user-1')
    assert 'sin_cambios' not in changed and changed['version'] == 2


def test_versions_tell_each_change_with_its_own_reason():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id = body['id'].rsplit(':', 1)[1]
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'duplicado', 'user-1')
    sr.restore(TENANT, 'AgriPhytosanitary', entity_id, 'era bueno', 'user-1')
    sr.withdraw(TENANT, 'AgriPhytosanitary', entity_id, 'segunda baja', 'user-1')
    _, listed = sr.versions(TENANT, 'AgriPhytosanitary', entity_id)
    assert [(v['cambio'], v['motivo']) for v in listed['versiones']] == [
        ('baja', 'segunda baja'), ('restauracion', 'era bueno'), ('baja', 'duplicado')]
    with pytest.raises(sr.RecordError) as e:
        sr.versions('tenant-b', 'AgriPhytosanitary', entity_id)
    assert e.value.status == 404


def test_the_land_situation_and_the_confirmed_enclosures_survive_a_correction():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id = body['id'].rsplit(':', 1)[1]
    sr.complete_land_situation(TENANT, entity_id, {'situacion_tierra': 'barbecho'})
    _set_op(op, endedAt={'@type': 'DateTime', '@value': '2026-05-09T12:00:00Z'})
    sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True, 'motivo': 'x'}, 'user-1')
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert (legal['dia'], legal['situacion_tierra']) == ('2026-05-09', 'barbecho')


def test_a_corrected_operation_without_a_record_is_still_unregistered():
    from datetime import date
    op = complete_op(treatedAreaHa=1.0)
    _set_op(op, productRate=3.0, endedAt={'@type': 'DateTime', '@value': '2026-05-09T12:00:00Z'},
            modificationLog=[{'field': 'productRate', 'old': 1, 'new': 3.0, 'method': 'manual_correction'}])
    rows = sr.unregistered(TENANT, date(2026, 1, 1), date(2026, 12, 31))['sin_registrar']
    assert [r['fecha'] for r in rows if r['operacion_id'] == op] == ['2026-05-09']


def _adviser(tenant=TENANT, nivel='asesor_gip', activo=True):
    return db("INSERT INTO cue_aplicador_ropo (tenant_id, nombre, nif, numero_carne_ropo, nivel_capacitacion, activo) VALUES "
              "(%s, 'B', 'N2', %s, %s, %s) RETURNING id", (tenant, uuid.uuid4().hex[:12], nivel, activo))[0]['id']


def test_the_adviser_is_kept_on_the_record_through_a_rebuild():
    op = complete_op(treatedAreaHa=1.0)
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    entity_id, before = body['id'].rsplit(':', 1)[1], broker_get(body['id'])[1]
    named = {'asesor_id': _adviser(), 'asesor_validado_el': '2026-05-03'}
    assert sr.complete_adviser(TENANT, entity_id, named, 'user-7')[1]['version'] == 2
    assert sr.complete_adviser(TENANT, entity_id, named, 'user-7')[1]['version'] == 2      # the same one again
    assert broker_get(body['id'])[1] == before                                   # nothing to the broker
    [kept] = db('SELECT motivo, validacion_detalle FROM cue_registro_siex_version WHERE urn = %s', (body['id'],))
    why = kept['validacion_detalle']['sustituida_por']
    assert (kept['motivo'], why['motivo'], why['por']) == ('complecion', 'asesor', 'user-7') and why['en']
    assert 'sustituida_por' not in (_held(body['id'])['validacion_detalle'] or {})
    assert sr.versions(TENANT, 'AgriPhytosanitary', entity_id)[1]['versiones'][0]['motivo'] == 'asesor'
    _, again = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})
    assert again['sin_cambios'] is True and again['version'] == 2
    _set_op(op, efficacy='good')
    assert sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op, 'reemplazar': True})[1]['version'] == 3
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    history = sr.versions(TENANT, 'AgriPhytosanitary', entity_id)[1]
    assert [v['asesor_nombre'] for v in history['versiones']] == ['B', None] and 'N2' not in json.dumps(history)
    assert (legal['asesor']['id'], legal['asesor_validado_el'], legal['eficacia']) == (named['asesor_id'], '2026-05-03', 'good')


def test_only_an_active_adviser_of_this_tenant_can_be_named():
    op = complete_op(treatedAreaHa=1.0)
    entity_id = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})[1]['id'].rsplit(':', 1)[1]
    for other in (_adviser(tenant='tenant-b'), _adviser(nivel='cualificado'), _adviser(activo=False)):
        with pytest.raises(sr.RecordError) as e:
            sr.complete_adviser(TENANT, entity_id, {'asesor_id': other, 'asesor_validado_el': '2026-05-03'}, 'user-7')
        assert (e.value.status, e.value.code) == (422, 'asesor_invalid')


def test_the_legal_copy_states_the_variety_and_the_identity_number():
    crop = f'urn:ngsi-ld:AgriCrop:{TENANT}:{uuid.uuid4().hex[:8]}'
    requests.post(f'{ORION}/ngsi-ld/v1/entities', headers=_headers(), timeout=10, json={
        'id': crop, 'type': 'AgriCrop', 'name': {'type': 'Property', 'value': 'Wheat'},
        'variety': {'type': 'Property', 'value': 'Variety A'}}).raise_for_status()
    op = make_op(crop=crop, machine=[{'idmachine': 'ROMA-1'}])
    _operator(op, applicator_ref(TENANT, _adviser(nivel='cualificado')))
    _, body = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})
    legal = db('SELECT campos_legales FROM cue_registro_siex WHERE urn = %s', (body['id'],))[0]['campos_legales']
    assert (legal['cultivo_variedad'], legal['aplicador']['nif']) == ('Variety A', 'N2')
    assert 'N2' not in json.dumps(broker_get(body['id'])[1])


def _held(urn):
    return db('SELECT version, snapshot, campos_legales, validacion_estado, validacion_detalle, validado_en, aplicador_id '
              'FROM cue_registro_siex WHERE urn = %s', (urn,))[0]


def test_an_assessment_brings_the_result_and_nothing_else(monkeypatch):
    op = complete_op(treatedAreaHa=1.0)
    urn = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})[1]['id']
    before, broker_before = _held(urn), broker_get(urn)[1]
    # Meanwhile the dose changes on the operation, unfit for a record, and the catalogue would judge otherwise.
    _set_op(op, productRate='not a number', productName='Producto B', efficacy='good', notes='few left')
    monkeypatch.setattr(sr, 'assess_tratamiento', lambda **kw: pytest.fail('the verdict was judged again'))
    _, answer = sr.update_assessment(TENANT, op, 'user-1')
    assert answer['version'] == 2 and answer['validacion_estado'] == before['validacion_estado']
    after = _held(urn)
    for k in ('validacion_estado', 'validacion_detalle', 'validado_en', 'aplicador_id'):
        assert after[k] == before[k]
    assert after['campos_legales'] == {**before['campos_legales'], 'version': 2, 'eficacia': 'good', 'observaciones': 'few left'}
    assert {**after['snapshot'], 'efficacy': 0, 'detail': 0} == {**before['snapshot'], 'efficacy': 0, 'detail': 0}
    broker = broker_get(urn)[1]
    assert (broker['efficacy'], broker['detail']) == ({'name': 'good'}, 'few left')
    assert {k: v for k, v in broker.items() if k not in ('efficacy', 'detail')} == \
        {k: v for k, v in broker_before.items() if k not in ('efficacy', 'detail')}
    old = db('SELECT version, motivo, campos_legales, validacion_detalle FROM cue_registro_siex_version WHERE urn = %s', (urn,))
    assert [(o['version'], o['motivo']) for o in old] == [(1, 'reemplazo')] and old[0]['campos_legales'] == before['campos_legales']
    why = old[0]['validacion_detalle']['sustituida_por']
    assert (why['motivo'], why['por']) == ('valoracion', 'user-1') and why['en']
    [listed] = sr.versions(TENANT, 'AgriPhytosanitary', urn.rsplit(':', 1)[1])[1]['versiones']
    assert listed['motivo'] == 'valoracion'
    assert sr.update_assessment(TENANT, op, 'user-1')[1]['sin_cambios'] is True
    assert _held(urn)['version'] == 2


def test_an_assessment_the_broker_refused_is_repaired_by_the_next_one(monkeypatch):
    op = complete_op(treatedAreaHa=1.0)
    urn = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})[1]['id']
    before = _held(urn)
    _set_op(op, efficacy='poor')
    with monkeypatch.context() as m:
        m.setattr(sr, 'append_attrs', lambda *a, **k: (502, {}))
        with pytest.raises(sr.RecordError) as e:
            sr.update_assessment(TENANT, op, 'user-1')
    assert (e.value.status, e.value.code) == (502, 'broker_write_failed')
    assert _held(urn) == before and db('SELECT 1 FROM cue_registro_siex_version WHERE urn = %s', (urn,)) == []
    assert sr.update_assessment(TENANT, op, 'user-1')[1]['version'] == 2
    assert _held(urn)['campos_legales']['eficacia'] == 'poor' and broker_get(urn)[1]['efficacy'] == {'name': 'poor'}


def test_an_assessment_is_refused_as_a_correction_is():
    def refused(op, code, status, tenant=TENANT):
        with pytest.raises(sr.RecordError) as e:
            sr.update_assessment(tenant, op, 'user-1')
        assert (e.value.status, e.value.code) == (status, code)
    op = complete_op(treatedAreaHa=1.0, efficacy='good')
    refused(op, 'record_not_found', 404)                                       # never registered
    urn = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})[1]['id']
    db_exec = "UPDATE cue_registro_siex SET campos_legales = jsonb_set(campos_legales, '{version}', '9') WHERE urn = %s RETURNING urn"
    db(db_exec, (urn,))
    refused(op, 'legal_copy_stale', 409)
    db('UPDATE cue_registro_siex SET campos_legales = NULL WHERE urn = %s RETURNING urn', (urn,))
    refused(op, 'legal_copy_missing', 409)
    sr.withdraw(TENANT, 'AgriPhytosanitary', urn.rsplit(':', 1)[1], 'duplicado', 'user-1')
    refused(op, 'record_withdrawn', 410)


def test_an_assessment_waits_for_a_submission(monkeypatch):
    op = complete_op(treatedAreaHa=1.0)
    urn = sr.register(TENANT, 'AgriPhytosanitary', {'operation_id': op})[1]['id']
    _set_op(op, efficacy='good')
    monkeypatch.setattr(sr, '_locking_submission', lambda cur, u: 'firmado')
    with pytest.raises(sr.RecordError) as e:
        sr.update_assessment(TENANT, op, 'user-1')
    assert (e.value.status, e.value.code) == (409, 'record_in_submission') and _held(urn)['version'] == 1
