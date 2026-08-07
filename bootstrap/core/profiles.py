"""Profiles & config stacking for the kernel surface (in-process assembly).

``OFFLINE`` is the baseline profile. ``load_config`` stacks already-loaded config
layers nearest-wins (later top-level keys override earlier ones). ``Server.build``
passes the resolved ``memory_api`` namespace to the original mem2.0 assembler, so
model plugins, stores, and retrieval budgets can be selected without changing the
competition HTTP adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

OFFLINE: Dict[str, Any] = {"profile": "offline"}


@dataclass
class Config:
    """Resolved configuration handed to :func:`server.build`."""

    profile: str = "offline"
    policies: Dict[str, str] = field(default_factory=dict)
    settings: Dict[str, Any] = field(default_factory=dict)


def load_config(layers: List[Dict[str, Any]], spaces: Any = None) -> Config:
    """Merge config ``layers`` (nearest-wins) into a single :class:`Config`."""
    merged: Dict[str, Any] = {}
    for layer in layers:
        if layer:
            merged.update(layer)
    return Config(
        profile=str(merged.get("profile", "offline")),
        policies=dict(merged.get("policies", {})),
        settings=merged,
    )
