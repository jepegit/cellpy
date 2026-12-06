"""First-rest traces for a batch.

One curve per cell: the raw rows of the earliest ``rest`` step. Later slices
of #352 will select other step types. This module only collects; drawing lives
in `cellpy.plotting.first_rest`.
"""

from __future__ import annotations

import warnings
from typing import Any

import polars as pl

from cellpy.collect.cells import iter_cells
from cellpy.collect.collection import Collection, CollectionMeta
from cellpy.collect.options import FirstRestOptions
from cellpy.readers.capacity_curves import get_first_rest

_MAX_LISTED_CELLS = 8


def _as_polars(frame: Any) -> pl.DataFrame | None:
    if frame is None:
        return None
    if isinstance(frame, pl.DataFrame):
        return frame
    try:
        return pl.from_pandas(frame)
    except (TypeError, ValueError):
        return None


def _warn_left_out(skipped: list[str]) -> None:
    listed = ", ".join(repr(label) for label in skipped[:_MAX_LISTED_CELLS])
    if len(skipped) > _MAX_LISTED_CELLS:
        listed += f", … ({len(skipped)} cells in total)"
    warnings.warn(
        "collect_first_rest left out cells with no first rest: "
        f"{listed}. A cell drops out when it has no rest step, or that "
        "step has no raw rows.",
        UserWarning,
        stacklevel=3,
    )


def collect_first_rest(batch: Any, options: FirstRestOptions | None = None, **overrides) -> Collection:
    """Collect one first-rest voltage trace per cell.

    The trace is `CellpyCell.get_first_rest`: the earliest step whose
    type is exactly ``rest``. A cell with no such step is skipped. The
    call warns (``UserWarning``) and names it. ``meta.cells_included``
    lists cells that contributed rows; ``meta.cells_skipped`` lists the
    rest. Several tests on one cell still produce one curve.

    ``options.x`` (default ``step_time``) is the horizontal column
    `plot` uses unless the caller passes ``x=`` there. The frame keeps
    ``step_time`` and ``test_time`` either way.

    Examples:
        >>> from cellpy.collect import collect_first_rest
        >>> traces = collect_first_rest(batch)
        >>> traces.plot()                  # step_time vs potential
        >>> traces.plot(x="test_time")
    """
    opts = options or FirstRestOptions()
    if overrides:
        opts = opts.replace(**overrides)

    frames: list[pl.DataFrame] = []
    included: list[str] = []
    skipped: list[str] = []
    for item in iter_cells(batch):
        trace = _as_polars(get_first_rest(item.cell))
        if trace is None or trace.height == 0:
            skipped.append(item.label)
            continue
        frames.append(
            trace.with_columns(
                pl.lit(item.label).alias("cell"),
                pl.lit(item.group).alias("group"),
                pl.lit(item.sub_group).alias("sub_group"),
            )
        )
        included.append(item.label)

    if skipped:
        _warn_left_out(skipped)

    data = pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()
    for transform in opts.transforms:
        data = transform(data)

    meta = CollectionMeta(
        kind="first_rest",
        batch_name=getattr(getattr(batch, "journal", None), "name", None),
        options={"x": opts.x},
        cells_included=included,
        cells_skipped=skipped,
    )
    batch_name = meta.batch_name or "batch"
    return Collection(
        data=data,
        kind="first_rest",
        name=f"{batch_name}_first_rest",
        meta=meta,
    )
