"""Collect fitted dQ/dV peaks across a batch.

One call to [`fit_peaks`][cellpy.ica_fit.fit_peaks] per cell; the `peaks`
frames are stacked into one tidy frame with `cell` / `group` / `sub_group`
keys. Needs `lmfit` (`pip install cellpy[fit]`).
"""

from __future__ import annotations

import warnings
from typing import Any

import polars as pl

from cellpy.collect.cells import iter_cells
from cellpy.collect.collection import Collection, CollectionMeta

_MAX_LISTED_CELLS = 8


def collect_ica_peaks(
    batch: Any,
    cycles=None,
    direction: str = "charge",
    options: Any = None,
    **overrides,
) -> Collection:
    """Fit the dQ/dV peaks of every cell in a batch and collect them.

    Every cell is fitted on its own, with the same recipe. The number of
    peaks is found per cell (unless `n_peaks` is given), so peak 2 in one
    cell is not always the same feature as peak 2 in another: compare the
    centres before comparing areas.

    Args:
        batch: The batch.
        cycles: Cycles to fit. A cell is fitted on those of the requested
            cycles that it has. `None` fits every cycle.
        direction: `"charge"`, `"discharge"` or `"both"`.
        options: An [`IcaFitOptions`][cellpy.ica_fit.IcaFitOptions].
        **overrides: Individual `IcaFitOptions` fields, such as `n_peaks=2`.

    Returns:
        A `Collection` of kind `"ica_peaks"`. Its data are the columns of
        `PEAK_COLS` plus `cell`, `group` and `sub_group`. Cells with no
        fitted peak are left out with a warning and listed in
        `meta.cells_skipped`. `meta.options["not_identifiable"]` counts, per
        cell, the half-cycles whose fit is not identifiable.

    Examples:
        >>> from cellpy.collect import collect_ica_peaks
        >>> peaks = collect_ica_peaks(batch, cycles=[2, 10, 50], n_peaks=2)
        >>> peaks.plot(quantities=("center", "area"))
    """
    from cellpy import ica_fit

    options = options or ica_fit.IcaFitOptions()
    if overrides:
        options = options.replace(**overrides)
    requested = None if cycles is None else ([cycles] if isinstance(cycles, int) else list(cycles))

    frames: list[pl.DataFrame] = []
    included: list[str] = []
    skipped: list[str] = []
    not_identifiable: dict[str, int] = {}
    for item in iter_cells(batch):
        cell_cycles = requested
        if requested is not None:
            available = set(item.cell.get_cycle_numbers())
            cell_cycles = [cycle for cycle in requested if cycle in available]
        try:
            fit = ica_fit.fit_peaks(item.cell, cell_cycles, direction, options) if cell_cycles != [] else None
        except ValueError:  # no usable curve for this cell
            fit = None
        if fit is None or fit.peaks.empty:
            skipped.append(item.label)
            continue
        frames.append(
            pl.from_pandas(fit.peaks).with_columns(
                pl.lit(item.label).alias("cell"),
                pl.lit(item.group).alias("group"),
                pl.lit(item.sub_group).alias("sub_group"),
            )
        )
        included.append(item.label)
        fitted = fit.report[fit.report["n_peaks"] > 0]
        not_identifiable[item.label] = int((~fitted["identifiable"].astype(bool)).sum())

    if skipped:
        listed = ", ".join(repr(label) for label in skipped[:_MAX_LISTED_CELLS])
        if len(skipped) > _MAX_LISTED_CELLS:
            listed += f", … ({len(skipped)} cells in total)"
        warnings.warn(f"collect_ica_peaks left out cells with no fitted peak: {listed}.", UserWarning, stacklevel=2)

    meta = CollectionMeta(
        kind="ica_peaks",
        batch_name=batch.journal.name,
        options={
            "cycles": requested,
            "direction": direction,
            "domain": options.domain,
            "n_peaks": options.n_peaks,
            "not_identifiable": not_identifiable,
        },
        cells_included=included,
        cells_skipped=skipped,
    )
    return Collection(
        data=pl.concat(frames, how="diagonal_relaxed") if frames else pl.DataFrame(),
        kind="ica_peaks",
        name=f"{batch.journal.name or 'batch'}_ica_peaks",
        meta=meta,
    )
