"""SigpacEnclosure reads: the geometry comes from the entity's Orion ``location``, never from a local copy."""

from unittest.mock import patch

import pytest

from app.cue_api import app
from tests.auth_helpers import user_headers

POLYGON = {"type": "Polygon", "coordinates": [[[-1.6, 42.8], [-1.59, 42.8], [-1.59, 42.81], [-1.6, 42.8]]]}
WITH_LOCATION = {
    "id": "urn:ngsi-ld:SigpacEnclosure:acme:r1", "type": "SigpacEnclosure",
    "referencia_sigpac": "31:201:0:0:1:2:1", "location": POLYGON,
}
WITHOUT_LOCATION = {"id": "urn:ngsi-ld:SigpacEnclosure:acme:r2", "type": "SigpacEnclosure"}


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def no_local_copy():
    """These reads must not touch the module database."""
    def _refuse():
        raise AssertionError("the enclosure reads must not query the module database")

    with patch("app.cue_api.get_pg_conn", _refuse):
        yield


def test_the_list_gives_each_enclosure_its_orion_location_as_geometria(client, monkeypatch):
    with patch("app.cue_api.query_entities", return_value=(200, [WITH_LOCATION, WITHOUT_LOCATION])):
        r = client.get("/api/modules/cue/declaraciones/d1/recintos", headers=user_headers(monkeypatch, "acme"))
    assert r.status_code == 200
    first, second = r.get_json()
    assert first["geometria"] == POLYGON and first["referencia_sigpac"] == "31:201:0:0:1:2:1"
    assert second["geometria"] is None  # no location: no geometry, and no error


def test_the_detail_has_the_same_shape_as_the_list(client, monkeypatch):
    headers = user_headers(monkeypatch, "acme")
    with patch("app.cue_api.query_entities", return_value=(200, [WITH_LOCATION])):
        listed = client.get("/api/modules/cue/declaraciones/d1/recintos", headers=headers).get_json()[0]
    with patch("app.cue_api.get_entity", return_value=(200, dict(WITH_LOCATION))):
        r = client.get("/api/modules/cue/recintos/r1", headers=headers)
    assert r.status_code == 200
    assert r.get_json() == listed


def test_the_detail_passes_orions_not_found_through(client, monkeypatch):
    with patch("app.cue_api.get_entity", return_value=(404, {"title": "Entity Not Found"})):
        r = client.get("/api/modules/cue/recintos/missing", headers=user_headers(monkeypatch, "acme"))
    assert r.status_code == 404


def test_an_empty_declaration_lists_nothing(client, monkeypatch):
    with patch("app.cue_api.query_entities", return_value=(200, [])):
        r = client.get("/api/modules/cue/declaraciones/d1/recintos", headers=user_headers(monkeypatch, "acme"))
    assert r.status_code == 200 and r.get_json() == []


@pytest.mark.parametrize("location", [None, "POINT(1 2)", {"type": "Polygon"}, {"coordinates": [[1, 2]]}])
def test_a_location_that_is_not_geojson_gives_no_geometry(location):
    from app.cue_api import _with_geometria

    assert _with_geometria({"id": "x", "location": location})["geometria"] is None


def test_the_geometry_is_derived_not_stored():
    """The entity read from Orion is left as it was; geometria is only in the answer."""
    from app.cue_api import _with_geometria

    entity = dict(WITH_LOCATION)
    out = _with_geometria(entity)
    assert "geometria" not in entity and out["geometria"] == POLYGON


# ── writes: the geometry goes to the entity's Orion `location` ──────────────


class _FakeOrion:
    """Keeps what create/update send and answers reads in keyValues form."""

    def __init__(self):
        self.entities = {}

    def create(self, entity_type, tenant, entity_id, attributes):
        self.entities[entity_id] = dict(attributes)
        return 201, {}

    def update(self, entity_type, tenant, entity_id, attributes):
        self.entities.setdefault(entity_id, {}).update(attributes)
        return 204, {}

    def get(self, entity_type, tenant, entity_id, expand=None):
        attrs = self.entities.get(entity_id)
        if attrs is None:
            return 404, {}
        kv = {k: (v.get("value") if isinstance(v, dict) and "value" in v else v) for k, v in attrs.items()}
        return 200, {"id": f"urn:ngsi-ld:SigpacEnclosure:{tenant}:{entity_id}", "type": "SigpacEnclosure", **kv}


@pytest.fixture
def orion():
    fake = _FakeOrion()
    def update_by_uri(tenant, uri, attributes):
        return fake.update("SigpacEnclosure", tenant, uri.split(":")[-1], attributes)

    with patch("app.cue_api.create_entity", fake.create), patch("app.cue_api.update_entity", fake.update), \
            patch("app.cue_api.update_entity_by_uri", update_by_uri), \
            patch("app.cue_api.get_entity", fake.get), patch("app.cue_api._generate_id", return_value="r1"):
        yield fake


def test_creating_an_enclosure_writes_its_geometry_to_location(client, monkeypatch, orion):
    r = client.post("/api/modules/cue/recintos", json={"referencia_sigpac": "31:1", "geometria": POLYGON},
                    headers=user_headers(monkeypatch, "acme"))
    assert r.status_code == 201
    assert orion.entities["r1"]["location"] == {"type": "GeoProperty", "value": POLYGON}


def test_a_batch_writes_each_geometry_to_location(client, monkeypatch, orion):
    r = client.post("/api/modules/cue/recintos/batch", json={"recintos": [{"id": "b1", "geometria": POLYGON}]},
                    headers=user_headers(monkeypatch, "acme"))
    assert r.status_code == 201
    assert orion.entities["b1"]["location"] == {"type": "GeoProperty", "value": POLYGON}


def test_editing_the_geometry_writes_location(client, monkeypatch, orion):
    orion.entities["r1"] = {"sigpacReference": {"type": "Property", "value": "31:1"}}
    r = client.put("/api/modules/cue/recintos/r1", json={"geometria": POLYGON}, headers=user_headers(monkeypatch, "acme"))
    assert r.status_code == 200
    assert orion.entities["r1"]["location"] == {"type": "GeoProperty", "value": POLYGON}


def test_what_is_created_is_what_the_screen_reads_back(client, monkeypatch, orion):
    headers = user_headers(monkeypatch, "acme")
    client.post("/api/modules/cue/recintos", json={"referencia_sigpac": "31:1", "geometria": POLYGON}, headers=headers)
    r = client.get("/api/modules/cue/recintos/r1", headers=headers)
    assert r.status_code == 200 and r.get_json()["geometria"] == POLYGON
