"""Lease keys isolate grants, but token-wide revocation reaches all of them."""


def matches_token(key, token_id):
    return key == token_id or bool(key and token_id and key.startswith(token_id + ":"))
