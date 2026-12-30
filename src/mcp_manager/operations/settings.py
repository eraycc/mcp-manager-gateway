"""Validation and application of the persisted console settings."""
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from fastapi import HTTPException

from ..cors import validate_hosts, validate_origins
from .translation import normalize_translation_config


def normalize_bridge_settings(values):
    # Compatibility with the former interval=0 switch. Do not normalize PATCH
    # input: new zero intervals must fail validation.
    if type(values.get("bridge_heartbeat_seconds")) is int and values["bridge_heartbeat_seconds"] == 0:
        return values | {"bridge_heartbeat_seconds": 90, "bridge_missed_heartbeats": 0}
    return values


def validate_patch(current, data):
    """Normalize incoming values without accepting retired heartbeat syntax."""
    if "translation_config" in data:
        try:
            data["translation_config"] = normalize_translation_config(data["translation_config"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    result = current | data
    try:
        result["translation_config"] = normalize_translation_config(result["translation_config"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    for key in ("oauth_login_enabled", "oauth_registration_enabled", "registration_enabled", "token_auth_enabled", "refresh_enabled", "update_auto_check",
                "embedded_resource.inject", "exposeNativeResources", "publishSkills", "publishMmgGuide"):
        if not isinstance(result[key], bool):
            raise HTTPException(422, key + " must be a boolean")
    for key in ("jwt_days", "idle_seconds", "log_retention_days", "audit_log_retention_days"):
        if not isinstance(result[key], (int, float)) or isinstance(result[key], bool) or result[key] < 0:
            raise HTTPException(422, key + " must be nonnegative")
    update_interval = result["update_check_interval_seconds"]
    if type(update_interval) is not int or not 1 <= update_interval <= 2**31 - 1:
        raise HTTPException(422, "update_check_interval_seconds must be an integer from 1 to 2147483647")
    connection_ttl = result["connection_ttl_seconds"]
    if type(connection_ttl) is not int or not 0 <= connection_ttl <= 2**31 - 1:
        raise HTTPException(422, "connection_ttl_seconds must be an integer from 0 to 2147483647")
    for key, minimum, maximum in (("bridge_heartbeat_seconds", 1, 86400), ("bridge_missed_heartbeats", 0, 100)):
        if type(result[key]) is not int or not minimum <= result[key] <= maximum:
            raise HTTPException(422, key + " must be an integer from " + str(minimum) + " to " + str(maximum))
    threshold = result["startup_failure_threshold"]
    if not isinstance(threshold, int) or isinstance(threshold, bool) or not 1 <= threshold <= 100:
        raise HTTPException(422, "startup_failure_threshold must be an integer from 1 to 100")
    if not isinstance(result["title"], str) or not 1 <= len(result["title"]) <= 128:
        raise HTTPException(422, "Title must contain 1–128 characters")
    if result["anonymous_scope_mode"] not in ("selected", "all") or not isinstance(result["anonymous_mcp_ids"], list):
        raise HTTPException(422, "Invalid anonymous scope")
    validate_origins(result["cors_origins"])
    result["allowed_hosts"] = validate_hosts(result["allowed_hosts"])
    if "allowed_hosts" in data:
        data["allowed_hosts"] = result["allowed_hosts"]
    ZoneInfo(result["timezone"])
    CronTrigger.from_crontab(result["refresh_cron"], timezone=result["timezone"])


def apply_runtime_settings(state, values):
    """Apply the same committed snapshot on startup and on live updates."""
    state.cors_origins = values["cors_origins"]
    state.allowed_hosts = values["allowed_hosts"]
    state.logs.timezone = ZoneInfo(values["timezone"])
    state.runtime.idle_seconds = values["idle_seconds"]
    state.runtime.connection_ttl_seconds = values["connection_ttl_seconds"]
    state.runtime.bridge_heartbeat_seconds = values["bridge_heartbeat_seconds"]
    state.runtime.bridge_missed_heartbeats = values["bridge_missed_heartbeats"]
    state.catalog.startup_failure_threshold = values["startup_failure_threshold"]
    if hasattr(state, "protocol"):
        state.protocol.publish_skills = values["publishSkills"] is True
        state.protocol.publish_mmg_guide = values["publishMmgGuide"] is True
