#!/usr/bin/env python3
"""Regression tests for Block A security hardening and bug fixes."""

import hashlib
import hmac
import os
import sys
import time
from unittest.mock import patch

import jwt
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from app.cue_api import app, _parse_cors_origins, _normalize_entity_id
from app.common.db import get_postgres_url
from app.serializers.siex_serializer import (
    serialize_explotacion_to_xml,
    validate_against_xsd,
)


def _make_jwt(tenant: str = 'acme', sub: str = 'user-1', roles=None) -> str:
    payload = {
        'sub': sub,
        'preferred_username': 'farmer1',
        'tenant_id': tenant,
        'realm_access': {'roles': roles or ['Farmer']},
        'exp': int(time.time()) + 3600,
    }
    return jwt.encode(payload, 'unused', algorithm='HS256')


def _sign_hmac(secret: str, token: str, tenant: str, ts: int | None = None) -> str:
    t = ts if ts is not None else int(time.time())
    sig = hmac.new(
        secret.encode('utf-8'),
        f'{token}|{tenant}|{t}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    return f'{sig}:{t}'


@pytest.fixture
def client():
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


class TestHmacEnforcement:
    def test_missing_signature_rejected_when_required(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
        monkeypatch.setenv('HMAC_SECRET', 'super-secret')
        token = _make_jwt('acme')
        r = client.get(
            '/api/modules/cue/explotaciones',
            headers={'Authorization': f'Bearer {token}', 'X-Tenant-ID': 'acme'},
        )
        assert r.status_code == 401

    def test_empty_secret_fails_closed(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
        monkeypatch.delenv('HMAC_SECRET', raising=False)
        token = _make_jwt('acme')
        r = client.get(
            '/api/modules/cue/explotaciones',
            headers={
                'Authorization': f'Bearer {token}',
                'X-Tenant-ID': 'acme',
                'X-Auth-Signature': 'deadbeef:9999999999',
            },
        )
        assert r.status_code == 401

    def test_expired_signature_rejected(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
        monkeypatch.setenv('HMAC_SECRET', 'super-secret')
        token = _make_jwt('acme')
        sig = _sign_hmac('super-secret', token, 'acme', ts=int(time.time()) - 600)
        r = client.get(
            '/api/modules/cue/explotaciones',
            headers={
                'Authorization': f'Bearer {token}',
                'X-Tenant-ID': 'acme',
                'X-Auth-Signature': sig,
            },
        )
        assert r.status_code == 401

    def test_valid_signature_accepted(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
        monkeypatch.setenv('HMAC_SECRET', 'super-secret')
        token = _make_jwt('acme')
        sig = _sign_hmac('super-secret', token, 'acme')
        with patch('app.farm_routes.query_entities', return_value=(200, [])):
            r = client.get(
                '/api/modules/cue/explotaciones',
                headers={
                    'Authorization': f'Bearer {token}',
                    'X-Tenant-ID': 'acme',
                    'X-Auth-Signature': sig,
                },
            )
        assert r.status_code == 200


class TestFailFastAndCors:
    def test_postgres_url_required(self, monkeypatch):
        monkeypatch.delenv('POSTGRES_URL', raising=False)
        monkeypatch.delenv('DATABASE_URL', raising=False)
        with pytest.raises(RuntimeError, match='POSTGRES_URL'):
            get_postgres_url()

    def test_database_url_alias_supported(self, monkeypatch):
        monkeypatch.delenv('POSTGRES_URL', raising=False)
        monkeypatch.setenv('DATABASE_URL', 'postgresql://u:p@host:5432/db')
        assert get_postgres_url() == 'postgresql://u:p@host:5432/db'

    def test_cors_never_allows_wildcard(self):
        assert _parse_cors_origins('*') == []
        assert _parse_cors_origins('') == []
        assert _parse_cors_origins('["https://example.org", "*"]') == ['https://example.org']
        assert _parse_cors_origins('https://a.example.org, https://b.example.org') == [
            'https://a.example.org',
            'https://b.example.org',
        ]


class TestTenantIsolationAndPollGuard:
    def test_get_submission_passes_tenant_id(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'false')
        token = _make_jwt('tenant-a')
        with patch('app.cue_api.get_submission', return_value=None) as mock_get:
            r = client.get(
                '/api/modules/cue/submissions/42',
                headers={'Authorization': f'Bearer {token}', 'X-Tenant-ID': 'tenant-a'},
            )
        assert r.status_code == 404
        mock_get.assert_called_once_with(42, tenant_id='tenant-a')

    def test_transition_submission_passes_tenant_id(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'false')
        token = _make_jwt('tenant-a', roles=['PlatformAdmin'])
        with patch('app.cue_api.transition_state', return_value=(False, 'Envio 42 no encontrado')) as mock_tr:
            r = client.post(
                '/api/modules/cue/submissions/42/transition',
                json={'estado': 'validado'},
                headers={'Authorization': f'Bearer {token}', 'X-Tenant-ID': 'tenant-a'},
            )
        assert r.status_code == 422
        mock_tr.assert_called_once_with(42, 'validado', None, tenant_id='tenant-a')

    def test_poll_iuws_forbidden_for_farmer(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'false')
        token = _make_jwt('tenant-a', roles=['Farmer'])
        r = client.post(
            '/api/modules/cue/poll-iuws',
            headers={'Authorization': f'Bearer {token}', 'X-Tenant-ID': 'tenant-a'},
        )
        assert r.status_code == 403

    def test_poll_iuws_allowed_for_internal_secret(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.cue_api.run_polling_cycle', return_value={'polled': 0}):
            r = client.post(
                '/api/modules/cue/poll-iuws',
                headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'tenant-a'},
            )
        assert r.status_code == 200


class TestBackendBugFixes:
    def test_validate_endpoint_imports_rules_engine(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'false')
        token = _make_jwt('acme')
        with patch(
            'app.rules.engine.validate_tratamiento',
            return_value={'valid': True, 'errors': [], 'warnings': []},
        ) as mock_val:
            r = client.post(
                '/api/modules/cue/validate',
                json={
                    'numero_registro': 'ES-001',
                    'dosis': 1.5,
                    'cultivo': 'trigo',
                    'plaga': 'roya',
                    'fecha_aplicacion': '2026-05-01',
                },
                headers={'Authorization': f'Bearer {token}', 'X-Tenant-ID': 'acme'},
            )
        assert r.status_code == 200
        mock_val.assert_called_once()

    @pytest.mark.parametrize('result,status', [
        ({'valid': False, 'estado': None, 'causa': 'maestros_no_disponibles', 'errors': [], 'warnings': []}, 503),
        ({'valid': False, 'estado': 'no_valido', 'causa': None, 'errors': [], 'warnings': []}, 422),
        ({'valid': False, 'estado': 'no_validado', 'causa': 'sin_dosis', 'errors': [], 'warnings': []}, 200),
    ])
    def test_validate_tells_an_outage_from_a_refusal(self, client, monkeypatch, result, status):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'false')
        token = _make_jwt('acme')
        with patch('app.rules.engine.validate_tratamiento', return_value=result):
            r = client.post('/api/modules/cue/validate', json={
                'numero_registro': 'ES-001', 'dosis': 1.5, 'cultivo': 'trigo', 'plaga': 'roya',
                'fecha_aplicacion': '2026-05-01'}, headers={'Authorization': f'Bearer {token}', 'X-Tenant-ID': 'acme'})
        assert r.status_code == status

    def test_create_tratamiento_without_operation_is_rejected(self, client, monkeypatch):
        # Records come only from field operations: the old free-form body is refused
        # before any read or write.
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.siex_records._conn') as conn, \
                patch('app.siex_records.create_entity') as create:
            r = client.post(
                '/api/modules/cue/tratamientos',
                json={
                    'parcela_id': 'urn:ngsi-ld:AgriParcel:acme:p-123',
                    'producto_ropo': 'ES-001',
                    'dosis': 1.5,
                    'fecha': '2026-05-01',
                    'validar': False,
                },
                headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'},
            )
        assert r.status_code == 400
        assert r.get_json()['error'] == 'operation_id_required'
        conn.assert_not_called()
        create.assert_not_called()

    def test_normalize_entity_id(self):
        assert _normalize_entity_id('urn:ngsi-ld:AgriParcel:acme:p-123') == 'p-123'
        assert _normalize_entity_id('p-123') == 'p-123'

    def test_siex_serializer_matches_cue_fields_and_validates_xsd(self):
        farm = {
            'id': 'urn:ngsi-ld:AgriFarm:acme:f1',
            'name': {'type': 'Property', 'value': 'Finca Test'},
            'regepa': {'type': 'Property', 'value': '31-00001'},
            'ownedBy': {'type': 'Relationship', 'object': 'urn:ngsi-ld:Person:acme:12345678Z'},
            'address': {'type': 'Property', 'value': {'addressLocality': 'Tudela', 'addressRegion': 'Navarra'}},
        }
        p1 = {
            'id': 'urn:ngsi-ld:AgriParcel:acme:p1',
            'name': {'type': 'Property', 'value': 'Parcela 1'},
            'cropType': {'type': 'Property', 'value': 'Trigo'},
            'area': {'type': 'Property', 'value': 5.25},
            'irrigation': {'type': 'Property', 'value': 'secano'},
        }
        p2 = {
            'id': 'urn:ngsi-ld:AgriParcel:acme:p2',
            'name': {'type': 'Property', 'value': 'Parcela 2'},
            'cropType': {'type': 'Property', 'value': 'Cebada'},
            'area': {'type': 'Property', 'value': 3.5},
        }
        e1 = {
            'id': 'urn:ngsi-ld:SigpacEnclosure:acme:e1',
            '_parcel_uri': 'urn:ngsi-ld:AgriParcel:acme:p1',
            'sigpacReference': {'type': 'Property', 'value': '31:230:0:0:1:2:3'},
            'eligibleArea': {'type': 'Property', 'value': 5.25},
            'location': {'type': 'GeoProperty', 'value': {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 0]]]}},
        }
        xml_str = serialize_explotacion_to_xml(farm, [p1, p2], [e1], [], [], payload_type='Alta')
        valid, err = validate_against_xsd(xml_str, 'Alta')
        assert valid, f'XSD validation failed: {err}\n{xml_str}'
        assert xml_str.count('31:230:0:0:1:2:3') == 1
        assert '<Cultivo>Trigo</Cultivo>' in xml_str
        assert '<Provincia>Navarra</Provincia>' in xml_str
        # PND-773: the holder's NIF comes from CUE's holder table, never from the farm's ownedBy id.
        assert '<NIFTitular/>' in xml_str or '<NIFTitular></NIFTitular>' in xml_str
        assert '12345678Z' not in xml_str
        with_holder = serialize_explotacion_to_xml(farm, [p1, p2], [e1], [], [], payload_type='Alta',
                                                   nif_titular='00000000T')
        assert '<NIFTitular>00000000T</NIFTitular>' in with_holder and validate_against_xsd(with_holder, 'Alta')[0]

    def test_extract_pkcs12_in_memory_without_openssl(self):
        import base64
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import pkcs12
        from cryptography.x509.oid import NameOID
        from app.cue_api import _extract_pkcs12_pem

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'test-cue')])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
            .not_valid_after(datetime.now(timezone.utc) + timedelta(days=30))
            .sign(key, hashes.SHA256())
        )
        p12_bytes = pkcs12.serialize_key_and_certificates(
            b'test', key, cert, None, serialization.BestAvailableEncryption(b's3cr3t-pwd')
        )
        cert_pem, key_pem = _extract_pkcs12_pem(base64.b64encode(p12_bytes).decode(), 's3cr3t-pwd')
        assert 'BEGIN CERTIFICATE' in cert_pem
        assert 'BEGIN PRIVATE KEY' in key_pem
        with pytest.raises(ValueError, match='contrasena'):
            _extract_pkcs12_pem(base64.b64encode(p12_bytes).decode(), 'wrong-pwd')


