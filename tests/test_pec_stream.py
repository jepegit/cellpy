"""The ``stream`` chunk engine (#1321): what it does differently from the spool engine.

Oracle: the ``polars`` (spool) engine, which types every column from the
whole file before the first chunk. The stream engine guesses dtypes from the
first rows; these tests cover the cases where the guess must be corrected
(an integer column is only known to be one at the end of the file) or given
up (text after rows of numbers: the build starts again with the spool
engine).
"""

from __future__ import annotations

from pathlib import Path

import pytest

import cellpy
import cellpy.config as config
from benchmarks.engine_equivalence import compare_cellpy_files
from cellpy.readers import streaming
from cellpy.readers.instruments import pec_csv_stream
from cellpy.readers.streaming import build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_CSV = DATA / "pec.csv"
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


def _with_column(src: Path, dst: Path, column: str, value) -> Path:
    """``src`` with ``column`` of data row ``i`` set to ``value(i)``."""
    lines = src.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))
    header = lines[start].rstrip("\r\n").split(",")
    index = header.index(column)
    rows = []
    for i, line in enumerate(lines[start + 1 :]):
        cells = line.rstrip("\r\n").split(",")
        cells[index] = value(i)
        rows.append(",".join(cells) + "\n")
    dst.write_text("".join(lines[: start + 1] + rows), encoding="utf-8")
    return dst


def _build(files, out: Path, engine: str, monkeypatch, **kwargs) -> Path:
    monkeypatch.setattr(config.reader, "chunk_engine", engine, raising=False)
    return build_cellpy_file(files, out, chunk_rows=1000, **PEC_KWARGS, **kwargs)


def _same_as_spool(files, tmp_path, monkeypatch, **kwargs):
    spool = _build(files, tmp_path / "spool.cellpy", "polars", monkeypatch, **kwargs)
    stream = _build(files, tmp_path / "stream.cellpy", "stream", monkeypatch, **kwargs)
    reports = compare_cellpy_files(spool, stream)
    assert all(r.ok for r in reports), [r.problems for r in reports if not r.ok]
    return stream


@pytest.fixture
def small_sample(monkeypatch):
    """Guess dtypes from 200 rows, so a test file has rows after the sample."""
    monkeypatch.setattr(pec_csv_stream, "SAMPLE_ROWS", 200)


@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_stream_engine_builds_the_spool_engines_file(tmp_path, monkeypatch, mode):
    files = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
    _same_as_spool(files, tmp_path, monkeypatch, mode=mode)


def test_integer_column_found_at_the_end_is_int64(tmp_path, monkeypatch, small_sample):
    """All integers: pandas reads int64; the stream engine reads floats, then casts."""
    odd = _with_column(PEC_CSV, tmp_path / "ints.csv", "ReasonCode", lambda i: str(i % 7))
    out = _same_as_spool([odd], tmp_path, monkeypatch)
    assert cellpy.get(out, testing=True).data.raw["reasoncode"].dtype == "int64"


def test_integers_then_decimals_is_float(tmp_path, monkeypatch, small_sample):
    """Integers in the sample, decimals later: float64, as pandas reads it."""
    odd = _with_column(PEC_CSV, tmp_path / "late.csv", "ReasonCode", lambda i: str(i) if i < 3000 else f"{i}.5")
    out = _same_as_spool([odd], tmp_path, monkeypatch)
    assert cellpy.get(out, testing=True).data.raw["reasoncode"].dtype == "float64"


def test_integer_file_then_decimal_file_is_float(tmp_path, monkeypatch, small_sample):
    """A column of integers in one file and decimals in the next has the common type (float)."""
    first = _with_column(PEC_CSV, tmp_path / "a.csv", "ReasonCode", lambda i: str(i % 7))
    second = _with_column(PEC_CSV, tmp_path / "b.csv", "ReasonCode", lambda i: f"{i}.25")
    out = _same_as_spool([first, second], tmp_path, monkeypatch)
    raw = cellpy.get(out, testing=True).data.raw
    assert raw["reasoncode"].dtype == "float64"
    assert raw["reasoncode"].iloc[-1] % 1 == 0.25


def test_text_after_numbers_falls_back_to_the_spool_engine(tmp_path, monkeypatch, small_sample):
    odd = _with_column(PEC_CSV, tmp_path / "text.csv", "ReasonCode", lambda i: str(i) if i < 3000 else "pause")
    engines = []
    build_once = streaming._build_once

    def spy(*args, **kwargs):
        engines.append(config.reader.chunk_engine)
        return build_once(*args, **kwargs)

    monkeypatch.setattr(streaming, "_build_once", spy)
    out = _same_as_spool([odd], tmp_path, monkeypatch)
    assert engines == ["polars", "stream", "polars"]  # the spool build, then stream gives up
    assert config.reader.chunk_engine == "stream"  # restored after the fallback
    assert cellpy.get(out, testing=True).data.raw["reasoncode"].iloc[-1] == "pause"


@pytest.mark.parametrize("workers", [1, 2])
def test_campaign_reads_in_threads_give_the_same_file(tmp_path, monkeypatch, workers):
    """Files read biggest first, and in threads, are merged in file order (#1321)."""
    files = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
    reference = tmp_path / "reference.cellpy"
    build_cellpy_file(files, reference, mode="campaign", chunk_rows=500, **PEC_KWARGS)  # default engine
    monkeypatch.setattr(config.reader, "chunk_engine", "stream")
    monkeypatch.setattr(config.reader, "build_read_workers", workers)
    monkeypatch.setattr(streaming, "MERGE_BATCH", 2)
    out = tmp_path / "threads.cellpy"
    build_cellpy_file(files, out, mode="campaign", chunk_rows=500, **PEC_KWARGS)
    reports = compare_cellpy_files(reference, out)
    assert all(r.ok for r in reports), [r.problems for r in reports if not r.ok]
