"""Maccor model "two" writes its times in minutes; cellpy's raw data has seconds."""

import pandas as pd
import polars as pl
import pytest

import cellpy
from cellpy.readers.instruments import maccor_txt
from cellpy.readers.instruments.contract import LoadMarker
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


@pytest.mark.parametrize("seconds_between_rows", [0.1, 1.0, 7.0, 60.0])
@pytest.mark.parametrize("unit_in_seconds", [1.0, 60.0])
def test_unit_is_found_for_any_logging_rate(seconds_between_rows, unit_in_seconds):
    seconds = pd.Series(range(400)) * seconds_between_rows
    clock = pd.Timestamp("2021-01-01 13:00") + pd.to_timedelta(seconds, unit="s")
    out = HOOK(_frame((seconds / unit_in_seconds).tolist(), clock.dt.strftime("%m/%d/%Y %I:%M:%S %p").tolist()))
    assert out["TestTime"].to_list() == pytest.approx(seconds.tolist())


@pytest.mark.parametrize("in_seconds", [False, True])
def test_new_rows_get_the_unit_of_the_whole_file(tmp_path, in_seconds):
    """The last row alone cannot tell the unit."""
    lines = open(fdv.mcc_file_path2, encoding="latin-1", newline="").read().splitlines(keepends=True)
    if in_seconds:
        header = next(i for i, line in enumerate(lines) if "TestTime" in line)
        columns = [name.strip() for name in lines[header].split("\t")]
        for i, line in enumerate(lines[header + 1 :], header + 1):
            cells = line.split("\t")
            if len(cells) < len(columns):
                continue
            for name in ("TestTime", "StepTime"):
                column = columns.index(name)
                cells[column] = str(float(cells[column].replace(",", "")) * 60)
            lines[i] = "\t".join(cells)
    path = tmp_path / "maccor.txt"
    path.write_text("".join(lines), encoding="latin-1", newline="")

    loader = maccor_txt.LOADER(instrument_config={"model": "two"})
    full = loader.load_since(path).new_raw
    tail = loader.load_since(path, LoadMarker(row_count=full.height - 1)).new_raw

    assert full["test_time"][-1] == pytest.approx(228591, abs=60)
    assert tail["test_time"].to_list() == pytest.approx(full["test_time"].to_list()[-1:])


def test_new_rows_of_a_file_without_time_stamps_are_in_minutes(tmp_path):
    text = open(fdv.mcc_file_path2, encoding="latin-1", newline="").read()
    path = tmp_path / "maccor.txt"
    path.write_text(text.replace("DPT Time", "Something"), encoding="latin-1", newline="")

    loader = maccor_txt.LOADER(instrument_config={"model": "two"})
    full = loader.load_since(path).new_raw
    tail = loader.load_since(path, LoadMarker(row_count=full.height - 1)).new_raw
    assert tail["test_time"].to_list() == pytest.approx(full["test_time"].to_list()[-1:])
    assert full["test_time"][-1] == pytest.approx(228591, abs=60)
