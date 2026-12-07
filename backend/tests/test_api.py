#!/usr/bin/env python3
# =============================================================================
# CUE API Tests
# =============================================================================

import json
import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from app.cue_api import app


@pytest.fixture
def client():
    """Flask test client."""
    app.config['TESTING'] = True
    with app.test_client() as c:
        yield c


class TestHealth:
    def test_health_returns_200(self, client):
        r = client.get('/health')
        assert r.status_code == 200
        data = r.get_json()
        assert data['status'] == 'healthy'
        assert data['service'] == 'cue-api'


class TestContext:
    def test_module_does_not_serve_its_own_context(self, client):
        """CUE's terms live in the platform @context; a second one is how it drifted.

        Coverage that they are reachable now belongs to the platform context tests
        in the nkz repo; test_platform_vocabulary_adoption.py checks the adoption
        from this side.
        """
        assert client.get('/ngsi-ld/cue-context.jsonld').status_code == 404


class TestNotifyWebhook:
    def test_empty_notification(self, client):
        r = client.post('/notify', json={'data': []})
        assert r.status_code == 200
        assert r.get_json()['status'] == 'ok'

    def test_no_entities(self, client):
        r = client.post('/notify', json={
            'id': 'test-notif-1',
            'subscriptionId': 'sub-1',
            'data': []
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['processed'] == 0

    def test_non_enclosure_entity_skipped(self, client):
        r = client.post('/notify', json={
            'id': 'test-notif-2',
            'subscriptionId': 'sub-2',
            'data': [
                {
                    'id': 'urn:ngsi-ld:AgriFarm:test:1',
                    'type': 'AgriFarm',
                    'name': {'type': 'Property', 'value': 'Test Farm'},
                    'tenantId': {'type': 'Property', 'value': 'test'},
                }
            ]
        })
        assert r.status_code == 200
        data = r.get_json()
        assert data['synced'] == 0


class TestAuthRequired:
    def test_list_explotaciones_requires_auth(self, client):
        r = client.get('/api/modules/cue/explotaciones')
        assert r.status_code == 401

    def test_create_explotacion_requires_auth(self, client):
        r = client.post('/api/modules/cue/explotaciones', json={'nombre': 'Finca'})
        assert r.status_code == 401


from unittest.mock import patch


class TestInternalAuth:
    def test_internal_secret_bypasses_jwt(self, client, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cr3t")
        with patch("app.catalogo.list_products", return_value=[]):
            r = client.get(
                "/api/modules/cue/productos-ropo?cultivo=trigo",
                headers={"X-Internal-Service-Secret": "s3cr3t", "X-Tenant-ID": "acmefarm"},
            )
        assert r.status_code == 200

    def test_no_secret_no_token_is_401(self, client):
        r = client.get("/api/modules/cue/productos-ropo?cultivo=trigo", headers={"X-Tenant-ID": "acmefarm"})
        assert r.status_code == 401

    def test_internal_secret_does_not_bypass_post(self, client, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cr3t")
        r = client.post(
            "/api/modules/cue/explotaciones",
            json={},
            headers={"X-Internal-Service-Secret": "s3cr3t", "X-Tenant-ID": "acmefarm"},
        )
        assert r.status_code == 403

    def test_internal_secret_bypasses_siex_write(self, client, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cr3t")
        with patch("app.siex_records.register", return_value=(201, {"id": "x"})) as reg:
            r = client.post(
                "/api/modules/cue/tratamientos",
                json={"operation_id": "urn:ngsi-ld:AgriParcelOperation:acmefarm:op1"},
                headers={"X-Internal-Service-Secret": "s3cr3t", "X-Tenant-ID": "acmefarm"},
            )
        assert r.status_code == 201
        assert reg.call_args[0][:2] == ("acmefarm", "AgriPhytosanitary")


class TestCatalogueListArgs:
    """The route passes the filters through; the listing itself is tested live (test_catalogue_api_live.py)."""

    def test_nombre_is_an_alias_of_q_and_paging_is_passed(self, client, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cr3t")
        with patch("app.catalogo.list_products", return_value=[]) as lp:
            r = client.get(
                "/api/modules/cue/productos-ropo?nombre=Cobre&cultivo=Ma%C3%ADz&page=2&limit=50",
                headers={"X-Internal-Service-Secret": "s3cr3t", "X-Tenant-ID": "acmefarm"},
            )
        assert r.status_code == 200 and r.get_json() == []
        kw = lp.call_args.kwargs
        assert (kw["q"], kw["cultivo"], kw["page"], kw["limit"], kw["estado"]) == ("Cobre", "Maíz", 2, 50, "autorizado")

    @pytest.mark.parametrize("query", ["page=0", "limit=-1", "page=x"])
    def test_bad_paging_is_400(self, client, monkeypatch, query):
        monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cr3t")
        with patch("app.catalogo.list_products") as lp:
            r = client.get(f"/api/modules/cue/productos-ropo?{query}",
                           headers={"X-Internal-Service-Secret": "s3cr3t", "X-Tenant-ID": "acmefarm"})
        assert r.status_code == 400 and not lp.called

    def test_unreadable_catalogue_is_503(self, client, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cr3t")
        with patch("app.catalogo.list_products", side_effect=RuntimeError("down")):
            r = client.get("/api/modules/cue/productos-ropo",
                           headers={"X-Internal-Service-Secret": "s3cr3t", "X-Tenant-ID": "acmefarm"})
        assert r.status_code == 503