class TestKeycloakServiceAccountToken:
    def test_prefers_client_credentials_over_admin_password(self, monkeypatch):
        from app import gestor_auth

        monkeypatch.setenv('KEYCLOAK_CLIENT_ID', 'cue-user-lookup')
        monkeypatch.setenv('KEYCLOAK_CLIENT_SECRET', 'sa-secret')
        monkeypatch.setenv('KEYCLOAK_REALM', 'test-realm')
        monkeypatch.setenv('KEYCLOAK_INTERNAL_URL', 'http://keycloak-service:8080/auth')
        monkeypatch.delenv('KEYCLOAK_ADMIN_USER', raising=False)
        monkeypatch.delenv('KEYCLOAK_ADMIN_PASSWORD', raising=False)

        captured = {}

        class _FakeResp:
            def read(self):
                return b'{"access_token": "sa-token-123"}'

        def _fake_urlopen(req, timeout=10):
            captured['url'] = req.full_url
            captured['body'] = req.data.decode('utf-8')
            return _FakeResp()

        with patch('app.gestor_auth.urllib.request.urlopen', side_effect=_fake_urlopen):
            tok = gestor_auth._get_keycloak_admin_token()

        assert tok == 'sa-token-123'
        assert captured['url'] == 'http://keycloak-service:8080/auth/realms/test-realm/protocol/openid-connect/token'
        assert 'grant_type=client_credentials' in captured['body']
        assert 'client_id=cue-user-lookup' in captured['body']


