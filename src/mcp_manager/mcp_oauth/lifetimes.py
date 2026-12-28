"""OAuth lifetime representation and refresh policy."""
from datetime import UTC, datetime, timedelta

# Keep the historical permanent marker. A finite interval may extend beyond
# the calendar supported by SQL and Python, even when it fits in an integer.
PERMANENT = datetime(9999, 12, 31, tzinfo=UTC)
LAST_FINITE = datetime(9999, 12, 30, 23, 59, 59, tzinfo=UTC)


def expires_at(instant, seconds):
    if not seconds:
        return PERMANENT
    if seconds >= (LAST_FINITE - instant).total_seconds():
        return LAST_FINITE
    return instant + timedelta(seconds=seconds)


def allows_refresh(settings, scope):
    return not settings["mcp_oauth_require_offline_access"] or "offline_access" in scope.split()
