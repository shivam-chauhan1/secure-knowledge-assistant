"""Version comparison and Current_Version resolution (Requirements 4.1-4.4)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from ska.model import Document, IngestionError


def parse_version(version: str) -> tuple[int, ...]:
    """Parse a dot-separated version of non-negative integers."""
    return tuple(int(part) for part in version.split("."))


def compare_versions(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    """Compare component by component as integers; missing trailing components are zero.

    Returns -1, 0 or 1.
    """
    n = max(len(a), len(b))
    pa = a + (0,) * (n - len(a))
    pb = b + (0,) * (n - len(b))
    return (pa > pb) - (pa < pb)


@dataclass(frozen=True)
class VersionResolution:
    current: list[tuple[str, Document]] = field(default_factory=list)
    superseded: list[tuple[str, Document]] = field(default_factory=list)
    errors: list[IngestionError] = field(default_factory=list)


def resolve_versions(items: Iterable[tuple[str, Document]]) -> VersionResolution:
    """Keep the highest version per doc_id; exclude Superseded_Versions.

    Items are (filename, Document). The decision uses the version field only;
    status stays metadata. If the highest version is shared by several files of
    one doc_id, all of those files are excluded and an error naming them is
    recorded for each. Input order is preserved in the outputs.
    """
    groups: dict[str, list[tuple[str, Document]]] = defaultdict(list)
    for item in items:
        groups[item[1].doc_id].append(item)

    current: list[tuple[str, Document]] = []
    superseded: list[tuple[str, Document]] = []
    errors: list[IngestionError] = []

    for doc_id, group in groups.items():
        top = group[0][1].version
        for _, doc in group[1:]:
            if compare_versions(doc.version, top) > 0:
                top = doc.version
        winners = [it for it in group if compare_versions(it[1].version, top) == 0]
        superseded.extend(it for it in group if compare_versions(it[1].version, top) != 0)
        if len(winners) == 1:
            current.append(winners[0])
        else:
            names = sorted(fn for fn, _ in winners)
            joined = " and ".join(f"'{n}'" for n in names)
            for fn in names:
                errors.append(
                    IngestionError(
                        filename=fn,
                        message=(
                            f"doc_id '{doc_id}' has equal versions in {joined}; "
                            "both files excluded"
                        ),
                    )
                )
    return VersionResolution(current=current, superseded=superseded, errors=errors)
