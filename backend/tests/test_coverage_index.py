"""The index of uses by crop code answers what judging each product's uses one by one answers."""

import random

import pytest

from app import catalogo
from app.rules.engine import _covers


def one_by_one(use_codes, codes):
    """Reference: the rule written for one product, as it was before the index."""
    applicable = any(_covers(u, c) for u in use_codes for c in codes)
    if not applicable:
        return 'ambigua' if any(_covers(c, u) for u in use_codes for c in codes) else None
    leaves = [c for c in codes if not any(o != c and _covers(c, o) for o in codes)]
    return 'cultivo' if all(any(_covers(u, c) for u in use_codes) for c in leaves) else 'ambigua'


def expected(products, codes):
    judged = {n: one_by_one(uses, codes) for n, uses in products.items()}
    return {n: v for n, v in judged.items() if v}


def index(products):
    return {use: frozenset(n for n, uses in products.items() if use in uses) for uses in products.values() for use in uses}


@pytest.mark.parametrize('codes, want', [
    (['010200'], {'group': 'cultivo', 'crop': 'cultivo', 'variety': 'ambigua', 'both': 'ambigua'}),
    # A crop and two varieties: a use on one variety does not answer for the other.
    (['010200', '010201', '010202'], {'group': 'cultivo', 'crop': 'cultivo', 'variety': 'ambigua', 'both': 'cultivo'}),
    # Two codes with one root cover each other: neither is below the other.
    (['01', '0100'], {'group': 'cultivo', 'crop': 'ambigua', 'variety': 'ambigua', 'both': 'ambigua', 'same': 'cultivo',
                      'other': 'ambigua'}),
])
def test_known_cases(codes, want):
    products = {'group': {'010000'}, 'crop': {'010200'}, 'variety': {'010201'}, 'both': {'010201', '010202'},
                'same': {'0100'}, 'other': {'010300'}, 'unrelated': {'020000'}}
    reference = expected(products, codes)
    assert catalogo._crop_coverage(index(products), codes) == reference
    for name, verdict in want.items():
        assert (name, reference.get(name)) == (name, verdict)
    assert 'unrelated' not in reference


def test_the_same_as_one_by_one_on_random_codes():
    rng = random.Random(643)
    code = lambda: ''.join(rng.choice(('00', '01', '02')) for _ in range(rng.randint(1, 4)))
    without_leaves = 0
    for _ in range(3000):
        products = {f'p{i}': {code() for _ in range(rng.randint(1, 4))} for i in range(6)}
        codes = sorted({code() for _ in range(rng.randint(1, 4))})
        without_leaves += all(any(o != c and _covers(c, o) for o in codes) for c in codes)
        assert catalogo._crop_coverage(index(products), codes) == expected(products, codes), (products, codes)
    assert without_leaves > 20
