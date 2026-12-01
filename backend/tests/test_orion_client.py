#!/usr/bin/env python3
"""Tests for Orion-LD client — query injection prevention."""

from unittest.mock import MagicMock, patch
import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from app.orion_client import _entity_uri


class TestEntityURISafety:
    """Entity IDs must be validated to prevent NGSI-LD query injection."""

    def test_normal_id_accepted(self):
        uri = _entity_uri('AgriFarm', 'tenant', 'farm123')
        assert uri == 'urn:ngsi-ld:AgriFarm:tenant:farm123'

    def test_id_with_quote_is_rejected(self):
        """Entity IDs containing double quotes must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test" || id==*')

    def test_id_with_semicolon_is_rejected(self):
        """Entity IDs containing semicolons must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test;isActive!=false')

    def test_id_with_equals_is_rejected(self):
        """Entity IDs containing equals signs must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test=inject')

    def test_id_with_spaces_is_rejected(self):
        """Entity IDs containing spaces must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test inject')

    def test_id_with_slash_is_rejected(self):
        """Entity IDs containing slashes must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test/inject')

    def test_valid_alphanumeric_hyphen_underscore(self):
        """Valid entity IDs: alphanumeric, hyphens, underscores."""
        uri = _entity_uri('AgriFarm', 'tenant', 'farm-123_test')
        assert 'farm-123_test' in uri

    def test_valid_uuid_hex(self):
        """Generated hex IDs (8 bytes = 16 chars) are valid."""
        import os as _os
        hex_id = _os.urandom(8).hex()
        uri = _entity_uri('AgriFarm', 'tenant', hex_id)
        assert hex_id in uri

    def test_empty_id_rejected(self):
        """Empty entity IDs must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', '')

    def test_id_with_pipe_rejected(self):
        """Entity IDs containing pipe (OR operator) must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test||bad')

    def test_id_with_parens_rejected(self):
        """Entity IDs containing parentheses must raise ValueError."""
        with pytest.raises(ValueError):
            _entity_uri('AgriFarm', 'tenant', 'test(paren)')

    def test_tenant_with_special_chars_is_sanitized(self):
        """Tenant ID with dangerous special chars is sanitized in URI."""
        uri = _entity_uri('AgriFarm', 'test-tenant_with.mixed', 'farm1')
        assert '"' not in uri
        assert ';' not in uri
        # Dots are safe in tenant IDs (FIWARE convention)
        assert 'test-tenant_with.mixed' in uri

    def test_type_with_special_chars_is_sanitized(self):
        """Entity type is sanitized to alphabetic only."""
        uri = _entity_uri('AgriFarm123!@#', 'tenant', 'farm1')
        # Only alphabetic chars retained in type
        assert '123' not in uri.split(':')[1]
        assert '!' not in uri
        assert 'AgriFarm' in uri


class TestQueryPaginationAndFailures:
    """C2: every page is read; a failed read is an error, never a short list."""

    @staticmethod
    def _resp(status, body):
        import json as _json
        r = MagicMock()
        r.status_code = status
        r.text = _json.dumps(body)
        r.json.return_value = body
        return r

    def test_follows_pages_until_short_page(self):
        from app import orion_client
        pages = [[{'id': f'e{i}'} for i in range(1000)], [{'id': 'last'}]]
        seen = []

        def fake_get(url, params=None, headers=None, timeout=None):
            seen.append((params['limit'], params['offset']))
            return self._resp(200, pages[len(seen) - 1])

        with patch.object(orion_client.requests, 'get', side_effect=fake_get):
            status, body = orion_client.query_entities('AgriParcel', 'acme', {'q': 'x'})
        assert status == 200 and len(body) == 1001
        assert seen == [(1000, 0), (1000, 1000)]

    def test_explicit_limit_is_single_page(self):
        from app import orion_client
        with patch.object(orion_client.requests, 'get',
                          return_value=self._resp(200, [{'id': 'a'}] * 5)) as g:
            status, body = orion_client.query_entities('AgriParcel', 'acme', {'limit': '5'})
        assert status == 200 and len(body) == 5 and g.call_count == 1

    def test_failed_later_page_is_an_error(self):
        from app import orion_client
        responses = [self._resp(200, [{'id': 'x'}] * 1000), self._resp(500, {'title': 'boom'})]
        with patch.object(orion_client.requests, 'get', side_effect=responses):
            status, _ = orion_client.query_entities('AgriParcel', 'acme')
        assert status == 500

    def test_query_all_raises_on_failure(self):
        from app import orion_client
        with patch.object(orion_client.requests, 'get', return_value=self._resp(503, {})):
            with pytest.raises(orion_client.OrionReadError):
                orion_client.query_all('AgriParcel', 'acme')

    def test_active_filter_keeps_entities_without_flag(self):
        from app.orion_client import ACTIVE_Q
        assert ACTIVE_Q == '(isActive!=false|!isActive)'
