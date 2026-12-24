"""Immutable references to stored bytes, independent of storage backends."""
from dataclasses import dataclass


@dataclass(frozen=True)
class ArtifactRef:
    id: str
    size_bytes: int
    sha256: str
    namespace: str = "cache"
