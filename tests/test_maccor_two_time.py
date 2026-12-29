"""Maccor model "two" writes its times in minutes; cellpy's raw data has seconds."""

import polars as pl
import pytest

import cellpy
from cellpy.readers.instruments.hooks import minutes_to_seconds

from . import fdv


@pytest.mark.essential
def test_times_follow_the_time_stamps_in_the_file():
    raw = cellpy.get(fdv.mcc_file_path2, instrument="maccor_txt", model="two").data.raw
    clock = (raw["date_time"].iloc[-1] - raw["date_time"].iloc[0]).total_seconds()

    assert raw["test_time"].iloc[-1] - raw["test_time"].iloc[0] == pytest.approx(clock, abs=2)
    # The first step has a row each minute.
    assert raw["step_time"].iloc[:3].tolist() == [0, 60, 120]


HOOK = minutes_to_seconds(time_columns=("TestTime", "StepTime"), clock_column="DPT Time")


def _frame(times, clock):
    return pl.DataFrame({"TestTime": times, "StepTime": times, "DPT Time": clock})


@pytest.mark.parametrize(
    "times, clock, expected",
    [
        ([0.0, 1.0, 2.0], ["1/1/2021 1:00:00 PM", "1/1/2021 1:01:00 PM", "1/1/2021 1:02:00 PM"], [0, 60, 120]),
        # Already seconds, with an hour's pause before the last row
        (
            [0.0, 10.0, 20.0, 30.0],
            ["1/1/2021 1:00:00 PM", "1/1/2021 1:00:10 PM", "1/1/2021 1:00:20 PM", "1/1/2021 2:00:30 PM"],
            [0, 10, 20, 30],
        ),
        # The clock does not move: assume minutes
        ([0.0, 0.01], ["1/1/2021 1:00:00 PM"] * 2, [0, 0.6]),
    ],
)
def test_unit_is_read_from_the_clock(times, clock, expected):
    out = HOOK(_frame(times, clock))
    assert out["TestTime"].to_list() == pytest.approx(expected)
    assert out["StepTime"].to_list() == pytest.approx(expected)
