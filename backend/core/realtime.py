"""Tenant-scoped Socket.IO: authentication on connect and per-organization rooms.

Every connection must present an access token (Socket.IO ``auth`` payload, or
an ``Authorization: Bearer`` header). Tokens in the query string are refused
because URLs end up in proxy and server logs.

A connection joins ``org:<id>`` for its own organization only (``org:0`` is the
unassigned demo workspace), and may join ``org:<id>:store:<store_id>`` for
stores that organization owns. Server code emits through ``emit_to_tenant`` /
``emit_to_store`` so an event can never reach another tenant's clients.
"""

from typing import Callable, Optional

from backend.core.tenant import tenant_from_token_payload


def tenant_room(organization_id: Optional[int]) -> str:
    return f"org:{organization_id or 0}"


def store_room(organization_id: Optional[int], store_id: int) -> str:
    return f"{tenant_room(organization_id)}:store:{store_id}"


def _bearer_from_environ(environ: dict) -> Optional[str]:
    header = (environ or {}).get("HTTP_AUTHORIZATION") or ""
    return header.split(" ", 1)[1] if header.startswith("Bearer ") else None


def authenticate_socket(environ: dict, auth, decode: Callable[[str], dict]) -> Optional[dict]:
    """Return ``{"tenant", "sub", "role"}`` for a valid access token, else None."""
    token = auth.get("token") if isinstance(auth, dict) else None
    token = token or _bearer_from_environ(environ)
    if not token:
        return None
    try:
        payload = decode(token)
    except Exception:
        return None
    if payload.get("type") == "refresh":
        return None
    return {
        "tenant": tenant_from_token_payload(payload),
        "sub": payload.get("sub"),
        "role": payload.get("role"),
    }


async def emit_to_tenant(sio, event: str, data: dict, organization_id: Optional[int]) -> None:
    await sio.emit(event, data, room=tenant_room(organization_id))


async def emit_to_store(sio, event: str, data: dict, organization_id: Optional[int], store_id: int) -> None:
    await sio.emit(event, data, room=store_room(organization_id, store_id))
