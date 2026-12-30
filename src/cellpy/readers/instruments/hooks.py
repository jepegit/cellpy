"""Reusable vendor post hooks for ``harmonize()``.

Post hooks are the escape valve for quirks no declaration can express. Most are
one vendor's problem, but *state splitting* is not: several testers write one
signed or shared column plus a state flag (``C``/``D``/``R``) and expect the
reader to separate the directions. The legacy path did this with
``post_processors._state_splitter``; this is the same operation for the
two-stage design.

Two differences from the legacy version, both structural rather than semantic:

- **Hooks run before renaming**, so these work on *vendor* column names. A hook
  that synthesises a column gives it a vendor-side name which the declarations
  then map like any other (the Maccor pilot, now
  ``tests/maccor_reference_support.py``, established the pattern).
- **Polars, expression-based**, so the per-cycle Python loop is gone.

The semantics are deliberately a faithful port, quirks included — see
`state_splitter`. Improving them is a separate, release-noted decision;
doing it inside a port is how a refactor silently changes someone's data.
"""

from __future__ import annotations

import logging
import math
from typing import Callable, Sequence

import pandas as pd
import polars as pl

from cellpy.exceptions import LoaderError

logger = logging.getLogger(__name__)

# Clock seconds per elapsed unit: 1 for seconds, 60 for minutes.
_BETWEEN_SECONDS_AND_MINUTES = 8.0
# Clock seconds to compare over; time stamps are rounded to whole seconds.
_CLOCK_WINDOW = 10


