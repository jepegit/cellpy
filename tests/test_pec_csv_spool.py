"""The polars spool behind chunked ``pec_csv`` reads (#1314).

Oracle: the pandas chunk reader and the whole-file read. The spool must give
the same harmonized chunks as the pandas reader, fall back to it for files
it cannot read the same way, and leave a local export where it is.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import polars as pl
import pytest

import cellpy
from cellpy.internals.otherpath import OtherPath
from cellpy.readers import cellreader
from cellpy.readers.instruments.pec_csv import ChunkedRead
from cellpy.readers.instruments.pec_csv_spool import SpooledRead
from cellpy.readers.streaming import build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_CSV = DATA / "pec.csv"
KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


def _chunks(reader, path, **kwargs):
    cell = cellpy.get(path, chunked=reader, **KWARGS, **kwargs)
    frames = [pl.from_pandas(cell.data.raw)]
    while (frame := reader.next_frame()) is not None:
        frames.append(frame)
    return cell, frames


def _with_lines(tmp_path, transform) -> Path:
    lines = PEC_CSV.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))
    out = tmp_path / "edited.csv"
    out.write_text("".join(transform(lines[: start + 1], lines[start + 1 :])), encoding="utf-8")
    return out


def _same_builds(tmp_path, path, chunk_rows=1000, **kwargs):
    whole = build_cellpy_file([path], tmp_path / "whole.cellpy", **KWARGS, **kwargs)
    chunked = build_cellpy_file([path], tmp_path / "chunked.cellpy", chunk_rows=chunk_rows, **KWARGS, **kwargs)
    whole, chunked = cellpy.get(whole, testing=True), cellpy.get(chunked, testing=True)
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(chunked.data, name), getattr(whole.data, name), obj=name)
    return chunked


@pytest.mark.parametrize("passthrough", [None, []])
def test_spool_chunks_equal_pandas_chunks(passthrough):
    kwargs = {} if passthrough is None else {"passthrough_columns": passthrough}
    pandas_cell, pandas_frames = _chunks(ChunkedRead(1000), PEC_CSV, **kwargs)
    reader = SpooledRead(1000)
    spool_cell, spool_frames = _chunks(reader, PEC_CSV, **kwargs)
    assert reader.spool is not None
    assert len(spool_frames) == len(pandas_frames) > 2
    for spool_frame, pandas_frame in zip(spool_frames, pandas_frames):
        assert spool_frame.schema == pandas_frame.schema
        assert spool_frame.equals(pandas_frame)
    assert spool_cell.data.custom_info == pandas_cell.data.custom_info


def test_spool_removes_its_folder():
    reader = SpooledRead(1000)
    _chunks(reader, PEC_CSV)
    assert reader._workdir is None
    assert not reader.spool.path.exists()


def test_blank_lines_fall_back_to_pandas(tmp_path):
    path = _with_lines(tmp_path, lambda head, rows: head + rows[:5000] + ["\n"] + rows[5000:] + ["\n"])
    reader = SpooledRead(1000)
    _chunks(reader, path)
    assert reader.spool is None
    _same_builds(tmp_path, path)


def test_duplicate_and_unnamed_headers_match_whole_file(tmp_path):
    def transform(head, rows):
        header = head[-1].rstrip("\r\n").split(",")
        header[-1] = "Aux"
        header[-2] = "Aux"
        header[-3] = ""
        return head[:-1] + [",".join(header) + "\n"] + rows

    chunked = _same_builds(tmp_path, _with_lines(tmp_path, transform))
    assert {"aux", "aux.1"} <= set(chunked.data.raw.columns)


def test_local_export_is_read_in_place(tmp_path, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise AssertionError("copied a local file")

    monkeypatch.setattr(OtherPath, "copy", refuse)
    build_cellpy_file([PEC_CSV], tmp_path / "cell.cellpy", chunk_rows=1000, **KWARGS)


def test_folds_hold_only_the_last_cycle_until_the_last_chunk(tmp_path, monkeypatch):
    """Finished cycles are set aside while chunks fold, so a fold does not cost
    more the further into the file it is; the last fold sees all of them."""
    from benchmarks.synthetic_pec import write_synthetic_pec

    [path] = write_synthetic_pec(tmp_path / "pec.csv", copies=4)
    held = []
    fold = cellreader.CellpyCell._fold_continuation_raw

    def spy(self, new_raw, find_ir=True):
        held.append((len(self.data.steps), self.data.steps["cycle_num"].nunique()))
        return fold(self, new_raw, find_ir=find_ir)

    monkeypatch.setattr(cellreader.CellpyCell, "_fold_continuation_raw", spy)
    chunked = _same_builds(tmp_path, path, chunk_rows=2000, passthrough_columns=[])
    assert len(held) > 5
    assert all(cycles == 1 for _, cycles in held[:-1])
    assert held[-1][1] == chunked.data.steps["cycle_num"].nunique() - 1
