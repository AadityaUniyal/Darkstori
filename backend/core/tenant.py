"""Multi-tenancy context management.

Uses Python contextvars to store the active tenant (organization_id)
for the duration of a request, ensuring safe data isolation.
"""

from contextvars import ContextVar
from typing import Optional

# Context variable that holds the current organization_id for the thread/task
_current_tenant_id: ContextVar[Optional[int]] = ContextVar("current_tenant_id", default=None)


def set_current_tenant_id(tenant_id: Optional[int]) -> None:
    """Set the active organization_id context."""
    _current_tenant_id.set(tenant_id)


def get_current_tenant_id() -> Optional[int]:
    """Retrieve the active organization_id context."""
    return _current_tenant_id.get()


def clear_current_tenant_id() -> None:
    """Clear the active organization_id context."""
    _current_tenant_id.set(None)


# Tenant 0 is the shared, unassigned demo workspace: it only sees rows whose
# organization_id IS NULL. ``None`` disables tenant filtering entirely, so it is
# reserved for the few request paths below that must look across tenants
# before an identity exists and that scope their own queries explicitly.
UNASSIGNED_TENANT = 0

UNSCOPED_PATH_PREFIXES = (
    # Login, registration, refresh and password reset resolve a user before
    # any tenant is known. Authenticated auth calls (/me, api-key) are still
    # scoped because a valid token takes precedence below.
    "/api/v1/auth/",
    # HMAC-verified; the handler binds the verified organization itself.
    "/api/v1/ingestion/storefront/webhook/receive",
    # Public QR quality-passport lookup: the unguessable QR value is the
    # capability, so it intentionally resolves across organizations.
    "/api/v1/vision-pack/passport/",
)


def tenant_from_token_payload(payload: dict) -> int:
    """Map a verified JWT payload to a tenant id (0 when it carries no org)."""
    raw = payload.get("org_id") or payload.get("organization_id")
    if str(raw or "").isdigit() and int(raw) > 0:
        return int(raw)
    return UNASSIGNED_TENANT


def resolve_request_tenant(path: str, auth_header: Optional[str], decode) -> Optional[int]:
    """Decide the tenant scope for one request. Fails closed.

    * A valid bearer token scopes the request to its organization.
    * A missing or invalid token falls back to the unassigned demo workspace,
      never to "no filter" - except on the explicit UNSCOPED_PATH_PREFIXES.
    """
    if auth_header and auth_header.startswith("Bearer "):
        try:
            payload = decode(auth_header.split(" ", 1)[1])
            if payload.get("type") != "refresh":
                return tenant_from_token_payload(payload)
        except Exception:
            pass  # invalid token: treat exactly like an anonymous request
    if path.startswith(UNSCOPED_PATH_PREFIXES):
        return None
    return UNASSIGNED_TENANT