def forward_fill(
    *, columns: Sequence[str]
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Carry the last value forward over the nulls that follow it.

    For measurements a tester records only when they change — internal
    resistance is the live case: the Arbin SQL export leaves it null on every
    row between measurements, and the reader fills it forward so each row
    carries the resistance in effect at that point.

    Leading nulls (rows before the first measurement) stay null: a forward fill
    has nothing to carry into them. That matches the legacy path exactly. The
    legacy ``arbin_sql_h5`` loader also runs a "backward fill" step, but that
    step is a copy-paste slip that calls ``ffill`` a second time (a no-op), so
    reproducing only the forward fill is faithful, not a simplification.

    Args:
        columns: the vendor columns to fill. Absent columns are skipped, so a
            declaration can name a column a given file happens not to carry.
    """

    def hook(frame: pl.DataFrame) -> pl.DataFrame:
        present = [column for column in columns if column in frame.columns]
        if not present:
            return frame
        return frame.with_columns(pl.col(column).forward_fill() for column in present)

    hook.__name__ = f"forward_fill{list(columns)}"
    return hook


def backward_fill(
    *, columns: Sequence[str]
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Carry the next value backward over the nulls before it.

    The legacy ``arbin_sql_xlsx`` loader fills internal resistance forward
    *and* backward (a real ``bfill``, unlike ``arbin_sql_h5``), so leading
    rows get the first measurement. Run after `forward_fill`, only those
    leading nulls are left to fill.

    Args:
        columns: the vendor columns to fill. Absent columns are skipped.
    """

    def hook(frame: pl.DataFrame) -> pl.DataFrame:
        present = [column for column in columns if column in frame.columns]
        if not present:
            return frame
        return frame.with_columns(pl.col(column).backward_fill() for column in present)

    hook.__name__ = f"backward_fill{list(columns)}"
    return hook


def drop_last_row_if_worse(
    *, columns: Sequence[str]
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Drop the final row when it is more incomplete than the one before it.

    A port of the legacy ``remove_last_if_bad``, which exists because some
    testers write a partial final row when a run is interrupted. The rule is
    comparative, not absolute: the last row goes only if it has **strictly
    more** missing values than the second-to-last, so a file whose rows are
    uniformly sparse keeps all of them.

    Args:
        columns: the vendor columns to count missing values over. This matters:
            the legacy post-processor ran after ``rename_headers`` **and**
            ``select_columns_to_keep``, so it counted over the columns cellpy
            keeps, not over every column the vendor wrote. Hooks run before
            renaming, so the caller passes the declared vendor columns to get
            the same denominator. Counting over all vendor columns instead
            would let undeclared junk columns decide whether a row survives.

    Note:
        This is the only shipped post-processor that changes the **row count**,
        which is why it is worth being careful about: a row dropped here shifts
        nothing else, but a row dropped *wrongly* silently loses a measurement.
    """

    def _missing(row: tuple) -> int:
        return sum(
            1
            for value in row
            if value is None or (isinstance(value, float) and math.isnan(value))
        )

    def hook(frame: pl.DataFrame) -> pl.DataFrame:
        if frame.height < 2:
            # Legacy indexes iloc[-2]; with fewer than two rows there is
            # nothing to compare against.
            return frame

        present = [column for column in columns if column in frame.columns]
        if not present:
            raise LoaderError(
                f"drop-last-if-worse was given no column it could check; it "
                f"expected some of {sorted(columns)} but the frame has "
                f"{sorted(frame.columns)}"
            )

        tail = frame.select(present).tail(2)
        if _missing(tail.row(1)) > _missing(tail.row(0)):
            logger.debug(
                "dropping the final row: %d missing values against %d in the "
                "row before it",
                _missing(tail.row(1)),
                _missing(tail.row(0)),
            )
            return frame.head(frame.height - 1)
        return frame

    hook.__name__ = "drop_last_row_if_worse"
    return hook


def cycle_number_not_zero(
    *, cycle_column: str
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Shift zero-based vendor cycle numbering to start at 1.

    A port of the legacy ``set_cycle_number_not_zero``, quirk included: the
    shift is applied **only when the minimum cycle number is 0**, so a file
    already starting at 1 is untouched, and a file starting at 2 is *not*
    rebased to 1.

    **Decision: cellpy keeps 1-based cycle numbering.** Whether
    cycles start at 0 or 1 is a user-visible contract — it reaches summary
    indices, plot axes and ``get_cap(cycle=N)`` — so the port reproduces 1.x
    rather than adopting the vendor's numbering. Unlike the frame schemas this
    one *can* be shimmed, so revisiting it in 2.1 stays open.

    Args:
        cycle_column: the **vendor** cycle column (hooks run before renaming).
    """

    def hook(frame: pl.DataFrame) -> pl.DataFrame:
        if cycle_column not in frame.columns:
            raise LoaderError(
                f"cycle-number normalization needs vendor column "
                f"{cycle_column!r}; the parsed frame has {sorted(frame.columns)}"
            )
        if not frame[cycle_column].dtype.is_numeric():
            # Silence here would be the bug: a string column compares unequal
            # to 0, so the shift would simply never happen and every cycle
            # index would be off by one with nothing to show for it.
            raise LoaderError(
                f"cycle column {cycle_column!r} is {frame[cycle_column].dtype}, "
                f"not numeric; cycle-number normalization cannot tell whether "
                f"it starts at zero"
            )
        if frame.height == 0:
            return frame
        if frame[cycle_column].min() != 0:
            return frame
        return frame.with_columns((pl.col(cycle_column) + 1).alias(cycle_column))

    hook.__name__ = f"cycle_number_not_zero[{cycle_column}]"
    return hook


def minutes_to_seconds(*, time_columns: Sequence[str], clock_column: str) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Turn elapsed times that the vendor writes in minutes into seconds.

    Maccor writes ``TestTime`` as a bare number, in the time format chosen at
    export, and the header does not name the unit. The file's own time stamps
    do tell: the hook compares the two, and leaves a file that is already in
    seconds as it is. Without usable time stamps it assumes minutes.

    Args:
        time_columns: the **vendor** elapsed-time columns, the first being the
            test time (hooks run before renaming).
        clock_column: the **vendor** column with time stamps.
    """

    def hook(frame: pl.DataFrame) -> pl.DataFrame:
        missing = [column for column in time_columns if column not in frame.columns]
        if missing:
            raise LoaderError(f"conversion to seconds needs vendor columns {missing}; got {sorted(frame.columns)}")
        # Numbers can be text here: the configured decimal mark need not match the file.
        frame = frame.with_columns(pl.col(time_columns).cast(pl.Float64))
        if clock_column in frame.columns and is_in_seconds(frame[time_columns[0]], frame[clock_column]):
            return frame
        return frame.with_columns(pl.col(time_columns) * 60.0)

    hook.__name__ = f"minutes_to_seconds[{', '.join(time_columns)}]"
    return hook


def is_in_seconds(elapsed: pl.Series, clock: pl.Series) -> bool:
    """Whether ``elapsed`` runs as fast as ``clock`` counted in seconds.

    The two are compared over windows of some seconds, as rows can be closer
    than the whole seconds of the clock. The median over the windows is used,
    so that a pause in the test, where only the clock runs, does not count.
    """
    times = pd.DataFrame(
        {
            "clock": pd.to_datetime(clock.to_pandas(), errors="coerce"),
            "elapsed": elapsed.cast(pl.Float64).to_pandas(),
        }
    ).dropna()
    if times.empty:
        return False
    times["clock"] = (times["clock"] - times["clock"].iloc[0]).dt.total_seconds()
    window = times["clock"] // _CLOCK_WINDOW
    # The last row closes the last window, which is all there is in a short file.
    ends = times[(window != window.shift()) | (times.index == times.index[-1])].diff()
    usable = ends[(ends["clock"] >= 2) & (ends["elapsed"] > 0)]
    if usable.empty:
        return False
    return (usable["clock"] / usable["elapsed"]).median() < _BETWEEN_SECONDS_AND_MINUTES


def state_splitter(
    *,
    base_column: str,
    state_column: str,
    cycle_column: str,
    datapoint_column: str,
    charge_keys: Sequence[str],
    discharge_keys: Sequence[str],
    charge_output: str,
    discharge_output: str,
    n_charge: float = 1.0,
    n_discharge: float = 1.0,
    propagate: bool = True,
) -> Callable[[pl.DataFrame], pl.DataFrame]:
    """Build a hook that splits one column by the vendor's state flag.

    Args:
        base_column: the vendor column holding both directions.
        state_column: the vendor column holding the state flag.
        cycle_column: vendor cycle column — propagation is per cycle.
        datapoint_column: vendor datapoint column, used to order within a cycle.
        charge_keys/discharge_keys: state values meaning each direction.
        charge_output/discharge_output: names for the results. **Passing the
            same name for both** produces one combined column (what
            ``split_current`` does: charge positive, discharge negated).
        n_charge/n_discharge: sign applied to each direction.
        propagate: hold each direction's final value for the remainder of the
            cycle. See the note on its exact meaning below.

    Returns:
        A callable suitable for ``LoaderDeclarations.post_hooks``.

    **On ``propagate``.** It is *not* a forward fill, though it looks like one.
    The legacy rule is: a direction's rows carry their own value; rows after
    that direction's **last** row in the cycle carry its final value; everything
    else is zero. A rest *between* two charge rows therefore reads 0, not the
    preceding charge value — which a forward fill would give. That is arguably
    wrong physically, but it is what 1.x produced, and the port's job is to not
    change numbers. Reproduced exactly, and pinned by a test.
    """
    if not charge_keys and not discharge_keys:
        raise LoaderError(
            "state_splitter needs at least one of charge_keys/discharge_keys"
        )

    combined = charge_output == discharge_output

    def _directional(keys: Sequence[str], sign: float) -> pl.Expr:
        """Value on this direction's rows, null elsewhere."""
        return (
            pl.when(pl.col(state_column).is_in(list(keys)))
            .then(pl.col(base_column).cast(pl.Float64, strict=False) * sign)
            .otherwise(None)
        )

    def _resolved(keys: Sequence[str], sign: float) -> pl.Expr:
        own = _directional(keys, sign)
        if not propagate:
            return own.fill_null(0.0)
        # The direction's final value in this cycle, and the datapoint it sat
        # on. `forward_fill().last()` is the last non-null, i.e. the final
        # value the direction reached; null when the direction never occurs.
        last_value = own.forward_fill().last().over(cycle_column)
        last_datapoint = (
            pl.when(pl.col(state_column).is_in(list(keys)))
            .then(pl.col(datapoint_column))
            .otherwise(None)
            .max()
            .over(cycle_column)
        )
        return (
            pl.when(pl.col(state_column).is_in(list(keys)))
            .then(own)
            .when(pl.col(datapoint_column) > last_datapoint)
            .then(last_value)
            .otherwise(0.0)
            .fill_null(0.0)
        )

    def hook(frame: pl.DataFrame) -> pl.DataFrame:
        required = {base_column, state_column, cycle_column, datapoint_column}
        missing = sorted(required - set(frame.columns))
        if missing:
            raise LoaderError(
                f"state splitting needs vendor column(s) {missing}, which the "
                f"parsed frame does not have; it has {sorted(frame.columns)}"
            )

        if combined:
            # One output: charge positive, discharge negated, rest zero.
            expression = (
                pl.when(pl.col(state_column).is_in(list(charge_keys)))
                .then(pl.col(base_column).cast(pl.Float64, strict=False) * n_charge)
                .when(pl.col(state_column).is_in(list(discharge_keys)))
                .then(pl.col(base_column).cast(pl.Float64, strict=False) * n_discharge)
                .otherwise(0.0)
                .fill_null(0.0)
                .alias(charge_output)
            )
            return frame.with_columns(expression)

        return frame.with_columns(
            _resolved(charge_keys, n_charge).alias(charge_output),
            _resolved(discharge_keys, n_discharge).alias(discharge_output),
        )

    hook.__name__ = f"state_splitter[{base_column}]"
    return hook
