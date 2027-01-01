"""The shared normalization stage: vendor frame → harmonized native raw.

Every loader used to do its own renaming, casting, timestamp conversion and
capacity fiddling. ``harmonize()`` does it once, for all of them, driven by the
loader's `LoaderDeclarations`::

    vendor file ──parse()──► vendor frame + declarations ──harmonize()──► native raw

The order of operations matters and is fixed here:

1. post hooks (vendor quirks, on vendor column names)
2. rename vendor → native, dropping undeclared columns
3. timestamps → ``epoch_time_utc`` int64 ns UTC
4. elapsed-time strings → float seconds (``duration_columns``)
5. cast to the schema dtypes
6. **reset-granularity normalization** to cycle-cumulative
7. identity and provenance stamping
8. ``validate_raw_frame``

Step 6 is the one to be careful about; see `normalize_reset_granularity`.
Step 4 must precede step 5: the schema dtype for those columns is numeric, so
casting a duration string first would null the column outright — see
`_cast_to_schema`, which now refuses to do that quietly.
"""

from __future__ import annotations

import logging
import re
import warnings
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any

import polars as pl
from cellpycore.cell_core import validate_raw_frame
from cellpy.parameters.cell_schema import default_schema

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.declarations import LoaderDeclarations, ResetGranularity
from cellpy.readers.instruments.step_counters import cumulate_per_step

logger = logging.getLogger(__name__)

_NS_PER_SECOND = 1_000_000_000

#: Forgotten-reset guard: a cycle whose first cumulative value exceeds this
#: fraction of the column's largest magnitude did not start at 0 and is rebased.
#: A legitimate first-sample increment (``I * dt``) is far below this for any
#: realistic sampling rate; a carried-over cycle is about the whole previous
#: cycle (#989).
CYCLE_START_RTOL = 1e-2

#: A counter that restarts inside a cycle "counts nothing more" there when it
#: stays under this share of the value it had before.
COUNTS_NOTHING_RTOL = 1e-2

#: How many restarts inside cycles a warning lists before it says "and N more".
MAX_LISTED_RESTARTS = 5


class ResetGranularityWarning(UserWarning):
    """A cumulative column was rebased, or looks declared with the wrong reset.

    ``cellpy.get`` silences other warnings from the harmonized read but lets
    this one through, so a wrong declaration is visible (#989, #1290).
    """


class OverlappingTestsWarning(UserWarning):
    """Tests that a loader joins as one resumed test ran at the same time.

    ``cellpy.get`` lets this one through too.
    """


@dataclass(frozen=True, eq=False)
class ResetState:
    """What `normalize_reset_granularity` needs to know beyond the chunk it
    sees, when a file is read in chunks.

    Set as ``LoaderDeclarations.reset_state`` for every chunk of the file; the
    chunks are harmonized in file order. Only ``PER_CYCLE`` columns are
    supported.

    Args:
        scales: native cumulative column → its largest magnitude over the whole
            file (``None`` when the column holds no value), so the
            forgotten-reset threshold is the one a whole-file read would use.
        starts: native cumulative column → ``(cycle, first value)`` of the
            cycle the last chunk ended in. A chunk can end inside a cycle; the
            next chunk then rebases the rest of that cycle from the same value.
            Filled in by `normalize_reset_granularity`.
        check_inside_cycles: look for a counter that drops back inside a
            cycle (and warn). The reader turns it off for chunks whose
            warnings it does not show anyway.
    """

    scales: dict[str, float | None]
    starts: dict[str, tuple] = field(default_factory=dict)
    check_inside_cycles: bool = True


def _cumulative_columns(schema) -> tuple[str, ...]:
    """The native columns that carry a reset-granularity convention."""
    return (
        schema.cumulative_charge_capacity,
        schema.cumulative_discharge_capacity,
        schema.cumulative_charge_energy,
        schema.cumulative_discharge_energy,
    )


