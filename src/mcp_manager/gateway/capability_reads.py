"""Recheck the caller, service revision and selected publication at every read boundary."""
from fastapi import HTTPException

from ..core.errors import GatewayError
from .principals import owner

_UNPINNED = object()


def read_access(principal, catalog, request, user, token, row):
    """Revalidate the selected grant and target, independent of unrelated catalog updates."""
    def signature(actor, key):
        return (owner(actor, key, request), getattr(actor, "auth_version", None), getattr(actor, "role", None),
                getattr(key, "enable_resource_tools", None), getattr(key, "discovery_mode", None))

    expected = signature(user, token)

    async def authorize():
        try:
            actor, key, allowed = await principal(request, target_id=row.id)
            fresh = await catalog.get(row.id, metadata_only=True)
        except HTTPException:
            raise GatewayError("permission_revoked", "Resource access revoked") from None
        if (signature(actor, key) != expected or row.id not in allowed
                or fresh.mode == "disabled" or fresh.revision != row.revision):
            raise GatewayError("permission_revoked", "Resource access or service configuration changed")

    return authorize


async def check_read_scope(access, catalog, row, user_id, scope, *, kind, generation=_UNPINNED, enabled=None):
    """A legacy Skill with no generation must stay unindexed while being read."""
    await access()
    if enabled is not None and not enabled():
        raise GatewayError("permission_revoked", f"{kind} publication disabled")
    suffix = "" if kind == "Prompt" else " during read"
    if await catalog.index_scope(row, user_id) != scope:
        raise GatewayError("credential_changed", f"{kind} credentials changed{suffix}")
    if generation is not _UNPINNED and await catalog.index.current_generation(scope) != generation:
        raise GatewayError("permission_revoked", f"{kind} publication changed{suffix}")
