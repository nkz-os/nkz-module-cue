"""References to entities the module did not create: parcels and farms made by the platform.

The platform writes ids in more than one shape (``urn:ngsi-ld:AgriParcel:<uuid>``,
``urn:ngsi-ld:AgriParcel:<ref>``, ``urn:ngsi-ld:AgriFarm:current:<n>``); the module writes
``urn:ngsi-ld:<Type>:<tenant>:<id>``. A route accepts either a short id of the module's own shape
or a full URN of the expected type, whole and validated: it ends up in a broker path and in ``q``.

The URN is never trusted for the tenant: every read and write goes with the session's tenant
header, so a URN naming another tenant finds nothing.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Tuple

from .orion_client import _entity_uri, get_entity_by_uri

# urn:ngsi-ld:<Type>:[<segment>:]<id> — at most one middle segment; no quote, slash, space or '?'.
_URN_RE = re.compile(r'^urn:ngsi-ld:([A-Za-z][A-Za-z0-9]*):(?:[A-Za-z0-9_.\-]+:)?[A-Za-z0-9_\-]+$')


class RefError(ValueError):
    """An entity reference that cannot be used; ``code`` is the client-facing error."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def resolve_uri(entity_type: str, tenant: str, raw: Any) -> str:
    """The URN for ``raw``: a full URN of ``entity_type`` as given, or a short id in the module's shape."""
    if not isinstance(raw, str) or not raw.strip():
        raise RefError('invalid_reference')
    s = raw.strip()
    if s.startswith('urn:'):
        m = _URN_RE.match(s)
        if not m:
            raise RefError('invalid_reference')
        if m.group(1) != entity_type:
            raise RefError('wrong_entity_type')
        return s
    try:
        return _entity_uri(entity_type, tenant, s)
    except ValueError:
        raise RefError('invalid_reference') from None


def _is_type(entity: Dict[str, Any], entity_type: str) -> bool:
    t = entity.get('type') if isinstance(entity, dict) else None
    if not isinstance(t, str):
        return False
    return t == entity_type or t.endswith(('/' + entity_type, '#' + entity_type, ':' + entity_type))


def read_ref(entity_type: str, tenant: str, uri: str) -> Tuple[int, Dict[str, Any]]:
    """Read the entity with the session's tenant; one of another type reads as not found."""
    status, entity = get_entity_by_uri(tenant, uri)
    if status == 200 and not _is_type(entity, entity_type):
        return 404, {'error': 'not_found'}
    return status, entity
