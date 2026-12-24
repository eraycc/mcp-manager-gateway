"""Read the effective search settings without importing HTTP routes."""
from ..database import SystemSetting

SETTING_KEY = "discovery_embedding"
DEFAULTS = {
    "enabled": False,
    "base_url": "",
    "model": "",
    "api_key": "",
    "timeout_seconds": 2,
    "build_timeout_seconds": 30,
    "min_similarity": 0.5,
}


async def load_embedding_config(state) -> dict:
    async with state.db.session() as session:
        row = await session.get(SystemSetting, SETTING_KEY)
    if row is None:
        return dict(DEFAULTS)
    value = state.catalog.unseal(row.value)
    if not isinstance(value, dict):
        return dict(DEFAULTS)
    return dict(DEFAULTS) | {key: value[key] for key in DEFAULTS if key in value}