class TestAuthBoundary:
    """I1/I2: auth errors stay auth errors; the shared secret reaches only catalogues."""

    def test_route_bug_is_not_reported_as_auth_error(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        headers = user_headers(monkeypatch, 'acme')
        app.config['PROPAGATE_EXCEPTIONS'] = False
        try:
            with patch('app.farm_routes.query_entities', side_effect=ValueError('route bug')):
                r = client.get('/api/modules/cue/explotaciones', headers=headers)
        finally:
            app.config['PROPAGATE_EXCEPTIONS'] = None
        assert r.status_code == 500
        assert (r.get_json(silent=True) or {}).get('error') != 'Error de autenticación'

    def test_malformed_token_with_valid_hmac_is_401(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
        monkeypatch.setenv('HMAC_SECRET', 'super-secret')
        r = client.get(
            '/api/modules/cue/explotaciones',
            headers={
                'Authorization': 'Bearer garbage',
                'X-Tenant-ID': 'acme',
                'X-Auth-Signature': _sign_hmac('super-secret', 'garbage', 'acme'),
            },
        )
        assert r.status_code == 401

    @pytest.mark.parametrize('path', [
        '/api/modules/cue/explotaciones',
        '/api/modules/cue/cuaderno/2026',
        '/api/modules/cue/submissions/1',
        '/api/modules/cue/equipos-roma',
    ])
    def test_internal_secret_cannot_read_tenant_data(self, client, monkeypatch, path):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        r = client.get(path, headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'})
        assert r.status_code == 403

    def test_internal_secret_reads_catalogue(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        with patch('app.catalogo.product_detail', return_value=None):
            r = client.get(
                '/api/modules/cue/productos-ropo/ES-00001',
                headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'},
            )
        assert r.status_code == 404  # reached the route: product not found

    def test_internal_secret_reads_the_catalogue_state_and_verdict(self, client, monkeypatch):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        h = {'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': 'acme'}
        with patch('app.catalogo.state', return_value={'version_catalogo': None}):
            assert client.get('/api/modules/cue/catalogo/estado', headers=h).status_code == 200
        with patch('app.rules.engine.assess_tratamiento', return_value={'estado': 'valido'}):
            assert client.get('/api/modules/cue/catalogo/evaluar?numero_registro=ES-1', headers=h).status_code == 200
        with patch('app.catalogo.compact', return_value={'version': 'v'}):
            assert client.get('/api/modules/cue/catalogo/compacto', headers=h).status_code == 200
        with patch('app.catalogo.crop_coverage', return_value={'version': 'v'}):
            assert client.get('/api/modules/cue/catalogo/cobertura?cultivo=trigo', headers=h).status_code == 200
        # Control: what a tenant has used is its own data, never read with the secret alone.
        with patch('app.siex_records.used_products', return_value=[]) as used:
            assert client.get('/api/modules/cue/catalogo/usados', headers=h).status_code == 403
        used.assert_not_called()
        # Control: the secret never writes through these paths.
        assert client.post('/api/modules/cue/catalogo/evaluar', headers=h).status_code in (403, 405)

    @pytest.mark.parametrize('tenant', ['', 'any-tenant"x', 'a"||tenantId=="b', 'ab'])
    def test_internal_secret_rejects_invalid_tenant(self, client, monkeypatch, tenant):
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        r = client.get(
            '/api/modules/cue/productos-ropo',
            headers={'X-Internal-Service-Secret': 's3cr3t', 'X-Tenant-ID': tenant},
        )
        assert r.status_code == 400

    @pytest.mark.parametrize('secret', ['nope', 'ñandú'])
    def test_wrong_internal_secret_is_401_even_with_user_token(self, client, monkeypatch, secret):
        from tests.auth_helpers import user_headers
        monkeypatch.setenv('INTERNAL_SERVICE_SECRET', 's3cr3t')
        headers = user_headers(monkeypatch, 'acme')
        headers['X-Internal-Service-Secret'] = secret.encode('utf-8').decode('latin-1')
        with patch('app.farm_routes.query_entities', return_value=(200, [])):
            r = client.get('/api/modules/cue/explotaciones', headers=headers)
        assert r.status_code == 401

    @pytest.mark.parametrize('tenant', ['acme\n', 'acme\r', ' acme', 'a' * 64])
    def test_tenant_validator_rejects_edge_values(self, tenant):
        from app.auth_middleware import _valid_tenant_id
        assert not _valid_tenant_id(tenant)
        assert _valid_tenant_id('acme-coop_1')

    def test_invalid_gestor_target_tenant_is_400(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        headers = user_headers(monkeypatch, 'acme', roles=['GestorCUE'])
        with patch('app.auth_middleware._validate_gestor_access') as mock_val:
            r = client.get('/api/modules/cue/explotaciones?gestor_tenant=b%22x', headers=headers)
        assert r.status_code == 400
        mock_val.assert_not_called()

    def test_user_tenant_header_with_quote_rejected(self, client, monkeypatch):
        monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
        monkeypatch.setenv('HMAC_SECRET', 'super-secret')
        token = _make_jwt('acme')
        bad = 'acme"x'
        r = client.get(
            '/api/modules/cue/explotaciones',
            headers={
                'Authorization': f'Bearer {token}',
                'X-Tenant-ID': bad,
                'X-Auth-Signature': _sign_hmac('super-secret', token, bad),
            },
        )
        assert r.status_code == 401


class TestSubmissionIntegrity:
    """I11: nobody fakes the administration's answer; no orphan 'firmado' rows."""

    def test_transition_forbidden_for_tenant_user(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        headers = user_headers(monkeypatch, 'acme', roles=['Farmer', 'TenantAdmin'])
        with patch('app.cue_api.transition_state') as mock_tr:
            r = client.post('/api/modules/cue/submissions/7/transition',
                            json={'estado': 'aceptado'}, headers=headers)
        assert r.status_code == 403
        mock_tr.assert_not_called()

    def test_submit_disabled_by_default(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        monkeypatch.delenv('CUE_IUWS_SUBMIT_ENABLED', raising=False)
        headers = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
        with patch('app.cue_api.get_entity') as mock_get, \
                patch('app.cue_api.create_submission') as mock_create:
            r = client.post('/api/modules/cue/submit/farm1', json={}, headers=headers)
        assert r.status_code == 503
        mock_get.assert_not_called()
        mock_create.assert_not_called()

    def test_invalid_certificate_leaves_no_submission(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        monkeypatch.setenv('CUE_IUWS_SUBMIT_ENABLED', 'true')
        headers = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
        farm = {'id': 'urn:ngsi-ld:AgriFarm:acme:farm1', 'regepa': '310000000001',
                }
        with patch('app.cue_api.get_entity', return_value=(200, farm)), \
                patch('app.cue_api.read_ref', return_value=(200, farm)), \
                patch('app.cue_api.extract_province_from_regepa', return_value='31'), \
                patch('app.cue_api.resolve_iuws_url', return_value='https://iuws.example.org'), \
                patch('app.cue_api.query_all', return_value=[]), \
                patch('app.cue_api._fetch_enclosures_for_parcelas', return_value=[]), \
                patch('app.cue_api.serialize_explotacion_to_xml', return_value='<x/>'), \
                patch('app.cue_api._holder_nif', return_value='12345678Z'), \
                patch('app.cue_api.validate_against_xsd', return_value=(True, None)), \
                patch('app.cue_api.create_submission') as mock_create, \
                patch('app.cue_api.transition_state') as mock_tr, \
                patch('app.cue_api.submit_cue') as mock_submit:
            r = client.post('/api/modules/cue/submit/farm1',
                            json={'certificado': 'not-base64!!', 'contrasena': 'x'},
                            headers=headers)
        assert r.status_code == 400
        mock_create.assert_not_called()
        mock_tr.assert_not_called()
        mock_submit.assert_not_called()

    def test_signed_state_only_after_send_and_failure_recorded(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        monkeypatch.setenv('CUE_IUWS_SUBMIT_ENABLED', 'true')
        headers = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
        farm = {'id': 'urn:ngsi-ld:AgriFarm:acme:farm1', 'regepa': '310000000001',
                }
        order = []
        with patch('app.cue_api.get_entity', return_value=(200, farm)), \
                patch('app.cue_api.read_ref', return_value=(200, farm)), \
                patch('app.cue_api.extract_province_from_regepa', return_value='31'), \
                patch('app.cue_api.resolve_iuws_url', return_value='https://iuws.example.org'), \
                patch('app.cue_api.query_all', return_value=[]), \
                patch('app.cue_api._fetch_enclosures_for_parcelas', return_value=[]), \
                patch('app.cue_api.serialize_explotacion_to_xml', return_value='<x/>'), \
                patch('app.cue_api._holder_nif', return_value='12345678Z'), \
                patch('app.cue_api.validate_against_xsd', return_value=(True, None)), \
                patch('app.cue_api.create_submission', return_value=9), \
                patch('app.cue_api.transition_state',
                      side_effect=lambda sid, st, *a, **k: order.append(st) or (True, 'ok')), \
                patch('app.cue_api.submit_cue',
                      side_effect=lambda *a, **k: order.append('SEND') or (500, {'e': 1})):
            r = client.post('/api/modules/cue/submit/farm1', json={}, headers=headers)
        assert r.status_code == 502
        assert order == ['validado', 'SEND', 'firmado', 'rechazado_con_errores']

    def test_state_machine_allows_rejection_after_signing(self):
        from app.integration.state_machine import TRANSITIONS
        assert 'rechazado_con_errores' in TRANSITIONS['firmado']


class TestGestorEmailLookup:
    """I5: authorising a gestor by email never picks a partial match."""

    def _run(self, monkeypatch, users, email):
        import io
        import json as _json
        from app import gestor_auth
        calls = []

        def fake_urlopen(req, timeout=10):
            calls.append(req.full_url)
            if '/role-mappings/' in req.full_url:
                return io.BytesIO(b'[{"name": "GestorCUE"}]')
            return io.BytesIO(_json.dumps(users).encode())

        monkeypatch.setattr(gestor_auth, '_get_keycloak_admin_token', lambda: 'tok')
        monkeypatch.setattr(gestor_auth.urllib.request, 'urlopen', fake_urlopen)
        return gestor_auth.lookup_user_by_email(email), calls

    def test_partial_match_is_rejected(self, monkeypatch):
        result, calls = self._run(monkeypatch, [{'id': 'u2', 'email': 'juana@example.org'}], 'ana@example.org')
        assert result is None
        assert 'exact=true' in calls[0]

    def test_exact_match_case_insensitive(self, monkeypatch):
        result, _ = self._run(monkeypatch, [{'id': 'u1', 'email': 'Ana@Example.org'}], 'ana@example.org')
        assert result is not None and result['sub'] == 'u1'

    def test_ambiguous_match_is_rejected(self, monkeypatch):
        users = [{'id': 'u1', 'email': 'ana@example.org'}, {'id': 'u3', 'email': 'ana@example.org'}]
        result, _ = self._run(monkeypatch, users, 'ana@example.org')
        assert result is None


class TestSubmitSendFailure:
    def test_send_exception_records_rejection_and_purges_cert(self, client, monkeypatch):
        from tests.auth_helpers import user_headers
        monkeypatch.setenv('CUE_IUWS_SUBMIT_ENABLED', 'true')
        headers = user_headers(monkeypatch, 'acme', roles=['TenantAdmin'])
        farm = {'id': 'urn:ngsi-ld:AgriFarm:acme:farm1', 'regepa': '310000000001',
                }
        order = []
        with patch('app.cue_api.get_entity', return_value=(200, farm)), \
                patch('app.cue_api.read_ref', return_value=(200, farm)), \
                patch('app.cue_api.extract_province_from_regepa', return_value='31'), \
                patch('app.cue_api.resolve_iuws_url', return_value='https://iuws.example.org'), \
                patch('app.cue_api.query_all', return_value=[]), \
                patch('app.cue_api._fetch_enclosures_for_parcelas', return_value=[]), \
                patch('app.cue_api.serialize_explotacion_to_xml', return_value='<x/>'), \
                patch('app.cue_api._holder_nif', return_value='12345678Z'), \
                patch('app.cue_api.validate_against_xsd', return_value=(True, None)), \
                patch('app.cue_api.create_submission', return_value=9), \
                patch('app.cue_api.transition_state',
                      side_effect=lambda sid, st, *a, **k: order.append(st) or (True, 'ok')), \
                patch('app.cue_api.submit_cue', side_effect=ConnectionError('tls')), \
                patch('app.cue_api.purge_ephemeral_cert') as mock_purge:
            r = client.post('/api/modules/cue/submit/farm1', json={}, headers=headers)
        assert r.status_code == 502
        assert order == ['validado', 'firmado', 'rechazado_con_errores']
        mock_purge.assert_called_once()


class TestSubmitGateOnLegalVerdict:
    """v2.2: a treatment that is not `valido` and complete is recorded but never sent."""

    def _run(self, client, monkeypatch, path, method):
        from tests.auth_helpers import user_headers
        from app import siex_records
        monkeypatch.setenv('CUE_IUWS_SUBMIT_ENABLED', 'true')
        farm = {'id': 'urn:ngsi-ld:AgriFarm:acme:farm1', 'regepa': '310000000001',
                'ownedBy': 'urn:ngsi-ld:Person:12345678Z'}
        parcel = {'id': 'urn:ngsi-ld:AgriParcel:acme:p-1'}
        treatment = {'id': 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1'}

        def query_all(etype, tenant, params=None):
            return {'AgriParcel': [parcel], 'AgriPhytosanitary': [treatment]}.get(etype, [])
        blocked = siex_records.RecordError(409, 'record_not_submittable',
                                           registros=[{'id': treatment['id'], 'motivos': ['validacion_no_validado']}])
        with patch('app.cue_api.get_entity', return_value=(200, farm)), \
                patch('app.cue_api.read_ref', return_value=(200, farm)), \
                patch('app.cue_api.extract_province_from_regepa', return_value='31'), \
                patch('app.cue_api.resolve_iuws_url', return_value='https://iuws.example.org'), \
                patch('app.cue_api.query_all', side_effect=query_all), \
                patch('app.cue_api.query_entities', side_effect=lambda e, t, p=None: (200, query_all(e, t, p))), \
                patch('app.cue_api._fetch_enclosures_for_parcelas', return_value=[]), \
                patch('app.siex_records.require_current'), \
                patch('app.siex_records.without_seed_uses', side_effect=lambda t, tr: (tr, [])), \
                patch('app.siex_records.require_submittable', side_effect=blocked) as gate, \
                patch('app.cue_api.serialize_explotacion_to_xml', return_value='<x/>') as ser, \
                patch('app.cue_api.create_submission', return_value=9) as create:
            r = getattr(client, method)(path, headers=user_headers(monkeypatch, 'acme', roles=['TenantAdmin']), json={} if method == 'post' else None)
        return r, gate, ser, create

    def test_submit_refuses_before_creating_a_submission(self, client, monkeypatch):
        r, gate, ser, create = self._run(client, monkeypatch, '/api/modules/cue/submit/farm1', 'post')
        assert r.status_code == 409 and r.get_json()['error'] == 'record_not_submittable'
        assert gate.call_args[0][1] == [{'id': 'urn:ngsi-ld:AgriPhytosanitary:acme:op-1'}]
        assert not ser.called and not create.called

    def test_serialize_refuses(self, client, monkeypatch):
        r, gate, ser, _ = self._run(client, monkeypatch, '/api/modules/cue/serialize/farm1', 'get')
        assert r.status_code == 409 and gate.called and not ser.called
