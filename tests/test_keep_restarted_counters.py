"""A counter that restarts once inside a cycle and counts nothing more keeps its value."""

import warnings

import polars as pl
import pytest
from cellpycore.config import default_schema
from cellpycore.units import CellpyUnits

from cellpy.readers.instruments.declarations import LoaderDeclarations
from cellpy.readers.instruments.harmonize import (
    ResetGranularityWarning,
    ResetState,
    normalize_reset_granularity,
)

SCHEMA = default_schema().raw
DISCHARGE = SCHEMA.cumulative_discharge_capacity


def _frame(cycles, values):
    return pl.DataFrame(
        {
            SCHEMA.datapoint_num: range(1, len(values) + 1),
            SCHEMA.cycle_num: cycles,
            DISCHARGE: pl.Series(values, dtype=pl.Float64),
        }
    )


def _normalize(frame, **declared):
    """The discharge counter afterwards, and the warnings."""
    declarations = LoaderDeclarations(column_map={}, raw_units=CellpyUnits(), **declared)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        out = normalize_reset_granularity(frame, declarations)
    messages = [str(w.message) for w in caught if issubclass(w.category, ResetGranularityWarning)]
    return out[DISCHARGE].to_list(), messages


@pytest.mark.essential
@pytest.mark.parametrize("after", [0.0, 1e-13, None], ids=["zero", "noise", "zero_then_missing"])
def test_counter_that_counts_nothing_more_keeps_its_value(after):
    values = [0, 2, 3, 0, after, after] * 2
    out, messages = _normalize(_frame([1] * 6 + [2] * 6, values))
    kept = None if after is None else pytest.approx(3)
    assert out == [0, 2, 3, 3, kept, kept] * 2
    assert len(messages) == 1
    assert "kept the value" in messages[0]
    assert "inside 2 cycle(s): cycle 1 at data point 4 (" in messages[0]


@pytest.mark.essential
def test_counter_that_counts_on_is_left_alone():
    values = [0, 2, 3, 0, 1, 2]
    out, messages = _normalize(_frame([1] * 6, values))
    assert out == values
    assert len(messages) == 1
    assert "restart inside 1 of 1 cycles: cycle 1 at data point 4 (" in messages[0]


@pytest.mark.essential
def test_counter_that_restarts_twice_is_left_alone():
    """It may be a per-step counter (#1290), so its total is not known."""
    values = [0, 3, 0, 1, 2, 0, 0]
    out, messages = _normalize(_frame([1] * 7, values))
    assert out == values
    assert len(messages) == 1
    assert "restart inside" in messages[0]


def test_a_loader_can_switch_it_off():
    values = [0, 2, 3, 0, 0]
    out, messages = _normalize(_frame([1] * 5, values), keep_restarted_counters=False)
    assert out == values
    assert "restart inside" in messages[0]


# cycle 1 ends at 3; the tester sets the counter back to 0 first inside cycle 2
CARRIED_OVER = {
    "counts_after": ([3, 3, 0, 1, 2], [0, 0, 0, 1, 2]),
    "counts_nothing": ([3, 3, 0, 0, 0], [0, 0, 0, 0, 0]),
    "counts_before": ([3, 4, 5, 0, 0], [0, 1, 2, 2, 2]),
}


@pytest.mark.essential
@pytest.mark.parametrize("values, expected", CARRIED_OVER.values(), ids=CARRIED_OVER)
def test_counter_carried_into_the_cycle_and_reset_later(values, expected):
    out, _ = _normalize(_frame([1] * 3 + [2] * 5, [0, 2, 3] + values))
    assert out == [0, 2, 3] + expected


def test_a_large_carried_value_does_not_hide_a_restart():
    """The counter ran for 100 cycles of 3 before the tester set it back to 0."""
    values = [300, 303, 0, 0, 0, 3, 0, 1]
    out, messages = _normalize(_frame([1] * 4 + [2] * 4, values))
    assert out == [0, 3, 3, 3, 0, 3, 0, 1]
    assert "kept the value" in messages[0] and "data point 3 (" in messages[0]
    assert any("restart inside 1 of 2 cycles: cycle 2 at data point 7 (" in m for m in messages)


@pytest.mark.parametrize("rows", range(1, 8))
def test_chunks_give_the_same_as_the_whole_file(rows):
    frame = _frame([1] * 3 + [2] * 5, [0, 2, 3] + CARRIED_OVER["counts_after"][0])
    whole, _ = _normalize(frame, keep_restarted_counters=False)
    state = ResetState(scales={DISCHARGE: 3.0})
    chunked = []
    for start in range(0, len(frame), rows):
        chunked += _normalize(frame[start : start + rows], reset_state=state, keep_restarted_counters=False)[0]
    assert chunked == whole == [0, 2, 3, 0, 0, 0, 1, 2]
