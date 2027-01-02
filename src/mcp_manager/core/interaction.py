"""Immutable host features and request-local state shared by the proxy layers."""
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

UI = "io.modelcontextprotocol/ui"
MIME = "text/html;profile=mcp-app"
CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"


@dataclass(frozen=True)
class Features:
    apps: bool = False
    modes: tuple[str, ...] = ()
    legacy: bool = False

    def elicitation(self):
        return {mode: {} for mode in self.modes}


@dataclass
class Exchange:
    features: Features
    route: str
    handle: str | None
    answers: dict | None
    ask: Any = None
    completed: Any = None
    state: str | None = None
    round: int = 0
    expires: float = 0
    extensions: dict = field(default_factory=dict)


current_exchange: ContextVar[Exchange | None] = ContextVar("mmg_exchange", default=None)


def app_only(tool):
    meta = tool.get("_meta") or {}
    ui = meta.get("ui") if isinstance(meta, dict) else None
    if not isinstance(ui, dict) or "visibility" not in ui:
        return False
    visibility = ui["visibility"]
    return not isinstance(visibility, list) or "model" not in visibility


connection_features: ContextVar[Features | None] = ContextVar("mmg_connection_features", default=None)
