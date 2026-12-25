"""Credential-free, immutable catalog references shared across database backends."""
import hashlib
from dataclasses import dataclass

from ..db_types import strict_json_dumps


@dataclass(frozen=True)
class CatalogScope:
    server_id: str
    owner: str
    revision: int
    credential_generation: str


@dataclass(frozen=True)
class GenerationRef:
    id: str
    scope: CatalogScope
    digest: str
    status: str


@dataclass(frozen=True)
class CatalogPage:
    items: list[dict]
    total: int
    next_cursor: str | None
    generation: str


@dataclass(frozen=True)
class ToolRef:
    generation: str
    original_name: str
    gateway_name: str
    schema_hash: str
    artifact_id: str


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def scope_key(scope):
    return digest(strict_json_dumps([scope.server_id, scope.owner]))


def generation_scope(row):
    return CatalogScope(row.server_id, row.owner, row.revision, row.credential_generation)
