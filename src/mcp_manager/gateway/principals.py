"""Lease keys isolate grants, but token-wide revocation reaches all of them."""
import hashlib
import secrets


def owner(user, token, request=None):
    if user:
        grant = getattr(token, "oauth_grant_id", None)
        return user.id, (token.id + ":" + grant if grant else token.id) if token else ""
    client = request.headers.get("X-MCP-Manager-Client", "") if request else ""
    if client:
        return "anonymous", hashlib.sha256(client.encode()).hexdigest()
    session = request.headers.get("Mcp-Session-Id", "") if request else ""
    if session:
        return "anonymous", "session:" + session
    if request is not None:
        # One stateless request must keep its identity across asynchronous ACL checks.
        # Separate requests remain separate principals unless a client/session id binds them.
        identity = request.scope.setdefault("mmg_anonymous_identity", secrets.token_urlsafe(24))
        return "anonymous", identity
    return "anonymous", secrets.token_urlsafe(24)


def matches_token(key, token_id):
    return key == token_id or bool(key and token_id and key.startswith(token_id + ":"))
