"""Interpret existing OAuth token status without importing the login flow."""
import math
import time


def token_expiry(value: dict) -> float:
    """JSON null means no expiry; accept historical sealed positive Infinity."""
    expiry = value.get("expires_at")
    if expiry is None:
        return float("inf")
    try:
        number = float(expiry)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if not math.isnan(number) else 0.0


def oauth_auth_status(payload):
    token = payload.get("oauth_token", {})
    if payload.get("oauth_state", {}).get("status") == "needs_reauth" or not token.get("access_token"):
        return "needs_reauth"
    return "valid" if token_expiry(token) > time.time() + 60 else "expired"
