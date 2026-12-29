"""Convenience collector + recipes.

`BatchCollector` is the thin successor of the legacy
``utils.collectors.BatchCollector`` family: run a collect function, hold the
resulting `Collection`, and offer
``save`` / ``plot`` on top. It replaces the "elevated arguments" machinery --
~20 parameters redeclared per subclass and merged through three priority
layers -- with a single options object plus a collect callable. The handover
of ``plot`` to ``cellpy.plotting`` lives here too.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import polars as pl

from cellpy.collect.curves import collect_cycles
from cellpy.collect.dva import collect_dva
from cellpy.collect.ica import collect_ica
from cellpy.collect.options import (
    CurveOptions,
    FirstRestOptions,
    SummaryOptions,
)
from cellpy.collect.rest import collect_first_rest
from cellpy.collect.summary import collect_summaries

if TYPE_CHECKING:
    from cellpy.ica import IcaOptions

logger = logging.getLogger(__name__)

#: A collect function takes ``(batch, options, **overrides)`` -> Collection.
Collector = Callable[..., Any]


class BatchCollector:
    """Run a collect function and hold its `Collection`.

    Args:
        batch: the `Batch` to collect from.
        collector: a collect callable, e.g. `collect_summaries`.
        options: the options dataclass for ``collector`` (optional).
        name: display/base name (defaults to the batch/journal name).
        autorun: run the collector immediately (default ``True``).
        **overrides: option overrides forwarded to ``collector``.
    """

    def __init__(
        self,
        batch: Any,
        collector: Collector,
        options: Any | None = None,
        *,
        name: str | None = None,
        autorun: bool = True,
        **overrides,
    ):
        self.batch = batch
        self.collector = collector
        self.options = options
        self.overrides = overrides
        self.name = name or getattr(batch.journal, "name", None) or "batch"
        self._collection: Any | None = None
        if autorun:
            self.update()

    def update(self, **overrides) -> "BatchCollector":
        """(Re)run the collector; extra kwargs merge into the option overrides."""
        if overrides:
            self.overrides = {**self.overrides, **overrides}
        self._collection = self.collector(self.batch, self.options, **self.overrides)
        return self

    @property
    def collection(self) -> Any:
        if self._collection is None:
            self.update()
        return self._collection

    @property
    def data(self) -> pl.DataFrame:
        return self.collection.data

    def save(self, directory: str | Path, **kwargs) -> list[Path]:
        """Persist the collected **frame** (+ ``meta.json``) -- data only.

        Explicit directory, no cwd fallback. This writes no figures: use
        `save_figure` for an image file, `to_image` for the bytes,
        or `save_image_files` for a png/svg/json
        set from a figure you already have.

        Args:
            directory: Where to write ``<name>.<fmt>`` and ``<name>.meta.json``.
            **kwargs: Forwarded to
                `save` (e.g.
                ``formats=("parquet", "csv", "json", "xlsx")``).

        Returns:
            The paths written.
        """
        return self.collection.save(directory, **kwargs)

    def plot(self, **kwargs) -> Any:
        """Draw the collection via ``cellpy.plotting``.

        Args:
            **kwargs: Forwarded to `plot` --
                e.g. ``height``, ``backend``, ``legend_title`` or
                ``layout`` / ``kind`` (cycles / ICA / DVA).

        Returns:
            A backend-native figure object.
        """
        plot = getattr(self.collection, "plot", None)
        if plot is None:
            raise NotImplementedError(
                "Collection plotting is handed over to cellpy.plotting. "
                "Use `.data` for the collected frame in the meantime."
            )
        return plot(**kwargs)

    def to_image(self, fmt: str = "png", *, scale: float = 1.0, **plot_kwargs) -> bytes:
        """Render `plot` and return static image bytes (needs kaleido).

        Args:
            fmt: ``png``, ``svg``, ``pdf``, ``jpg``/``jpeg``, or ``webp``.
            scale: Pixel scale factor for kaleido.
            **plot_kwargs: Forwarded to `plot`.

        Returns:
            Encoded image bytes (see `save_figure` to write a file).
        """
        return self.collection.to_image(fmt, scale=scale, **plot_kwargs)

    def save_figure(
        self, path: str | Path, *, scale: float = 1.0, **plot_kwargs
    ) -> Path:
        """Render `plot` and write the figure to *path* (needs kaleido).

        The image format comes from the suffix (``.png`` when there is none).
        `save` writes the data; this writes the picture.

        Args:
            path: Target file, e.g. ``"out/cycle_life.png"``.
            scale: Pixel scale factor for kaleido.
            **plot_kwargs: Forwarded to `plot`.

        Returns:
            The path written.
        """
        return self.collection.save_figure(path, scale=scale, **plot_kwargs)

    def __repr__(self) -> str:  # pragma: no cover - trivial
        kind = getattr(self._collection, "kind", "?")
        rows = getattr(getattr(self._collection, "data", None), "height", "?")
        return f"<BatchCollector {self.name!r} kind={kind} rows={rows}>"


def _given(**candidates: Any) -> dict[str, Any]:
    """Keep only the arguments the caller actually set (``None`` = not set).

    The convenience collectors spell the common options out in their signature
    so Jupyter's ``Shift-Tab`` shows them (#924), but the defaults live on the
    options dataclasses -- passing ``None`` through would overwrite them.
    """
    return {name: value for name, value in candidates.items() if value is not None}


def _summary_headers(batch: Any) -> Any:
    """The summary header set (``c.schema.summary``) of the batch's first cell.

    Named plot families are header-bound, so resolving one for a batch needs a
    loaded cell (#927). Any included cell will do -- a batch mixing schemas is
    not collectable into one frame anyway.
    """
    for cell in getattr(batch, "cells", {}).values():
        schema = getattr(cell, "schema", None)
        headers = getattr(schema, "summary", None)
        if headers is not None:
            return headers
    raise ValueError(
        "cannot resolve a plot family without a loaded cell: the family's "
        "columns depend on the cell's summary schema. Load the batch first "
        "(b.update() / b.load()), or pass columns= / options= directly."
    )


def _family_options(batch: Any, name: str) -> SummaryOptions:
    """Build `SummaryOptions` for the named family (see #927/#868)."""
    from cellpy.plotting import get_family

    return get_family(name).summary_options(_summary_headers(batch))


def summary_collector(
    batch: Any,
    options: SummaryOptions | None = None,
    *,
    family: str | None = None,
    y: str | None = None,
    columns: Any = None,
    group_it: bool | None = None,
    custom_group_labels: Any = None,
    rate: float | None = None,
    max_cycle: int | None = None,
    partition_by_cv: bool | None = None,
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """Collect the per-cell summaries of a batch (cycle-life data).

    Returns a `BatchCollector` holding a
    `Collection`: ``.data`` is the tidy frame, ``.plot()``
    draws it and ``.save(dir)`` writes the frame plus its metadata.

    Examples:
        >>> caps = summary_collector(b, family="fullcell_standard_gravimetric",
        ...                          group_it=True)
        >>> caps.plot(height=600)

    Args:
        batch: The `Batch` to collect from.
        options (SummaryOptions, optional): A ready options object. Wins over
            ``family`` and is still updated by the keyword arguments below.
        family (str, optional): Name of a registered plot family, the same
            names ``summary_plot(y=...)`` takes (``capacities_gravimetric``,
            ``fullcell_standard_gravimetric``, ...). Its columns and transforms
            are resolved against the first loaded cell's summary schema. An
            unknown name raises ``ValueError`` listing the known families;
            ``cellpy.plotting.families()`` lists them too.
        y (str, optional): Alias of ``family``, matching ``summary_plot(y=...)``.
        columns (sequence of str, optional): Summary columns to keep. Wins over
            ``family``. Journal keys (cell/group/...) are always kept. Plot
            facet rows follow this order top → bottom (Plotly first row on
            top).
        group_it (bool, optional): Average per journal group -> tidy long frame
            ``(group, cycle_num, variable, mean, std)``.
        custom_group_labels (mapping, optional): ``group id -> display label``,
            used for the plot legend (int or str keys both match). When omitted,
            text in the cellpy_db ``group`` column (stored as journal
            ``group_label``) is the default.
        rate (float, optional): Keep only cycles run at this C-rate (see
            ``rate_on`` / ``rate_std`` / ``rate_inverted`` on
            `SummaryOptions`).
        max_cycle (int, optional): Drop cycles above this number.
        partition_by_cv (bool, optional): Also emit ``*_non_cv`` / ``*_cv``
            capacity contributions.
        autorun (bool): Run the collector immediately (default ``True``).
        **overrides: Any other field of
            `SummaryOptions` -- ``rate_on``,
            ``rate_std``, ``rate_inverted``, ``only_selected``, ``remove_last``,
            ``normalize_cycles``, ``average_method``, ``transforms``, ...

    Returns:
        BatchCollector: bound to `collect_summaries`.

    Raises:
        ValueError: ``family``/``y`` is not a registered family, or no loaded
            cell is available to resolve it against.
    """
    name = family or y
    if options is not None and name is not None:
        logger.info(
            "summary_collector: options= is explicit, ignoring family=%r", name
        )
    elif name is not None:
        options = _family_options(batch, name)

    overrides = {
        **_given(
            columns=columns,
            group_it=group_it,
            custom_group_labels=custom_group_labels,
            rate=rate,
            max_cycle=max_cycle,
            partition_by_cv=partition_by_cv,
        ),
        **overrides,
    }
    return BatchCollector(
        batch, collect_summaries, options, autorun=autorun, **overrides
    )


def cycles_collector(
    batch: Any,
    options: CurveOptions | None = None,
    *,
    cycles: Any = None,
    rate: float | None = None,
    mode: str | None = None,
    method: str | None = None,
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """Collect voltage-capacity curves per cell and cycle.

    Returns a `BatchCollector` holding a
    `Collection`: ``.data`` is the tidy frame, ``.plot()``
    draws it and ``.save(dir)`` writes the frame plus its metadata.

    Examples:
        >>> curves = cycles_collector(b, cycles=[1, 10, 20])
        >>> curves.plot(layout="per_cell")  # or layout="per_cycle", kind="film"

    Args:
        batch: The `Batch` to collect from.
        options (CurveOptions, optional): A ready options object; the keyword
            arguments below still update it.
        cycles (sequence of int, optional): Cycles to collect. Resolved **per
            cell**, so a cell missing one cycle does not narrow the others.
        rate (float, optional): Rate-based cycle selection (see ``rate_on`` /
            ``rate_std`` / ``inverse`` on
            `CurveOptions`).
        mode (str, optional): Capacity mode forwarded to ``CellpyCell.get_cap``
            (``gravimetric`` / ``areal`` / ``absolute``).
        method (str, optional): ``forth-and-forth`` / ``back-and-forth`` /
            ``forth``, forwarded to ``CellpyCell.get_cap``.
        autorun (bool): Run the collector immediately (default ``True``).
        **overrides: Any other field of
            `CurveOptions` -- ``rate_on``, ``rate_std``,
            ``inverse``, ``transforms``.

    Returns:
        BatchCollector: bound to `collect_cycles`.
    """
    overrides = {
        **_given(cycles=cycles, rate=rate, mode=mode, method=method),
        **overrides,
    }
    return BatchCollector(batch, collect_cycles, options, autorun=autorun, **overrides)


def step_type_collector(
    batch: Any,
    options: FirstRestOptions | None = None,
    *,
    step_type: Any = None,
    all_steps: bool | None = None,
    x: str | None = None,
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """Collect the voltage trace of one type of step for each cell.

    The default is one trace per cell: the earliest step whose type is
    exactly ``step_type``. ``all_steps=True`` takes every step of that type.
    ``.plot()`` draws ``step_time`` against ``potential`` unless ``x`` says
    otherwise. ``.plot(x="test_time")`` overrides that for one figure.
    ``backend="matplotlib"`` uses the ``plotting-mpl`` extra.

    A cell with no such step is skipped. The call warns (``UserWarning``)
    with the cell label. ``meta.cells_skipped`` lists those cells.

    Examples:
        >>> # The first charge of each cell, for example a precharge
        >>> step_type_collector(b, step_type="charge").plot()
        >>> # The first hold, whether it is labelled rest or ocvrlx_*
        >>> step_type_collector(b, step_type=("rest", "ocv")).plot()
        >>> # Every charge, coloured by cycle
        >>> step_type_collector(b, step_type="charge", all_steps=True).plot(
        ...     color="cycle_num")

    Args:
        batch: The `Batch` to collect from.
        options: A `FirstRestOptions` object. Keyword arguments still update it.
        step_type (str or sequence of str, optional): Type of step (``rest``
            when omitted). With several, the earliest step of any of them is
            the first one. ``"ocv"`` means ``ocvrlx_up`` and ``ocvrlx_down``.
        all_steps (bool, optional): Collect every step of that type, not only
            the first (default ``False``).
        x: Default horizontal column for `plot` (``step_time`` when omitted).
        autorun: Run the collector immediately (default ``True``).
        **overrides: Any other field of `FirstRestOptions` (``transforms``).

    Returns:
        BatchCollector: bound to `collect_first_rest`.
    """
    overrides = {**_given(x=x, step_type=step_type, all_steps=all_steps), **overrides}
    return BatchCollector(
        batch, collect_first_rest, options, autorun=autorun, **overrides
    )


def first_rest_collector(
    batch: Any,
    options: FirstRestOptions | None = None,
    *,
    x: str | None = None,
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """Collect each cell's first rest: `step_type_collector` with its defaults.

    One voltage trace per cell: the earliest step whose type is exactly
    ``rest``. Use `step_type_collector` for other step types.

    Examples:
        >>> rests = first_rest_collector(b)
        >>> rests.plot()
        >>> rests.plot(x="test_time", backend="matplotlib")

    Args:
        batch: The `Batch` to collect from.
        options: A `FirstRestOptions` object. Keyword arguments still update it.
        x: Default horizontal column for `plot` (``step_time`` when omitted).
        autorun: Run the collector immediately (default ``True``).
        **overrides: Passed on to `step_type_collector`.

    Returns:
        BatchCollector: bound to `collect_first_rest`.
    """
    return step_type_collector(batch, options, x=x, autorun=autorun, **overrides)


def ica_collector(
    batch: Any,
    options: IcaOptions | None = None,
    *,
    cycles: Any = None,
    voltage_resolution: float | None = None,
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """Collect incremental-capacity (dQ/dV) curves per cell and cycle.

    Returns a `BatchCollector` holding a
    `Collection`: ``.data`` is the tidy frame, ``.plot()``
    draws it and ``.save(dir)`` writes the frame plus its metadata.

    Examples:
        >>> ica = ica_collector(b, cycles=[1, 10, 20])
        >>> ica.plot(layout="per_cell")

    A cell with no usable cycle curve is skipped. The call warns
    (``UserWarning``) with the cell label and continues.
    ``meta.cells_skipped`` lists those cells. A direct ``dqdv`` on that cell
    still raises ``ValueError`` (``"cycle frame is empty"``) when ``get_cap``
    returns no rows.

    Args:
        batch: The `Batch` to collect from.
        options: A [`cellpy.ica.IcaOptions`][cellpy.ica.IcaOptions] recipe.
        cycles (sequence of int, optional): Cycles to collect (resolved per
            cell).
        voltage_resolution (float, optional): Voltage step for the q(V)
            interpolation dQ/dV differentiates along.
        autorun (bool): Run the collector immediately (default ``True``).
        **overrides: Other [`IcaOptions`][cellpy.ica.IcaOptions] fields, plus
            collect-level ``transforms``.

    Returns:
        BatchCollector: bound to `collect_ica`.
    """
    overrides = {
        **_given(cycles=cycles, voltage_resolution=voltage_resolution),
        **overrides,
    }
    return BatchCollector(batch, collect_ica, options, autorun=autorun, **overrides)


def dva_collector(
    batch: Any,
    options: IcaOptions | None = None,
    *,
    cycles: Any = None,
    capacity_resolution: float | None = None,
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """Collect differential-voltage (dV/dQ) curves per cell and cycle.

    Returns a `BatchCollector` holding a
    `Collection`: ``.data`` is the tidy frame, ``.plot()``
    draws it and ``.save(dir)`` writes the frame plus its metadata.

    Examples:
        >>> dva = dva_collector(b, cycles=[1, 10, 20])
        >>> dva.plot(layout="per_cell")

    A cell with no usable cycle curve is skipped, same as `ica_collector`:
    one ``UserWarning`` names it, and ``meta.cells_skipped`` records it. A
    direct ``dvdq`` on that cell still raises when the cycle frame is empty.

    Args:
        batch: The `Batch` to collect from.
        options: A [`cellpy.ica.IcaOptions`][cellpy.ica.IcaOptions] recipe.
        cycles (sequence of int, optional): Cycles to collect (resolved per
            cell).
        capacity_resolution (float, optional): Capacity step for the V(q)
            interpolation dV/dQ differentiates along.
        autorun (bool): Run the collector immediately (default ``True``).
        **overrides: Other [`IcaOptions`][cellpy.ica.IcaOptions] fields, plus
            collect-level ``transforms``.

    Returns:
        BatchCollector: bound to `collect_dva`.
    """
    overrides = {
        **_given(cycles=cycles, capacity_resolution=capacity_resolution),
        **overrides,
    }
    return BatchCollector(batch, collect_dva, options, autorun=autorun, **overrides)


def normalize_column(
    column: str, norm_factor: float, out: str | None = None
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Build a transform that adds ``100 * column / norm_factor`` as a new series.

    Works on both the wide (non-grouped) frame -- adding an ``<out>`` column --
    and the grouped long frame -- adding an ``<out>`` *variable* with ``mean``
    (and ``std``) scaled. Missing columns are left untouched.
    """
    target = out or f"{column}_norm"

    def _transform(frame: pl.DataFrame) -> pl.DataFrame:
        if "variable" in frame.columns and "mean" in frame.columns:
            sub = frame.filter(pl.col("variable") == column)
            if sub.height == 0:
                return frame
            exprs = [
                pl.lit(target).alias("variable"),
                (100 * pl.col("mean") / norm_factor).alias("mean"),
            ]
            if "std" in sub.columns:
                exprs.append((100 * pl.col("std") / norm_factor).alias("std"))
            return pl.concat([frame, sub.with_columns(exprs)], how="diagonal_relaxed")
        if column in frame.columns:
            return frame.with_columns(
                (100 * pl.col(column) / norm_factor).alias(target)
            )
        return frame

    return _transform


def normalize_column_on_max(
    column: str, out: str | None = None, scaler: float = 100.0
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Build a transform that adds ``scaler * column / max(column)`` as a new series.

    The counterpart of `normalize_column` for the case where the reference
    value is not known up front — retention against the cell's own best cycle,
    which is what ``summary_plot`` does by default
    (``fullcell_standard_normalization_type="max"``).

    Works on both the wide (non-grouped) frame and the grouped long frame, and
    leaves the frame untouched when *column* is missing.

    Args:
        column (str): source column (wide) or ``variable`` value (long).
        out (str, optional): name of the series to add. Defaults to
            ``"<column>_norm"``.
        scaler (float): factor applied after dividing by the maximum.

    Returns:
        A ``polars.DataFrame -> polars.DataFrame`` transform.
    """
    target = out or f"{column}_norm"

    def _transform(frame: pl.DataFrame) -> pl.DataFrame:
        if "variable" in frame.columns and "mean" in frame.columns:
            sub = frame.filter(pl.col("variable") == column)
            if sub.height == 0:
                return frame
            reference = sub.select(pl.col("mean").max()).item()
            if reference in (None, 0):
                return frame
            exprs = [
                pl.lit(target).alias("variable"),
                (scaler * pl.col("mean") / reference).alias("mean"),
            ]
            if "std" in sub.columns:
                exprs.append((scaler * pl.col("std") / reference).alias("std"))
            return pl.concat([frame, sub.with_columns(exprs)], how="diagonal_relaxed")
        if column in frame.columns:
            return frame.with_columns(
                (scaler * pl.col(column) / pl.col(column).max()).alias(target)
            )
        return frame

    return _transform


def standard_gravimetric(
    batch: Any,
    norm_factor: float = 120.0,
    *,
    group_it: bool = True,
    columns: tuple[str, ...] = (
        "charge_capacity",
        "discharge_capacity",
        "coulombic_efficiency",
    ),
    retention_on: str = "discharge_capacity",
    autorun: bool = True,
    **overrides,
) -> BatchCollector:
    """The standard gravimetric summary recipe.

    Successor of ``collectors.standard_gravimetric_collector``: collect the
    charge/discharge/CE metrics, partition capacity by CV step, average per
    group, and add a normalized discharge-capacity-retention series
    (``100 * discharge / norm_factor``). Uses native cellpycore column names
    (the legacy ``*_gravimetric`` suffix is not part of the native schema).
    The figure itself lands with the plotting handover.
    """
    options = SummaryOptions(
        columns=columns,
        partition_by_cv=True,
        group_it=group_it,
        transforms=(normalize_column(retention_on, norm_factor),),
    )
    return BatchCollector(
        batch, collect_summaries, options, autorun=autorun, **overrides
    )
