"""Load selector, limits, and cheap v9 peek manifest for cellpy-file reads."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cellpy.readers.data_structures import Data


@dataclass(frozen=True)
class LoadSelector:
    max_cycle: int | None = None

    @classmethod
    def from_dict(cls, selector: dict | None) -> "LoadSelector":
        if not selector:
            return cls(max_cycle=None)
        return cls(max_cycle=selector.get("max_cycle"))


@dataclass
class LoadLimits:
    limit_loaded_cycles: int | None = None
    limit_data_points: int | None = None


@dataclass
class LoadResult:
    data: "Data"
    file_version: int
    limit_data_points: int | None
    limit_loaded_cycles: int | None
    # v9 ``meta.json`` ``cellpy_units`` object. ``None`` for HDF5 (v4–v8),
    # which does not store it. An empty mapping means "no stored overrides".
    cellpy_units: dict[str, Any] | None = None

    @classmethod
    def from_limits(
        cls,
        data: "Data",
        file_version: int,
        limits: LoadLimits,
        *,
        cellpy_units: dict[str, Any] | None = None,
    ) -> "LoadResult":
        return cls(
            data=data,
            file_version=file_version,
            limit_data_points=limits.limit_data_points,
            limit_loaded_cycles=limits.limit_loaded_cycles,
            cellpy_units=cellpy_units,
        )


@dataclass(frozen=True)
class CellpyManifest:
    """Cheap v9 peek: meta + parquet footers, no table bodies.

    ``cycle_count`` is ``summary.parquet`` row count when that member exists
    (one summary row per cycle in normal files), else ``None``.
    """

    path: str
    cellpy_file_version: int
    cell: dict[str, Any]
    tests: dict[str, Any]
    frames: tuple[str, ...]
    columns: dict[str, tuple[str, ...]]
    num_rows: dict[str, int]
    member_sizes: dict[str, int]
    cycle_count: int | None = None
    raw_data_files: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """JSON-friendly copy of the manifest."""
        payload = asdict(self)
        payload["frames"] = list(self.frames)
        payload["columns"] = {name: list(cols) for name, cols in self.columns.items()}
        return payload
