"""Request headers for authenticated test calls (gateway JWT + platform HMAC)."""

import hashlib
import hmac
import time

import jwt

TEST_HMAC_SECRET = 'test-hmac-secret-0123456789abcdef0123'


def user_headers(monkeypatch, tenant: str = 'acme', roles=None, sub: str = 'user-1') -> dict:
    """Headers as the gateway sends them, with HMAC enforcement switched on."""
    monkeypatch.setenv('REQUIRE_HMAC_SIGNATURE', 'true')
    monkeypatch.setenv('HMAC_SECRET', TEST_HMAC_SECRET)
    token = jwt.encode(
        {
            'sub': sub,
            'preferred_username': 'user',
            'tenant_id': tenant,
            'realm_access': {'roles': roles or ['Farmer']},
            'exp': int(time.time()) + 3600,
        },
        'unused-test-signing-key-0123456789abcdef',
        algorithm='HS256',
    )
    ts = int(time.time())
    sig = hmac.new(
        TEST_HMAC_SECRET.encode(), f'{token}|{tenant}|{ts}'.encode(), hashlib.sha256
    ).hexdigest()
    return {
        'Authorization': f'Bearer {token}',
        'X-Tenant-ID': tenant,
        'X-Auth-Signature': f'{sig}:{ts}',
    }
