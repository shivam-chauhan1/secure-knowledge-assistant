"""Access_Policy: which Team_Tags each Team may see, loaded from server config."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import yaml

from ska.errors import ConfigurationError

_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_-")


def _valid_name(value: Any) -> bool:
    return isinstance(value, str) and value != "" and set(value) <= _NAME_CHARS


@dataclass(frozen=True)
class AccessPolicy:
    """Immutable mapping Team -> set of visible Team_Tags."""

    grants: Mapping[str, frozenset[str]]

    @staticmethod
    def from_mapping(raw: Any, source: str = "access policy") -> "AccessPolicy":
        if not isinstance(raw, dict) or not raw:
            raise ConfigurationError(
                f"Invalid {source}: expected a non-empty mapping of team to a list of team tags"
            )
        grants: dict[str, frozenset[str]] = {}
        for team, tags in raw.items():
            if not _valid_name(team):
                raise ConfigurationError(
                    f"Invalid {source}: team names must be lowercase letters, digits, '_' or '-'"
                )
            if not isinstance(tags, (list, tuple)) or not tags:
                raise ConfigurationError(
                    f"Invalid {source}: team '{team}' must list at least one team tag"
                )
            if not all(_valid_name(t) for t in tags):
                raise ConfigurationError(
                    f"Invalid {source}: team '{team}' has an invalid team tag"
                )
            grants[team] = frozenset(tags)
        return AccessPolicy(MappingProxyType(grants))

    @staticmethod
    def load(path: str | Path) -> "AccessPolicy":
        p = Path(path)
        if not p.is_file():
            raise ConfigurationError(f"Access policy file not found: {p.name}")
        try:
            raw = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError, OSError) as exc:
            raise ConfigurationError(f"Access policy file {p.name} cannot be read as YAML") from exc
        return AccessPolicy.from_mapping(raw, source=f"access policy {p.name}")

    def teams(self) -> tuple[str, ...]:
        return tuple(sorted(self.grants))

    def team_tags(self) -> frozenset[str]:
        """Every Team_Tag granted to at least one Team."""
        out: set[str] = set()
        for tags in self.grants.values():
            out |= tags
        return frozenset(out)

    def is_defined(self, team: str) -> bool:
        return team in self.grants

    def visible_tags(self, team: str) -> frozenset[str]:
        """Tags visible to ``team``; empty (fail closed) if the Team is unknown."""
        return self.grants.get(team, frozenset())

    def can_see(self, team: str, team_tag: str) -> bool:
        return team_tag in self.visible_tags(team)
