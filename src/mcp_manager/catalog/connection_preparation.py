"""Connection identity, retry limits and catalog publication checks."""
import hashlib
import json

from ..core.errors import GatewayError
from ..core.services import ServerSpec
from .control_results import current_operation


def connection_spec(row, config, owner, epoch):
    """Capture the exact credential version used by this connection."""
    scope = ""
    if owner:
        auth = config.get("auth", {})
        binding = auth if epoch is None else {"auth": auth, "oauth_epoch": epoch}
        digest = json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()
        scope = hashlib.sha256(digest).hexdigest()[:16]
    return ServerSpec(
        row.id, row.transport, config, row.mode, row.isolation, row.revision,
        scope, owner, epoch, name=row.name,
    )


async def prepare_scope(spec, row, user_id, *, authorize=None, retry=True):
    """Renew credentials, then atomically materialize the connection and catalog scope."""
    for attempt in range(2 if retry else 1):
        try:
            if authorize:
                await authorize()
            prepared = await spec(row, user_id, with_scope=True)
            outcome = current_operation.get()
            if outcome is not None and outcome.row is not None and outcome.row.id == row.id:
                outcome.scope = prepared[1]
            if authorize:
                await authorize()
            return prepared
        except GatewayError as exc:
            if exc.code != "credential_changed" or attempt or not retry:
                raise
            # Preparation alone is retryable; no downstream business call has begun.


async def validate_read_scope(row, scope, prepared, generation, current_generation):
    """Only a renewal retaining this exact publication may cross the initial credential fence."""
    if prepared != scope and (
        row.auth_type != "oauth" or not generation
        or (prepared.server_id, prepared.owner, prepared.revision) != (scope.server_id, scope.owner, scope.revision)
        or await current_generation(prepared) != generation
    ):
        raise GatewayError("credential_changed", "MCP authorization changed during read preparation")
