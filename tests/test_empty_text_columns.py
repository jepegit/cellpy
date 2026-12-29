"""New rows can fill a raw column that is empty in the cell (#1467).

``cell_id`` has no value in the first PEC file and text in the second one. An
empty column reads as numbers (NaN), so the text did not fit in it.
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import polars as pl
import pytest

import cellpy
from cellpy.readers import raw_loading
from cellpy.readers.streaming import append_to_cellpy_file, build_cellpy_file
from tests.incremental_support import NEWARE_KWARGS, NEWARE_UIO, truncate_text_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
WITHOUT_TEXT = DATA / "pec.csv"
WITH_TEXT = DATA / "pec_multiple_tests" / "Test25205.csv"
FILES = [WITHOUT_TEXT, WITH_TEXT]
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)
MID_CYCLE_3 = 6000  # rows; well inside the third of four cycles


@pytest.fixture(scope="module")
def expected():
    """``cell_id`` as `cellpy.get` of both files gives it."""
    return cellpy.get(FILES, **PEC_KWARGS).data.raw["cell_id"]


def _assert_same_values(column, expected):
    assert column.isna().tolist() == expected.isna().tolist()
    assert column.dropna().tolist() == expected.dropna().tolist()


def test_append_raw_fills_an_empty_column(expected):
    cell = cellpy.get(WITHOUT_TEXT, **PEC_KWARGS)

    cell.append_raw(WITH_TEXT)

    _assert_same_values(cell.data.raw["cell_id"], expected)


@pytest.mark.parametrize("chunk_rows", [None, 200])
@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_streaming_build_fills_an_empty_column(tmp_path, expected, mode, chunk_rows):
    path = build_cellpy_file(FILES, tmp_path / "built.cellpy", mode=mode, chunk_rows=chunk_rows, **PEC_KWARGS)

    _assert_same_values(cellpy.get(path, testing=True).data.raw["cell_id"], expected)


@pytest.mark.parametrize("chunk_rows", [None, 200])
def test_streaming_append_fills_an_empty_column(tmp_path, expected, chunk_rows):
    path = build_cellpy_file(FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)

    append_to_cellpy_file(path, FILES, chunk_rows=chunk_rows)

    _assert_same_values(cellpy.get(path, testing=True).data.raw["cell_id"], expected)


@pytest.mark.parametrize("before, after", [(float("nan"), "text"), (1, 1.5)])
def test_update_does_not_force_new_values_into_the_old_type(tmp_path, monkeypatch, before, after):
    """1.5 was cut to 1 when the column held whole numbers until then."""
    live_file = truncate_text_file(NEWARE_UIO, tmp_path / "live.csv", MID_CYCLE_3)
    cell = cellpy.get(live_file, testing=True, **NEWARE_KWARGS)
    cell.data.raw["extra"] = before
    loader = raw_loading.ensure_loader(cell) or cell.loader_class.loader
    load_since = loader.load_since

    def with_extra_column(*args, **kwargs):
        chunk = load_since(*args, **kwargs)
        return dataclasses.replace(chunk, new_raw=chunk.new_raw.with_columns(pl.lit(after).alias("extra")))

    monkeypatch.setattr(loader, "load_since", with_extra_column)
    shutil.copyfile(NEWARE_UIO, live_file)

    cell.update()

    assert cell._load_marker is not None  # went through the incremental path
    assert cell.data.raw["extra"].iloc[-1] == after