def normalize_reset_granularity(
    raw: pl.DataFrame,
    declarations: LoaderDeclarations,
) -> pl.DataFrame:
    """Convert cumulative columns to the harmonized-raw convention.

    The target (harmonized-raw spec, *Capacity convention*) is **cumulative per
    cycle, per direction**: within a cycle the value accumulates across that
    cycle's steps, and resets to 0 at each cycle boundary. The summary path
    depends on this — per-cycle capacity is read from the cycle's *last*
    datapoint — so a wrong granularity here corrupts every capacity downstream
    without raising anything.

    Every cumulative column present in the frame is handled; a column the
    loader did not declare is treated as ``PER_CYCLE``. Conversions:

    ``PER_CYCLE`` (declared or default)
        Nominally the target, but a tester that forgot to reset at a cycle
        boundary carries the previous cycle over. Any cycle whose first value
        exceeds ``CYCLE_START_RTOL`` of the column's largest magnitude is
        rebased to start at 0; cycles that already start at (or near) 0 are
        left untouched. If the tester resets such a counter later in the cycle,
        only the rows before that are rebased.
    ``PER_TEST``
        Never resets, so the whole history is baked in. Subtract the value the
        column held entering each cycle.
    ``PER_STEP``
        Resets each step, so within a cycle we must re-accumulate with
        `cumulate_per_step`: each step that counts adds its final value; a
        step that only holds the previous value adds nothing (#1290). Silent.

    A ``PER_CYCLE`` column that drops back inside a cycle restarted there. If it
    does so once and counts nothing more in that cycle, it keeps the value from before the
    restart (``LoaderDeclarations.keep_restarted_counters``). If it counts on or
    restarts again (a new round in the same cycle, or a per-step counter), the
    values are left alone. A `ResetGranularityWarning` names the cycles and data points.

    When a ``PER_CYCLE`` or ``PER_TEST`` rebase actually changes values, one
    `ResetGranularityWarning` (a ``UserWarning``) names the columns (and, for the forgotten-reset guard, how many cycles carried over).
    A no-op (already cycle-cumulative) is silent. 1.x kept the tester column
    as-is, so a forgotten reset looked like doubled capacity; 2.x resets each
    cycle to start at 0 (#989).

    Args:
        raw: frame already renamed to native columns.
        declarations: carries ``reset_granularity`` per column.

    Returns:
        A new frame; the input is not mutated.
    """
    schema = default_schema().raw
    cycle_column = schema.cycle_num

    granularities = {
        column: declarations.reset_granularity.get(column, ResetGranularity.PER_CYCLE)
        for column in _cumulative_columns(schema)
        if column in raw.columns
    }
    if not granularities:
        return raw
    if cycle_column not in raw.columns:
        if all(g is ResetGranularity.PER_CYCLE for g in granularities.values()):
            # Nothing declared and no cycle column to guard on; validation
            # downstream reports the missing required column.
            return raw
        raise LoaderError(
            f"reset-granularity normalization needs {cycle_column!r}, which the "
            f"loader did not produce; declare it in column_map."
        )

    state = declarations.reset_state
    out = raw
    rebased: list[str] = []
    kept: list[pl.DataFrame] = []
    restarts: list[pl.DataFrame] = []
    # each cycle's first value of every per-cycle column, in one pass (a
    # column's rebase below changes only that column, so these stay valid)
    per_cycle = [column for column, granularity in granularities.items() if granularity is ResetGranularity.PER_CYCLE]
    cycle_starts: Any = raw.group_by(cycle_column, maintain_order=True).agg(pl.col(per_cycle).first()) if per_cycle else None
    for column, granularity in granularities.items():
        if state is not None and granularity is not ResetGranularity.PER_CYCLE:
            raise LoaderError(f"a chunked read supports per-cycle reset granularity only; {column!r} is {granularity}")
        if granularity is ResetGranularity.PER_CYCLE:
            if state is None:
                scale: Any = out.get_column(column).abs().max()
            else:
                scale = state.scales.get(column)
            if scale is None or scale <= 0:
                continue
            threshold = CYCLE_START_RTOL * scale
            starts = cycle_starts.select(cycle_column, pl.col(column).alias("_start"))
            offset = pl.col(column).first().over(cycle_column)
            if state is not None and starts.height:
                # The first cycle of this chunk may have begun in the chunk before.
                cycle, start = state.starts.get(column, (None, None))
                if cycle == starts.item(0, cycle_column):
                    is_open = pl.col(cycle_column) == cycle
                    start = pl.lit(start, dtype=starts.schema["_start"])
                    starts = starts.with_columns(
                        pl.when(is_open).then(start).otherwise(pl.col("_start")).alias("_start")
                    )
                    offset = pl.when(is_open).then(start).otherwise(offset)
            carried = starts.filter(pl.col("_start") > threshold).height
            carried_over = pl.when(offset > threshold).then(offset).otherwise(0.0)
            # A counter that carries on never falls, so under half of the carried
            # value the tester has set it back to 0: nothing left to subtract.
            zeroed = (pl.col(column) < 0.5 * carried_over).fill_null(False).cum_max().over(cycle_column)
            if state is not None and starts.height:
                cycle, start = starts.row(-1)
                if out.select(zeroed.last()).item():
                    start = 0.0  # the next chunk's part of this cycle is not carried over
                state.starts[column] = (cycle, start)
            if carried:
                out = out.with_columns(
                    pl.when(zeroed).then(pl.col(column)).otherwise(pl.col(column) - carried_over).alias(column)
                )
                rebased.append(
                    f"{column} ({carried} of {starts.height} cycles carried over "
                    f"from the previous cycle)"
                )
                if state is None:
                    # judge restarts against the counts without what was carried over
                    scale = out.get_column(column).abs().max()
                    threshold = CYCLE_START_RTOL * scale
            if state is None and declarations.keep_restarted_counters:
                out, found = _keep_restarted(out, column, threshold)
                kept.append(found)
            if state is None or state.check_inside_cycles:
                restarts.append(_restarts_inside_cycles(out, column, threshold))
            continue

        before = out.get_column(column)
        if granularity is ResetGranularity.PER_TEST:
            # Value entering the cycle = the column's first value in the cycle.
            # Subtracting it rebases each cycle to start at zero.
            out = out.with_columns(
                (pl.col(column) - pl.col(column).first().over(cycle_column)).alias(
                    column
                )
            )
        elif granularity is ResetGranularity.PER_STEP:
            step_column = schema.step_num
            if step_column not in out.columns:
                raise LoaderError(
                    f"per-step reset granularity for {column!r} needs "
                    f"{step_column!r}; declare it in column_map."
                )
            # The shared helper (#1290): a step adds its final value to the
            # cycle total only when it actually counts; a step that holds the
            # previous value (rest, other direction) adds nothing.
            out = out.with_columns(
                pl.Series(
                    column,
                    cumulate_per_step(
                        out.get_column(column).to_numpy(),
                        out.get_column(cycle_column).to_numpy(),
                        out.get_column(step_column).to_numpy(),
                    ),
                )
            )
        else:
            raise LoaderError(f"unknown reset granularity {granularity!r} for {column!r}")
        # PER_STEP is the declared, expected conversion and stays silent;
        # it now reaches cellpy.get users, where it would only be noise.
        if granularity is ResetGranularity.PER_TEST and not out.get_column(column).equals(before):
            rebased.append(f"{column} ({granularity})")

    _warn_about_kept(kept)
    _warn_about_restarts(restarts, n_cycles=raw.get_column(cycle_column).n_unique())
    if rebased:
        warnings.warn(
            "cellpy rebased vendor capacity/energy so each cycle starts at 0: "
            + ", ".join(rebased)
            + ". The tester did not reset at those cycle boundaries; 1.x kept "
            "the column as-is, so this looked like doubled capacity (#989).",
            ResetGranularityWarning,
            stacklevel=2,
        )
    return out


