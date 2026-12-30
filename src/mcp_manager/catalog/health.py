"""Read-only projection of cached capabilities and the latest control state."""
from ..core.services import FAILURE_DEFAULTS

CAPABILITY_KEYS = ("tools", "resources", "prompts", "templates", "skills")


def failure_scope(isolation):
    return "user" if isolation == "user" else "global"


def cache_view(saved, health, *, mode, isolation, current_revision=True):
    """Preserve refresh warnings but never expose invalidated capabilities."""
    empty = {
        **{key: [] for key in CAPABILITY_KEYS},
        "cache_at": None,
        "cache_error": None,
        "cache_error_code": None,
        "cache_status": "empty",
        "cache_attempt_at": None,
        "auto_disabled": False,
        **FAILURE_DEFAULTS,
    }
    if not current_revision:
        return empty | {"cache_status": "disabled"}
    value = empty | (saved or {})
    if health is not None:
        refresh_warning = {key: value.get(key) for key in (
            "last_refresh_error", "last_refresh_error_code", "last_refresh_failure_at")}
        value.update(FAILURE_DEFAULTS, cache_error=None, cache_error_code=None, cache_stale=False)
        value.update(refresh_warning)
        value.update({key: item for key, item in health.items() if key not in {"invalidated", "failure_sequence"}})
        if health.get("invalidated"):
            value.update(cache_status="error", cache_at=None,
                         **{key[:-1] + "_count": 0 for key in CAPABILITY_KEYS})
    value["failure_scope"] = failure_scope(isolation)
    if value["cache_status"] == "empty" and value["cache_at"]:
        value["cache_status"] = "error" if value["cache_error"] else "ready"
    if mode == "disabled" or value["cache_status"] != "ready":
        value = value | {key: [] for key in CAPABILITY_KEYS}
        if mode == "disabled" and value["cache_status"] != "error":
            value["cache_status"] = "disabled"
    return value
