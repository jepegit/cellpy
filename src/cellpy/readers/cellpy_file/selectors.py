"""Load selector and limits for cellpy-file (HDF5) reads."""

from __future__ import annotations

from dataclasses import dataclass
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