def _keep_restarted(frame: pl.DataFrame, column: str, threshold: float) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Keep a counter's value when it restarts once and counts nothing more in the cycle.

    Example: discharge, discharge counter set back to 0, charge. The cycle's
    last row then reads 0 although the cell was discharged. From the restart
    on, the value from just before it is added back. A counter that restarts
    several times in a cycle has more than one possible total (it may be a
    per-step counter, #1290) and is left alone.

    Returns:
        The new frame, and the restarts it corrected (as `_restarts_inside_cycles`).
    """
    cycle_column = default_schema().raw.cycle_num
    restarts = _restarts_inside_cycles(frame, column, threshold)
    if restarts.is_empty():
        return frame, restarts
    row = pl.col("_row")
    single = restarts.group_by("cycle").agg(pl.col("row").first().alias("_restart"), pl.len()).filter(pl.col("len") == 1)
    marked = (
        frame.select(cycle_column, pl.col(column).alias("_value"))
        .with_row_index("_row")
        .join(single.drop("len"), left_on=cycle_column, right_on="cycle", how="left", maintain_order="left")
        .with_columns(
            pl.col("_value").filter(row < pl.col("_restart")).drop_nulls().last().over(cycle_column).alias("_before"),
            pl.col("_value").filter(row >= pl.col("_restart")).max().over(cycle_column).alias("_counted_after"),
        )
        .with_columns(
            (pl.col("_counted_after") <= COUNTS_NOTHING_RTOL * pl.col("_before")).fill_null(False).alias("_keep")
        )
    )
    values = marked.select(
        pl.when(pl.col("_keep") & (row >= pl.col("_restart")))
        .then(pl.col("_value") + pl.col("_before"))
        .otherwise(pl.col("_value"))
        .alias(column)
    ).to_series()
    corrected = marked.filter(pl.col("_keep") & (row == pl.col("_restart"))).get_column("_row")
    return frame.with_columns(values), restarts.filter(pl.col("row").is_in(corrected.implode()))


def _restarts_inside_cycles(frame: pl.DataFrame, column: str, threshold: float) -> pl.DataFrame:
    """The rows where a ``PER_CYCLE`` column restarts inside a cycle.

    A cycle-cumulative counter never falls inside a cycle, so a fall of more
    than ``threshold`` is a restart. Returns the columns ``row``, ``cycle``,
    ``point`` (null without a data point column) and ``counter``.
    """
    schema = default_schema().raw
    cycle = pl.col(schema.cycle_num)
    has_points = schema.datapoint_num in frame.columns
    change = pl.col(column).forward_fill().diff().over(schema.cycle_num)
    return (
        frame.with_row_index("row")
        .filter(change < -threshold)
        .select(
            "row",
            cycle.alias("cycle"),
            (pl.col(schema.datapoint_num) if has_points else pl.lit(None)).cast(pl.Int64).alias("point"),
            pl.lit(column).alias("counter"),
        )
    )


def _list_restarts(restarts: list[pl.DataFrame]) -> tuple[str, int]:
    """The restarts as text (the first ``MAX_LISTED_RESTARTS``), and in how many cycles they are."""
    found = pl.concat(restarts) if restarts else pl.DataFrame()
    if found.is_empty():
        return "", 0
    places = found.group_by("row", "cycle", "point").agg(pl.col("counter")).sort("row")
    listed = [
        f"cycle {cycle}" + ("" if point is None else f" at data point {point}") + f" ({', '.join(counters)})"
        for _, cycle, point, counters in places.head(MAX_LISTED_RESTARTS).iter_rows()
    ]
    if places.height > MAX_LISTED_RESTARTS:
        listed.append(f"and {places.height - MAX_LISTED_RESTARTS} more")
    return "; ".join(listed), places["cycle"].n_unique()


def _warn_about_kept(kept: list[pl.DataFrame]) -> None:
    """One warning for all counters that `_keep_restarted` corrected."""
    listed, n_cycles = _list_restarts(kept)
    if not n_cycles:
        return
    warnings.warn(
        f"cellpy kept the value of capacity or energy counters that the tester set back to 0 inside {n_cycles} "
        f"cycle(s): {listed}. They counted nothing more in the cycle, so its last row, which the summary "
        "reads, would have shown 0.",
        ResetGranularityWarning,
        stacklevel=3,
    )


def _warn_about_restarts(restarts: list[pl.DataFrame], n_cycles: int) -> None:
    """One warning for all counters that restart inside a cycle and count on.

    The summary reads a cycle's last row, so it misses what a counter held
    before the restart. The values are left alone: only the user knows if a
    new round starts there (#1297), and a per-step counter needs another
    loader declaration (#1290).
    """
    listed, n_flagged = _list_restarts(restarts)
    if not n_flagged:
        return
    warnings.warn(
        f"Capacity or energy counters restart inside {n_flagged} of {n_cycles} cycles: "
        + listed
        + ". The summary reads each cycle's last row, so it misses what was counted before the restart. "
        "The raw data is unchanged. If a new round starts there, split the cycle with "
        "c.mod_raw_split_cycle([data_point]), then run c.make_step_table() and c.make_summary(). "
        "The numbers are the raw file's own: in a cell made from several files or tests, the "
        "data points of the later ones are higher in c.data.raw, so check the row before you split. "
        "If the tester restarts the counter at every step, the loader should declare it per step: "
        "please report it with the loader name (#1290).",
        ResetGranularityWarning,
        stacklevel=3,
    )


#: Excel serials count days from 1899-12-30 (the Lotus-1900 epoch Excel uses).
_EXCEL_EPOCH = datetime(1899, 12, 30, tzinfo=dt_timezone.utc)


def _parse_datetime_column(series: pl.Series, kind: str) -> pl.Series:
    """A vendor ``date_time`` column, in whatever form, → a polars ``Datetime``.

    Parsing is per *kind* because the forms are genuinely different and
    ``harmonize()`` cannot sniff them safely: ``"12/11/2020"`` is December to
    Maccor (US) but a serial-looking string elsewhere, and Arbin's ``42587.68``
    is Excel *days*, not epoch seconds. The loader states which it is.
    """
    if kind == "datetime":
        return series

    if kind == "string":
        # pandas.to_datetime, to match the legacy convert_date_time_to_datetime
        # exactly (same US-first interpretation of MM/DD/YYYY, same inference).
        import pandas as pd

        parsed = pd.to_datetime(series.to_pandas(), errors="coerce")
        dates: Any = pl.from_pandas(parsed)
        return dates.cast(pl.Datetime("us"))

    if kind == "epoch_seconds":
        return (series.cast(pl.Float64) * _NS_PER_SECOND).cast(pl.Int64).cast(
            pl.Datetime("ns")
        )

    if kind == "arbin_epoch":
        # Arbin's SQL/h5 exports store the wall-clock instant as an integer of
        # 100 ns ticks since the Unix epoch — the legacy ``from_arbin_to_datetime``
        # splits the last 7 digits off as the fractional second (value = epoch
        # seconds x 1e7). One tick is therefore exactly 100 ns, so ``value * 100``
        # is epoch nanoseconds with no float rounding at all — unlike a
        # ``/ 1e7`` in float64, where 1.6e16-scale integers already exceed the
        # 2**53 exact range and would lose resolution near 2026. The legacy
        # decoder went via ``datetime.fromtimestamp`` (host-local); here the
        # value is treated as the absolute UTC instant Unix time already is,
        # which is what ``epoch_time_utc`` means.
        return (series.cast(pl.Int64) * 100).cast(pl.Datetime("ns"))

    if kind == "excel_serial":
        # Serial days (may be fractional) from the Excel epoch. Done exactly as
        # the legacy ``xldate_as_datetime``: ``datetime(1899,12,30) +
        # timedelta(days=serial)``. Reproduced element-wise rather than
        # vectorised because ``timedelta``'s own microsecond rounding does not
        # match a ``round(serial * ...)`` in float — the two disagree by 1 µs on
        # about half the rows, which is a real parity miss on ``epoch_time_utc``.
        base = datetime(1899, 12, 30)

        def _from_serial(value: float | None):
            if value is None:
                return None
            return base + timedelta(days=float(value))

        return series.cast(pl.Float64).map_elements(
            _from_serial, return_dtype=pl.Datetime("us")
        )

    raise LoaderError(f"unknown datetime_kind {kind!r}")


def _derive_epoch_time_utc(
    raw: pl.DataFrame, declarations: LoaderDeclarations
) -> pl.DataFrame:
    """Parse the ``date_time`` passthrough and derive ``epoch_time_utc``.

    ``epoch_time_utc`` is a **required** native column, but no vendor writes it;
    it is derived from the absolute wall-clock timestamp the file *does* carry.
    A loader declares that column's form with ``datetime_kind``; here it becomes
    a proper polars ``Datetime`` (so the ``date_time`` passthrough kept for the
    one-release window is a real datetime, not a raw string), and a copy is
    placed in ``epoch_time_utc`` for `_convert_timestamps` to turn into
    int64 ns UTC — so the naive-timezone rule lives in one place, not two.
    """
    schema = default_schema().raw
    kind = declarations.datetime_kind
    if kind is None:
        return raw

    # The passthrough keeps the legacy header name for the datetime column.
    from cellpy.parameters.internal_settings import get_headers_normal

    date_time = get_headers_normal().datetime_txt
    if date_time not in raw.columns:
        # Declared but this file did not carry it; nothing to derive from.
        return raw

    parsed = _parse_datetime_column(raw[date_time], kind)
    return raw.with_columns(
        parsed.alias(date_time),
        parsed.alias(schema.epoch_time_utc),
    )


def _convert_timestamps(
    raw: pl.DataFrame, declarations: LoaderDeclarations
) -> pl.DataFrame:
    """Vendor datetimes → ``epoch_time_utc`` as int64 nanoseconds UTC."""
    schema = default_schema().raw
    column = schema.epoch_time_utc
    if column not in raw.columns:
        return raw

    dtype = raw[column].dtype
    if dtype == pl.Int64:
        return raw

    if dtype == pl.Datetime:
        series = raw[column]
        if series.dtype.time_zone is None:  # type: ignore[attr-defined]
            if declarations.timezone is None:
                # Decision (2026-07-21, #560): a naive timestamp is read as
                # **UTC**, not the host's local zone. This matches
                # ``cellpycore.timestamps`` (the canonical-timestamp authority)
                # and keeps the result reproducible wherever analysis runs —
                # interpreting naive time as the *analysis* host's zone would
                # give the same file different absolute times on a lab laptop
                # and a CI runner. Still a warning, because it is an assumption
                # about someone else's data; silence a loader that knows better
                # by declaring ``timezone``.
                logger.warning(
                    "naive timestamps interpreted as UTC; declare a timezone in "
                    "the loader declarations if the cycler's local zone is known"
                )
                series = series.dt.replace_time_zone("UTC")
            else:
                series = series.dt.replace_time_zone(declarations.timezone)
        return raw.with_columns(
            series.dt.convert_time_zone("UTC").dt.epoch("ns").alias(column)
        )

    if dtype in (pl.Float64, pl.Float32):
        # Seconds since the epoch.
        return raw.with_columns(
            (pl.col(column) * _NS_PER_SECOND).cast(pl.Int64).alias(column)
        )

    raise LoaderError(
        f"cannot interpret {column!r} of dtype {dtype} as a timestamp; expected "
        f"a datetime, epoch seconds, or int64 epoch nanoseconds"
    )


#: ``[[D d] HH:]MM:SS[.frac]`` — the elapsed-time spellings vendors use.
_DURATION = re.compile(
    r"^\s*(?:(?P<days>\d+)\s*d\s+)?"
    r"(?:(?P<hours>\d+):)?"
    r"(?P<minutes>\d+):(?P<seconds>\d+(?:\.\d+)?)\s*$"
)


def _duration_to_seconds(value: str | None) -> float | None:
    match = _DURATION.match(str(value)) if value is not None else None
    if match is None:
        return None
    return (
        int(match["days"] or 0) * 86_400
        + int(match["hours"] or 0) * 3_600
        + int(match["minutes"]) * 60
        + float(match["seconds"])
    )


def _convert_durations(
    raw: pl.DataFrame, declarations: LoaderDeclarations
) -> pl.DataFrame:
    """Elapsed-time strings → float seconds.

    Matches the legacy ``pd.to_timedelta(...).dt.total_seconds()`` semantics.
    Only string columns are touched; a vendor that already writes seconds needs
    no declaration and is left alone.
    """
    columns = [
        column
        for column in declarations.duration_columns
        if column in raw.columns and raw[column].dtype == pl.String
    ]
    if not columns:
        return raw

    out = raw.with_columns(
        pl.col(column)
        .map_elements(_duration_to_seconds, return_dtype=pl.Float64)
        .alias(column)
        for column in columns
    )
    for column in columns:
        failed = out[column].null_count() - raw[column].null_count()
        if failed:
            raise LoaderError(
                f"{column!r} is declared as a duration column but {failed} of "
                f"{raw.height} values could not be parsed as an elapsed time "
                f"(examples: {raw[column].head(3).to_list()})"
            )
    return out


def _cast_to_schema(raw: pl.DataFrame) -> pl.DataFrame:
    """Cast every recognised column to its schema dtype.

    Casts are non-strict, because real vendor files carry the occasional junk
    row and the legacy path tolerated it (``pd.to_numeric(errors="coerce")``);
    making those fatal would refuse files 1.x loaded happily.

    But a cast that empties a column **completely** is not a stray value, it is
    the wrong dtype assumption, and that raises. For example:
    neware writes ``Time`` as ``"00:01:00"``, and casting that to the schema's
    Float64 nulled all 9065 rows without a word — the same silent-data-loss
    shape. Partial losses warn, so they are visible without being
    fatal.
    """
    dtype_map = default_schema().raw.dtype_map()
    casts = [
        pl.col(name).cast(dtype, strict=False).alias(name)
        for name, dtype in dtype_map.items()
        if name in raw.columns
    ]
    if not casts:
        return raw

    out = raw.with_columns(casts)

    def _describe(name: str, lost: int) -> str:
        return (
            f"{name} ({lost}/{raw.height} values, {raw[name].dtype} -> "
            f"{dtype_map[name]})"
        )

    emptied, damaged = [], []
    for name in dtype_map:
        if name not in raw.columns:
            continue
        lost = out[name].null_count() - raw[name].null_count()
        if lost <= 0:
            continue
        had_data = raw[name].null_count() < raw.height
        if had_data and out[name].null_count() == raw.height:
            emptied.append(_describe(name, lost))
        else:
            damaged.append(_describe(name, lost))

    if damaged:
        logger.warning(
            "casting to the schema dtypes produced nulls: %s; the affected "
            "values could not be read as the native dtype",
            ", ".join(sorted(damaged)),
        )
    if emptied:
        raise LoaderError(
            f"casting to the schema dtypes emptied column(s) entirely: "
            f"{', '.join(sorted(emptied))}. The vendor column is not what the "
            f"native column expects - declare a conversion (e.g. "
            f"duration_columns) or fix the column_map target."
        )
    return out


def _stamp_identity(raw: pl.DataFrame, *, test_id: int) -> pl.DataFrame:
    """Fill the framework-owned identity columns."""
    schema = default_schema().raw
    additions = []
    if schema.test_id not in raw.columns:
        additions.append(pl.lit(test_id, dtype=pl.Int64).alias(schema.test_id))
    if schema.mask not in raw.columns:
        additions.append(pl.lit(True, dtype=pl.Boolean).alias(schema.mask))
    if schema.datapoint_num not in raw.columns:
        additions.append(
            pl.int_range(0, pl.len(), dtype=pl.Int64).alias(schema.datapoint_num)
        )
    return raw.with_columns(additions) if additions else raw


def harmonize(
    vendor_frame: Any,
    declarations: LoaderDeclarations,
    *,
    test_id: int = 0,
    strict: bool = True,
) -> pl.DataFrame:
    """Normalize a parsed vendor frame into harmonized native raw.

    Args:
        vendor_frame: what the loader's ``parse()`` produced — a polars frame,
            or a pandas frame (converted here, so legacy parsers can be reused
            unchanged during the port).
        declarations: the loader's declarations.
        test_id: identity for the rows of this test.
        strict: run ``validate_raw_frame`` strictly. The two sanctioned
            warn-only escape hatches (``local_instrument`` and friends,
            conventions plan §4) pass ``strict=False``.

    Returns:
        A polars frame in the harmonized-raw schema.

    Raises:
        LoaderError: if the frame cannot be normalized or fails validation.
    """
    if not isinstance(vendor_frame, pl.DataFrame):
        try:
            vendor_frame = pl.from_pandas(vendor_frame)
        except Exception as exc:
            raise LoaderError(
                f"parse() must return a polars or pandas frame, got "
                f"{type(vendor_frame).__name__}"
            ) from exc

    raw = vendor_frame
    for hook in declarations.post_hooks:
        raw = hook(raw)

    # Passthrough columns are renamed alongside the native ones; they simply
    # keep a name the schema does not own (see LoaderDeclarations.passthrough).
    mapping = {
        **declarations.column_map,
        **declarations.aux_map,
        **declarations.passthrough,
    }
    missing = [vendor for vendor in mapping if vendor not in raw.columns]
    if missing:
        logger.debug("declared vendor columns absent from this file: %s", missing)

    # Unknown vendor columns are warn + drop (#560 decision, 2026-07-20):
    # dropping keeps the harmonized frame on-spec, warning keeps it honest.
    # Columns in `declarations.dropped` are known-and-discarded, so they do
    # not warn (e.g. a state flag a post hook has already consumed).
    unrecognised = [
        column
        for column in raw.columns
        if column not in mapping and column not in declarations.dropped
    ]
    if unrecognised:
        logger.warning(
            "dropping vendor column(s) the loader does not recognise: %s "
            "(declare them - or list them in LoaderDeclarations.dropped if "
            "they are deliberate discards - to silence this)",
            unrecognised,
        )

    present = {vendor: native for vendor, native in mapping.items() if vendor in raw.columns}
    raw = raw.select(list(present)).rename(present)

    raw = _derive_epoch_time_utc(raw, declarations)
    raw = _convert_timestamps(raw, declarations)
    raw = _convert_durations(raw, declarations)
    raw = _cast_to_schema(raw)
    raw = normalize_reset_granularity(raw, declarations)
    raw = _stamp_identity(raw, test_id=test_id)

    try:
        validate_raw_frame(raw, default_schema().raw)
    except Exception as exc:
        if strict:
            raise LoaderError(f"harmonized frame failed validation: {exc}") from exc
        logger.warning("harmonized frame failed validation (warn-only): %s", exc)

    return raw


def stamp_provenance(
    test_meta: Any,
    *,
    source: Any,
    source_type: str,
    source_uuid: str | None = None,
) -> Any:
    """Fill the provenance fields a loader is not allowed to fill itself.

    The loader knows what the file *says*; only the framework knows where the
    file came from and when it was read (architecture plan §5.4).
    """
    from pathlib import Path

    path = Path(source)
    for name, value in (
        ("source_kind", "FILE"),
        ("source_type", source_type),
        ("source_uri", str(path)),
        ("source_uuid", source_uuid),
        ("raw_file_names", [path.name]),
        ("loaded_datetime", datetime.now(dt_timezone.utc)),
    ):
        if value is not None and hasattr(test_meta, name):
            setattr(test_meta, name, value)
    return test_meta
