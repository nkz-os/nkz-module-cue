#!/usr/bin/env python3
# =============================================================================
# Authentication Middleware for CUE Module
# =============================================================================
# Trusts API Gateway validation — decodes token without signature verification.
# Extracts tenant from X-Tenant-ID header (set by API Gateway).
# Integrated gestor cross-tenant support — transparent to all routes.

import os
import re
import hmac
import hashlib
import time
import logging
from functools import wraps
from flask import request, jsonify, g
import jwt
import psycopg2

from .common.db import get_postgres_url

logger = logging.getLogger(__name__)

GESTOR_ROLE = 'GestorCUE'
HMAC_WINDOW_SECONDS = 300

# Internal-service-secret may bypass JWT for read-only reference GETs, plus an
# explicit allowlist of internal write endpoints (SIEX registration from
# field-operations and scheduled IUWS polling). It MUST NOT cover arbitrary mutations.
_INTERNAL_WRITE_PATHS = frozenset({
    '/api/modules/cue/tratamientos',
    '/api/modules/cue/tratamientos/valoracion',
    '/api/modules/cue/fertilizaciones',
    '/api/modules/cue/poll-iuws',
})


def _require_hmac() -> bool:
    # Fail-closed by default: require HMAC unless explicitly opted out for local dev/tests.
    return os.getenv('REQUIRE_HMAC_SIGNATURE', 'true').lower() not in ('0', 'false', 'no', 'off')


