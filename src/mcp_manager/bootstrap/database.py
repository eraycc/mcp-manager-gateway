"""Bind database sessions to storage initialization at application startup."""
from ..database import SessionStore


class Database(SessionStore):
    async def initialize(self, *, allow_storage_migration=None, runtime_guard=None):
        from ..maintenance.storage_migration import initialize_storage
        from ..storage.storage_runtime import warn_sqlite_runtime

        warn_sqlite_runtime()
        await initialize_storage(self, allow_migration=allow_storage_migration, runtime_guard=runtime_guard)
