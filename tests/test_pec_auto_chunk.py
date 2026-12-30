"""Big ``pec_csv`` exports are read in chunks without asking (#1314).

``config.reader.auto_chunk_mib`` switches ``chunk_rows`` on for a file at
least that big. The oracle is the same call with it off: the frames must not
change, and a file a chunked read refuses is read whole, with a warning.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import cellpy
import cellpy.config as config
from cellpy.readers import streaming
from cellpy.readers.streaming import append_to_cellpy_file, auto_chunk_rows, build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_CSV = DATA / "pec.csv"  # 2.7 MiB
PEC_FILES = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


@pytest.fixture
def chunk_reads(monkeypatch):
    """Turn auto-chunking on for files over 0.1 MiB and record each chunked read."""
    monkeypatch.setattr(config.reader, "auto_chunk_mib", 0.1, raising=False)
    monkeypatch.setattr(config.reader, "auto_chunk_rows", 1000, raising=False)
    calls = []
    chunked_read = streaming._chunked_read

    def spy(chunk_rows, instrument):
        calls.append(chunk_rows)
        return chunked_read(chunk_rows, instrument)

    monkeypatch.setattr(streaming, "_chunked_read", spy)
    return calls


def _whole(monkeypatch, fn):
    with monkeypatch.context() as m:
        m.setattr(config.reader, "auto_chunk_mib", None, raising=False)
        return fn()


def _assert_same_frames(left, right):
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(left.data, name), getattr(right.data, name), obj=name)


def test_get_reads_a_big_export_in_chunks(chunk_reads, monkeypatch):
    chunked = cellpy.get(PEC_CSV, **KWARGS)
    assert chunk_reads and set(chunk_reads) == {1000}
    whole = _whole(monkeypatch, lambda: cellpy.get(PEC_CSV, **KWARGS))
    _assert_same_frames(chunked, whole)


def test_build_reads_big_exports_in_chunks(chunk_reads, monkeypatch, tmp_path):
    chunked = build_cellpy_file(PEC_FILES, tmp_path / "chunked.cellpy", **KWARGS)
    assert chunk_reads
    whole = _whole(monkeypatch, lambda: build_cellpy_file(PEC_FILES, tmp_path / "whole.cellpy", **KWARGS))
    _assert_same_frames(cellpy.get(chunked, testing=True), cellpy.get(whole, testing=True))


def test_append_reads_big_exports_in_chunks(chunk_reads, monkeypatch, tmp_path):
    def build_and_append(name):
        path = build_cellpy_file(PEC_FILES[:1], tmp_path / name, **KWARGS)
        append_to_cellpy_file(path, PEC_FILES)
        return cellpy.get(path, testing=True)

    whole = _whole(monkeypatch, lambda: build_and_append("whole.cellpy"))
    chunk_reads.clear()
    chunked = build_and_append("chunked.cellpy")
    assert len(chunk_reads) == 2  # the two appended files (the first, 5 kB, is under the threshold)
    _assert_same_frames(chunked, whole)


def test_a_refused_file_is_read_whole(chunk_reads, monkeypatch, tmp_path):
    lines = PEC_CSV.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,")) + 1
    noisy = tmp_path / "noisy.csv"
    noisy.write_text("".join(lines[: start + 4000] + [",,,,\n"] * 3 + lines[start + 4000 :]), encoding="utf-8")
    with pytest.warns(UserWarning, match="reading it whole") as caught:
        got = cellpy.get(noisy, **KWARGS)
    assert __file__ in [entry.filename for entry in caught if "reading it whole" in str(entry.message)]
    whole = _whole(monkeypatch, lambda: cellpy.get(noisy, **KWARGS))
    _assert_same_frames(got, whole)
    with pytest.warns(UserWarning, match="reading it whole"):
        built = build_cellpy_file([noisy], tmp_path / "noisy.cellpy", **KWARGS)
    assert len(cellpy.get(built, testing=True).data.summary) == len(whole.data.summary)


@pytest.mark.parametrize(
    "instrument, kwargs",
    [
        ("pec_csv", dict(step_kwargs={"usteps": True})),
        ("pec_csv", dict(summary_kwargs={"use_cellpy_stat_file": False})),
        ("pec_csv", dict(cycle_opening="charge")),
        ("neware_txt", {}),
    ],
)
def test_no_auto_chunks_where_a_chunked_read_cannot_go(chunk_reads, instrument, kwargs):
    assert auto_chunk_rows([PEC_CSV], instrument, kwargs) is None


def test_small_files_and_switched_off_are_read_whole(monkeypatch):
    monkeypatch.setattr(config.reader, "auto_chunk_mib", 256.0, raising=False)
    assert auto_chunk_rows([PEC_CSV], "pec_csv", {}) is None
    monkeypatch.setattr(config.reader, "auto_chunk_mib", None, raising=False)
    assert auto_chunk_rows([PEC_CSV], "pec_csv", {}) is None
    monkeypatch.setattr(config.reader, "auto_chunk_mib", 1.0, raising=False)
    assert auto_chunk_rows([PEC_CSV], "pec_csv", {}) == config.reader.auto_chunk_rows