def verify_hmac_signature(
    secret: str,
    signature_header: str,
    token: str,
    tenant_id: str,
    window_seconds: int = HMAC_WINDOW_SECONDS,
) -> bool:
    """Verify canonical platform HMAC signature ({hexdigest}:{timestamp}).

    Payload format: '{token}|{tenant_id}|{timestamp}'.
    Fail-closed when secret or header is missing/malformed/expired.
    """
    if not secret or not signature_header:
        return False
    parts = signature_header.split(':')
    if len(parts) != 2:
        return False
    provided_sig, timestamp_str = parts
    try:
        timestamp = int(timestamp_str)
    except ValueError:
        return False
    if abs(int(time.time()) - timestamp) > window_seconds:
        return False
    payload = f'{token}|{tenant_id}|{timestamp}'
    expected_sig = hmac.new(
        secret.encode('utf-8'),
        payload.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(provided_sig, expected_sig)


def _validate_gestor_access(gestor_sub, farmer_tenant):
    """Check gestor authorization record for a farmer tenant. Returns bool."""
    conn = None
    cur = None
    try:
        conn = psycopg2.connect(get_postgres_url())
        cur = conn.cursor()
        cur.execute(
            "SELECT 1 FROM cue_gestor_autorizaciones "
            "WHERE gestor_sub = %s AND farmer_tenant = %s AND autorizado = true",
            (gestor_sub, farmer_tenant)
        )
        return cur.fetchone() is not None
    except Exception as e:
        logger.error(f"Error validating gestor access: {e}")
        return False
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


def get_request_token():
    """Extract JWT token from Authorization header or httpOnly cookie (fallback)."""
    auth_header = request.headers.get('Authorization')
    if auth_header and auth_header.startswith('Bearer '):
        return auth_header.split(' ')[1]
    return request.cookies.get('nkz_token')


# Tenant ids reach Orion headers and NGSI-LD `q` filters: accept only the platform
# alphabet so a crafted header can never break out of a filter string.
_TENANT_ID_RE = re.compile(r'^[A-Za-z0-9_-]{3,63}$')

# Read-only GET routes the internal-service secret may call without a user JWT:
# the national product catalogues consumed by field-operations and the agent (with the
# informative verdict and state of the phytosanitary one), and
# the state of one SIEX record, which field-operations reads when the record its operation
# links to is gone or before correcting it: vigente | anulado, the submission state that locks
# it, its verdict, the equipment identifier and the applicator reference (a master row id, never
# a name, NIF or card) its legal copy holds, and whether a proposed reference names an applicator.
# Farms, notebooks, submissions' content, SIEX payloads and personal data are never reachable
# with the shared secret alone.
_INTERNAL_READ_PATTERNS = (
    re.compile(r'^/api/modules/cue/productos-ropo(/[^/]+)?$'),
    re.compile(r'^/api/modules/cue/productos-fertilizantes(/[^/]+)?$'),
    re.compile(r'^/api/modules/cue/registros/[^/]+/estado$'),
    # The public MAPA catalogue: its state, the informative verdict, the compact copy and the products
    # of a crop (no tenant data; /catalogo/usados is the tenant's and stays out).
    re.compile(r'^/api/modules/cue/catalogo/(evaluar|estado|compacto|cobertura)$'),
)


def _valid_tenant_id(tenant_id) -> bool:
    # fullmatch: `$` alone would accept a trailing newline.
    return isinstance(tenant_id, str) and bool(_TENANT_ID_RE.fullmatch(tenant_id))


# Writes on one record: the withdrawal of a use of treated seed when its sowing is corrected (the route
# refuses any other record and needs the user acted for).
_INTERNAL_WRITE_PATTERNS = (
    re.compile(r'^/api/modules/cue/tratamientos/[^/]+/baja$'),
)


def _internal_route_allowed() -> bool:
    if request.method == 'GET':
        return any(p.fullmatch(request.path) for p in _INTERNAL_READ_PATTERNS)
    return request.method == 'POST' and (request.path in _INTERNAL_WRITE_PATHS
                                          or any(p.fullmatch(request.path) for p in _INTERNAL_WRITE_PATTERNS))


def _set_identity(payload, tenant_id, user_id, username, email, roles):
    g.current_user = payload
    g.tenant = tenant_id
    g.tenant_id = tenant_id
    g.user_id = user_id
    g.username = username
    g.email = email
    g.roles = roles


def _authenticate():
    """Resolve identity and tenant into flask.g; return an error response or None."""
    internal_secret = os.getenv("INTERNAL_SERVICE_SECRET", "")
    provided = request.headers.get("X-Internal-Service-Secret", "")
    if provided:
        # Bytes comparison: compare_digest raises TypeError on non-ASCII str input.
        if not (internal_secret and hmac.compare_digest(
                provided.encode('utf-8'), internal_secret.encode('utf-8'))):
            logger.warning("Rejected internal call: invalid secret path=%s", request.path)
            return jsonify({'error': 'Credencial de servicio inválida'}), 401
        if not _internal_route_allowed():
            logger.warning("Rejected internal call: route not allowed method=%s path=%s",
                           request.method, request.path)
            return jsonify({'error': 'Ruta no permitida para llamadas de servicio'}), 403
        tenant_id = request.headers.get("X-Tenant-ID", "")
        if not _valid_tenant_id(tenant_id):
            logger.warning("Rejected internal call: invalid tenant path=%s", request.path)
            return jsonify({'error': 'X-Tenant-ID ausente o inválido'}), 400
        logger.info("Internal service call method=%s path=%s tenant=%s",
                    request.method, request.path, tenant_id)
        _set_identity({}, tenant_id, "internal-service", "internal-service", "", [])
        return None

    token = get_request_token()
    if not token:
        return jsonify({'error': 'Falta cabecera de autorización o es inválida'}), 401

    tenant_id = request.headers.get('X-Tenant-ID')

    if _require_hmac():
        hmac_secret = os.getenv('HMAC_SECRET', '')
        sig_header = request.headers.get('X-Auth-Signature', '')
        if not tenant_id or not verify_hmac_signature(hmac_secret, sig_header, token, tenant_id):
            logger.warning("Rejected request with missing or invalid X-Auth-Signature")
            return jsonify({'error': 'Firma de autenticación inválida o ausente'}), 401

    try:
        # The gateway validated the JWT signature; the HMAC above binds this exact
        # token to the tenant, so the payload is trusted only through that binding.
        payload = jwt.decode(token, options={"verify_signature": False, "verify_exp": True})
    except jwt.ExpiredSignatureError:
        logger.warning("Token expired")
        return jsonify({'error': 'El token ha expirado'}), 401
    except jwt.InvalidTokenError:
        logger.warning("Rejected malformed token")
        return jsonify({'error': 'Token inválido'}), 401

    if not tenant_id:
        tenant_id = payload.get('tenant_id') or payload.get('tenant-id') or payload.get('tenant')
    if not _valid_tenant_id(tenant_id):
        logger.warning("No valid tenant_id in token or X-Tenant-ID header")
        return jsonify({'error': 'No se encontró un ID de tenant válido'}), 401

    # Identity and roles come strictly from the HMAC-bound JWT payload,
    # never from unsigned X-User-ID / X-User-Roles headers.
    _set_identity(
        payload, tenant_id, payload.get('sub'), payload.get('preferred_username'),
        payload.get('email'), payload.get('realm_access', {}).get('roles', []),
    )

    # ── Gestor cross-tenant support ──
    if GESTOR_ROLE in g.roles:
        g.gestor_mode = True
        g.gestor_sub = g.user_id
        target_tenant = (
            request.headers.get('X-Gestor-Target-Tenant')
            or request.args.get('gestor_tenant')
        )
        if target_tenant and target_tenant != g.tenant:
            if not _valid_tenant_id(target_tenant):
                return jsonify({'error': 'Tenant destino inválido'}), 400
            if not _validate_gestor_access(g.user_id, target_tenant):
                return jsonify({
                    'error': 'No está autorizado para gestionar este tenant',
                    'gestor_sub': g.user_id,
                    'target_tenant': target_tenant,
                }), 403
            logger.info("Gestor cross-tenant access gestor_sub=%s from=%s to=%s path=%s",
                        g.user_id, g.tenant, target_tenant, request.path)
            g.tenant = target_tenant
            g.tenant_id = target_tenant
            g.gestor_target_tenant = target_tenant
    return None



def require_auth(f):
    """
    Authentication decorator for Flask routes.

    Two caller kinds (see _authenticate): the internal-service secret, limited to
    an explicit route allowlist, or a gateway-validated JWT bound to the tenant by
    the platform HMAC signature. Identity and tenant are stored in flask.g.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        auth_error = _authenticate()
        if auth_error is not None:
            return auth_error
        # The route runs outside the auth error handling: a route bug must surface
        # as its own 500, never be reported as an authentication failure.
        return f(*args, **kwargs)

    return decorated_function


def get_current_user():
    """Get current user from Flask request context."""
    return getattr(g, 'current_user', None)


def get_current_tenant():
    """Get current tenant from Flask request context."""
    return getattr(g, 'tenant', None) or getattr(g, 'tenant_id', None)
