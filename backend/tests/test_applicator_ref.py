"""The reference a spraying operation carries to the applicator who made it (``hasOperator``)."""

import pytest

from app.applicator_ref import applicator_id, applicator_ref


def test_reference_round_trip():
    ref = applicator_ref('acme', 7)
    assert ref == 'urn:nkz:cue:acme:aplicador:7'
    assert applicator_id(ref, 'acme') == 7
    assert applicator_id({'type': 'Relationship', 'object': ref}, 'acme') == 7  # as the broker returns it


@pytest.mark.parametrize('ref', [
    'urn:nkz:cue:tenant-b:aplicador:7',            # another tenant's applicator
    'urn:ngsi-ld:Person:acme:aplicador-7',         # not this reference
    'urn:nkz:cue:acme:aplicador:0', 'urn:nkz:cue:acme:aplicador:x', 'urn:nkz:cue:acme:equipo:7',
    'urn:nkz:cue:acme:aplicador:7:extra', '', None, 7, {'type': 'Relationship'},
])
def test_anything_else_names_no_applicator(ref):
    assert applicator_id(ref, 'acme') is None


@pytest.mark.parametrize('tenant, aid', [('', 1), ('a:b', 1), ('acme', 0), ('acme', -1)])
def test_no_reference_for_an_invalid_tenant_or_id(tenant, aid):
    with pytest.raises(ValueError):
        applicator_ref(tenant, aid)
