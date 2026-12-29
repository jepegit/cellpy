"""Voltage traces of one type of step for a batch (#352).

The default is one curve per cell: the raw rows of the earliest ``rest`` step.
``step_type`` selects another type and ``all_steps`` takes every step of it.
This module only collects; drawing lives in `cellpy.collect.rest_plot`.
"""

from __future__ import annotations

import warnings
from typing import Any

import polars as pl

from cellpy.collect.cells import iter_cells
from cellpy.collect.collection import Collection, CollectionMeta
from cellpy.collect.options import FirstRestOptions
from cellpy.readers.capacity_curves import get_first_rest, resolve_step_types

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


def _warn_left_out(skipped: list[str], step_types: tuple[str, ...]) -> None:
    listed = ", ".join(repr(label) for label in skipped[:_MAX_LISTED_CELLS])
    if len(skipped) > _MAX_LISTED_CELLS:
        listed += f", … ({len(skipped)} cells in total)"
    hint = ""
    if step_types == ("rest",):
        hint = (
            " A rest where the voltage drifts is labelled ocvrlx_up or "
            "ocvrlx_down; step_type=('rest', 'ocv') includes it."
        )
    warnings.warn(
        f"collect_first_rest left out cells with no {' or '.join(step_types)} "
        f"step: {listed}. A cell drops out when it has no such step, or the "
        f"step has no raw rows.{hint}",
        UserWarning,
        stacklevel=3,
    )


def collect_first_rest(batch: Any, options: FirstRestOptions | None = None, **overrides) -> Collection:
    """Collect the voltage trace of one type of step for each cell.

    The trace is `CellpyCell.get_first_rest`: the earliest step whose
    type is exactly ``options.step_type`` (default ``rest``), or every such
    step with ``options.all_steps``. A cell with no such step is skipped.
    The call warns (``UserWarning``) and names it. ``meta.cells_included``
    lists cells that contributed rows; ``meta.cells_skipped`` lists the
    rest. Several tests on one cell are treated as one.

    ``step_order`` in the frame counts the collected steps of a cell from 1.

    ``options.x`` (default ``step_time``) is the horizontal column
    `plot` uses unless the caller passes ``x=`` there. The frame keeps
    ``step_time`` and ``test_time`` either way.

    Examples:
        >>> from cellpy.collect import collect_first_rest
        >>> traces = collect_first_rest(batch)
        >>> traces.plot()                  # step_time vs potential
        >>> traces.plot(x="test_time")
        >>> collect_first_rest(batch, step_type=("rest", "ocv"))
        >>> collect_first_rest(batch, step_type="charge", all_steps=True)
    """
    opts = options or FirstRestOptions()
    if overrides:
        opts = opts.replace(**overrides)
    step_types = resolve_step_types(opts.step_type)

    frames: list[pl.DataFrame] = []
    included: list[str] = []
    skipped: list[str] = []
    for item in iter_cells(batch):
        trace = _as_polars(
            get_first_rest(item.cell, step_type=step_types, all_steps=opts.all_steps)
        )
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
        _warn_left_out(skipped, step_types)

    data = pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame()
    for transform in opts.transforms:
        data = transform(data)

    meta = CollectionMeta(
        kind="first_rest",
        batch_name=getattr(getattr(batch, "journal", None), "name", None),
        options={
            "x": opts.x,
            "step_type": list(step_types),
            "all_steps": opts.all_steps,
        },
        cells_included=included,
        cells_skipped=skipped,
    )
    batch_name = meta.batch_name or "batch"
    return Collection(
        data=data,
        kind="first_rest",
        name=f"{batch_name}_{'all' if opts.all_steps else 'first'}_{'_'.join(step_types)}",
        meta=meta,
    )
