"""An in-memory broker behind ``requests``, with the NGSI-LD write semantics the module relies on:

- ``PATCH /entities/{id}/attrs`` replaces attributes the entity has; an absent one is a 404 and nothing is written;
- ``POST /entities/{id}/attrs`` creates each attribute or replaces it whole;
- a null anywhere in a write is a 400;
- every tenant is its own store, chosen by the ``NGSILD-Tenant`` header (never by the id).

Reads answer in key-values: a Property gives its value, a Relationship its object.
Queries understand ``type`` and the ``attr=="urn"`` terms of ``q`` (other terms are ignored).
"""
import json
import re
from urllib.parse import unquote

BASE = 'http://orion.test'
_ENTITY = re.compile(r'^/ngsi-ld/v1/entities/([^/]+)(/attrs)?$')
_ATTR = re.compile(r'^/ngsi-ld/v1/entities/([^/]+)/attrs/([^/]+)$')
_EQ = re.compile(r'([A-Za-z]+)=="([^"]+)"')


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body
        self.text = '' if body is None else json.dumps(body)

    def json(self):
        return self._body


def _has_null(node):
    if node is None:
        return True
    if isinstance(node, dict):
        return any(_has_null(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_null(v) for v in node)
    return False


def _kv(entity):
    out = {}
    for k, v in entity.items():
        if isinstance(v, dict) and v.get('type') == 'Relationship':
            out[k] = v.get('object')
        elif isinstance(v, dict) and v.get('type') in ('Property', 'GeoProperty'):
            out[k] = v.get('value')
        else:
            out[k] = v
    return out


class FakeBroker:
    def __init__(self):
        self.stores = {}          # tenant -> {id: entity (normalized)}
        self.writes = []          # (method, path, tenant)
        self.fail = {}            # (method, suffix) -> status, e.g. ('POST', '/attrs'): 500

    def store(self, tenant):
        return self.stores.setdefault(tenant, {})

    def put(self, tenant, entity):
        self.store(tenant)[entity['id']] = json.loads(json.dumps(entity))

    def entity(self, tenant, uri):
        return self.store(tenant).get(uri)

    # -- requests API -------------------------------------------------------------------------------------------
    def _route(self, method, url, headers, body=None, params=None):
        tenant = (headers or {}).get('NGSILD-Tenant')
        path = url[len(BASE):] if url.startswith(BASE) else url
        store = self.store(tenant)
        if method != 'GET':
            self.writes.append((method, path, tenant))
        if path == '/ngsi-ld/v1/entities' and method == 'GET':
            t = (params or {}).get('type')
            # Parenthesised alternatives (the tenant filter, ACTIVE_Q) are not evaluated.
            terms = _EQ.findall(re.sub(r'\([^)]*\)', '', (params or {}).get('q', '')))
            rows = [e for e in store.values() if (not t or e.get('type') == t)
                    and all(_kv(e).get(a) == v for a, v in terms)]
            return _Resp(200, [_kv(e) for e in rows])
        if path == '/ngsi-ld/v1/entities' and method == 'POST':
            if _has_null(body):
                return _Resp(400, {'title': 'null'})
            if body['id'] in store:
                return _Resp(409, {'title': 'Already Exists'})
            store[body['id']] = {k: v for k, v in body.items() if k != '@context'}
            return _Resp(201)
        m = _ATTR.match(path)
        if m and method == 'DELETE':
            entity = store.get(unquote(m.group(1)))
            if entity is None or m.group(2) not in entity:
                return _Resp(404, {'title': 'Not Found'})
            del entity[m.group(2)]
            return _Resp(204)
        m = _ENTITY.match(path)
        if not m:
            return _Resp(404, {'title': 'no route'})
        uri, attrs = unquote(m.group(1)), m.group(2)
        entity = store.get(uri)
        for (fm, suffix), status in self.fail.items():
            if fm == method and (suffix or '') == (attrs or ''):
                return _Resp(status, {'title': 'injected'})
        if method == 'GET' and not attrs:
            return _Resp(200, _kv(entity)) if entity else _Resp(404, {'title': 'Entity Not Found'})
        if entity is None:
            return _Resp(404, {'title': 'Entity Not Found'})
        new = {k: v for k, v in (body or {}).items() if k != '@context'}
        if _has_null(new):
            return _Resp(400, {'title': 'null'})
        if method == 'PATCH' and attrs:
            if any(k not in entity for k in new):
                return _Resp(404, {'title': 'Attribute Not Found'})
            entity.update(new)
            return _Resp(204)
        if method == 'POST' and attrs:
            entity.update(new)
            return _Resp(204)
        if method == 'DELETE' and not attrs:
            del store[uri]
            return _Resp(204)
        return _Resp(405, {'title': 'not supported'})

    def get(self, url, params=None, headers=None, timeout=None):
        return self._route('GET', url, headers, params=params)

    def post(self, url, json=None, headers=None, timeout=None):
        return self._route('POST', url, headers, body=json)

    def patch(self, url, json=None, headers=None, timeout=None):
        return self._route('PATCH', url, headers, body=json)

    def delete(self, url, headers=None, timeout=None):
        return self._route('DELETE', url, headers)


def install(monkeypatch):
    """Route ``app.orion_client``'s HTTP calls to a new FakeBroker and return it."""
    import requests as real_requests

    from app import orion_client

    fake = FakeBroker()

    class _Requests:
        RequestException = real_requests.RequestException
        get = staticmethod(fake.get)
        post = staticmethod(fake.post)
        patch = staticmethod(fake.patch)
        delete = staticmethod(fake.delete)

    monkeypatch.setattr(orion_client, 'requests', _Requests)
    monkeypatch.setattr(orion_client, 'ORION_URL', BASE)
    return fake
