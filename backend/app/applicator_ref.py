"""The reference a spraying operation carries to the applicator who made it.

The operation names its applicator with the official ``hasOperator`` relationship. The applicator's
data (name, NIF, ROPO card) stay in this module's master ``cue_aplicador_ropo``; the broker only holds
this opaque reference, which is not an NGSI-LD entity id: nothing with it exists in the broker and no
reader may look it up there. This module is the only place that builds or reads it.

Form: ``urn:nkz:cue:<tenant>:aplicador:<master row id>``.
"""

import re
from typing import Any, Optional

_REF = re.compile(r'^urn:nkz:cue:(?P<tenant>[^:]+):aplicador:(?P<id>[1-9][0-9]*)$')


def applicator_ref(tenant: str, aplicador_id: int) -> str:
    if not tenant or ':' in tenant:
        raise ValueError('tenant must be non-empty and without ":"')
    if int(aplicador_id) < 1:
        raise ValueError('aplicador_id must be a positive integer')
    return f'urn:nkz:cue:{tenant}:aplicador:{int(aplicador_id)}'


def applicator_id(ref: Any, tenant: str) -> Optional[int]:
    """The master row id the reference names for this tenant, or None (another tenant, another form)."""
    if isinstance(ref, dict):
        ref = ref.get('object')
    if not isinstance(ref, str):
        return None
    m = _REF.match(ref.strip())
    if not m or m.group('tenant') != tenant:
        return None
    return int(m.group('id'))
