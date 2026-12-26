"""Chunked ``pec_csv`` reads for big exports (``chunk_rows``).

Oracle: the same build without ``chunk_rows``. A chunked build reads each
export ``chunk_rows`` rows at a time and folds the chunks in like continuation
files, so its frames, file records and metadata must equal the whole-file
build's. The chunk sizes here are tiny, so every file is read in many pieces
cut mid-step and mid-cycle; the fold joins the steps up again from per-step
statistics (mean and std within float rounding, the rest exactly).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import cellpy
import cellpy.config as config
from benchmarks.synthetic_pec import write_synthetic_pec
from cellpy.exceptions import LoaderError
from cellpy.readers import streaming
from cellpy.readers.instruments import pec_csv
from cellpy.readers.instruments.pec_csv import ChunkedRead
from cellpy.readers.instruments.pec_csv_spool import SpooledRead
from cellpy.readers.instruments.pec_csv_stream import StreamRead
from cellpy.readers.streaming import append_to_cellpy_file, build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_CSV = DATA / "pec.csv"
PEC_FILES = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


@pytest.fixture(autouse=True, params=["polars", "stream", "pandas"])
def chunk_engine(request, monkeypatch):
    """Every test runs with both chunk readers (``config.reader.chunk_engine``)."""
    monkeypatch.setattr(config.reader, "chunk_engine", request.param, raising=False)
    return request.param


def _pec_table(src: Path):
    """``src``'s preamble lines and its table lines (header row first)."""
    lines = src.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))
    return lines[:start], lines[start:]


def _rewritten(src: Path, dst: Path, column: str, value) -> Path:
    """``src`` with ``column`` of data row ``i`` set to ``value(i, old)``."""
    preamble, table = _pec_table(src)
    index = table[0].rstrip("\r\n").split(",").index(column)
    rows = []
    for i, line in enumerate(table[1:]):
        cells = line.rstrip("\r\n").split(",")
        cells[index] = value(i, cells[index])
        rows.append(",".join(cells) + "\n")
    dst.write_text("".join(preamble + table[:1] + rows), encoding="utf-8")
    return dst


def _assert_same_cells(left, right):
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(left.data, name), getattr(right.data, name), obj=name)
    for attr in ("name", "last_data_point", "size"):
        assert [getattr(f, attr) for f in left.data.raw_data_files] == [
            getattr(f, attr) for f in right.data.raw_data_files
        ]
    assert left.data.raw_data_files_length == right.data.raw_data_files_length
    assert left.data.custom_info == right.data.custom_info
    assert left.data.tests.test_ids == right.data.tests.test_ids


def _build_both(files, tmp_path, chunk_rows, **kwargs):
    kwargs = {**PEC_KWARGS, **kwargs}
    whole = build_cellpy_file(files, tmp_path / "whole.cellpy", **kwargs)
    chunked = build_cellpy_file(files, tmp_path / "chunked.cellpy", chunk_rows=chunk_rows, **kwargs)
    return cellpy.get(whole, testing=True), cellpy.get(chunked, testing=True)


@pytest.mark.parametrize("mode", ["continuation", "campaign"])
@pytest.mark.parametrize("chunk_rows", [4, 50])
def test_chunked_build_matches_whole_file_build(tmp_path, mode, chunk_rows):
    whole, chunked = _build_both(PEC_FILES, tmp_path, chunk_rows, mode=mode)
    _assert_same_cells(chunked, whole)


@pytest.fixture(scope="module")
def many_cycles(tmp_path_factory):
    """``pec.csv`` with a new cycle every 300 rows (54 cycles)."""
    return _rewritten(
        PEC_CSV, tmp_path_factory.mktemp("pec") / "many_cycles.csv", "Cycle", lambda i, cycle: str(i // 300)
    )


@pytest.mark.parametrize("passthrough", [None, []])
@pytest.mark.parametrize("export", ["pec", "many_cycles"])
def test_chunked_build_of_one_export_matches_get(tmp_path, many_cycles, export, passthrough):
    """``pec.csv``: 16k rows, cycle numbers from 0, sparse passthrough columns."""
    src = PEC_CSV if export == "pec" else many_cycles
    kwargs = {} if passthrough is None else {"passthrough_columns": passthrough}
    whole, chunked = _build_both([src], tmp_path, 1000, **kwargs)
    _assert_same_cells(chunked, whole)

    got = cellpy.get(src, **PEC_KWARGS, **kwargs)
    got.save(tmp_path / "get.cellpy")
    _assert_same_cells(chunked, cellpy.get(tmp_path / "get.cellpy", testing=True))


def test_chunked_rebase_of_carried_capacity_matches_whole_file(tmp_path):
    """Charge capacity carried over between cycles is rebased per cycle with the
    whole file's threshold, not the chunk's."""
    preamble, table = _pec_table(PEC_CSV)
    header = table[0].rstrip("\r\n").split(",")
    capacity, cycle = header.index("Charge Capacity (mAh)"), header.index("Cycle")
    rows = []
    for line in table[1:]:
        cells = line.rstrip("\r\n").split(",")
        cells[capacity] = repr(float(cells[capacity]) + 5000.0 * int(cells[cycle]))
        rows.append(",".join(cells) + "\n")
    carried = tmp_path / "carried.csv"
    carried.write_text("".join(preamble + table[:1] + rows), encoding="utf-8")

    whole, chunked = _build_both([carried], tmp_path, 300)
    _assert_same_cells(chunked, whole)
    starts = chunked.data.raw.groupby("cycle_num")["cumulative_charge_capacity"].first()
    assert len(starts) > 2
    assert (starts.abs() < 1.0).all()


def test_chunked_build_with_interleaved_steps_matches_whole_file(tmp_path, many_cycles):
    """PEC loops can alternate two step numbers row by row, so every chunk
    cuts steps in two; their statistics are merged."""
    looped = _rewritten(
        many_cycles, tmp_path / "looped.csv", "Step", lambda i, step: str(int(step) + 50) if i % 2 else step
    )
    whole, chunked = _build_both([looped], tmp_path, 700)
    steps = whole.data.steps
    assert (steps["datapoint_num_first"].to_numpy()[1:] < steps["datapoint_num_last"].to_numpy()[:-1]).any()
    _assert_same_cells(chunked, whole)


SYNTHETIC_KWARGS = dict(PEC_KWARGS, passthrough_columns=[])


def _assert_same_frames(chunked, whole):
    """Raw and summary are equal; so are the steps, but for the rounding of
    the means and standard deviations that were merged from several chunks."""
    for name in ("raw", "summary"):
        pd.testing.assert_frame_equal(
            getattr(chunked.data, name), getattr(whole.data, name), obj=name, check_exact=True
        )
    steps, expected = chunked.data.steps, whole.data.steps
    merged = [column for column in expected.columns if column.endswith(("_mean", "_std"))]
    assert len(merged) > 10
    pd.testing.assert_frame_equal(steps[merged], expected[merged], obj="steps", check_exact=False, rtol=1e-9, atol=1e-9)
    pd.testing.assert_frame_equal(
        steps.drop(columns=merged), expected.drop(columns=merged), obj="steps", check_exact=True
    )


@pytest.fixture(scope="module")
def long_cycles(tmp_path_factory):
    """Three continuation files; each is one cycle of 32k rows that goes through its step numbers twice."""
    return write_synthetic_pec(tmp_path_factory.mktemp("pec") / "long.csv", copies=2, files=3, cycle_length=6)


@pytest.mark.parametrize("chunk_rows", [1500, 7000])
def test_chunked_build_of_cycles_longer_than_a_chunk_matches_whole_file(tmp_path, long_cycles, chunk_rows):
    """Chunks end inside cycles and steps; the steps come from merged statistics."""
    kwargs = dict(SYNTHETIC_KWARGS, overwrite=True)
    whole = cellpy.get(long_cycles[0], **SYNTHETIC_KWARGS)
    assert whole.data.raw["cycle_num"].nunique() == 1
    assert len(whole.data.steps) == 7
    chunked = build_cellpy_file(long_cycles[:1], tmp_path / "chunked.cellpy", chunk_rows=chunk_rows, **kwargs)
    _assert_same_frames(cellpy.get(chunked, testing=True), whole)

    for mode in ("continuation", "campaign"):
        whole = build_cellpy_file(long_cycles, tmp_path / "whole.cellpy", mode=mode, **kwargs)
        chunked = build_cellpy_file(long_cycles, chunked, mode=mode, chunk_rows=chunk_rows, **kwargs)
        _assert_same_frames(cellpy.get(chunked, testing=True), cellpy.get(whole, testing=True))


def test_chunked_append_to_a_long_cycle_matches_whole_file_append(tmp_path, long_cycles):
    whole = build_cellpy_file(long_cycles[:1], tmp_path / "whole.cellpy", **SYNTHETIC_KWARGS)
    chunked = build_cellpy_file(long_cycles[:1], tmp_path / "chunked.cellpy", chunk_rows=2500, **SYNTHETIC_KWARGS)
    append_to_cellpy_file(whole, long_cycles, passthrough_columns=[])
    append_to_cellpy_file(chunked, long_cycles[:2], chunk_rows=1700, passthrough_columns=[])
    append_to_cellpy_file(chunked, long_cycles, chunk_rows=3100, passthrough_columns=[])
    _assert_same_frames(cellpy.get(chunked, testing=True), cellpy.get(whole, testing=True))


def test_chunked_build_does_not_hold_a_long_cycle(tmp_path, long_cycles, monkeypatch, chunk_engine):
    """The cell never holds more than a chunk and the kept rows, however long the cycle is.

    (The stream engine picks the kept rows once at the end of a file, from the
    rows where a step changes.)"""
    held = []
    keep = streaming._RawSpool._keep

    def keep_spy(self, cell, raw, keep_tail):
        held.append(len(raw))
        return keep(self, cell, raw, keep_tail)

    monkeypatch.setattr(streaming._RawSpool, "_keep", keep_spy)
    path = build_cellpy_file(long_cycles[:2], tmp_path / "cell.cellpy", chunk_rows=2000, **SYNTHETIC_KWARGS)
    built = cellpy.get(path, testing=True)
    assert built.data.raw.groupby("cycle_num").size().min() > 30_000
    if chunk_engine != "stream":
        assert len(held) > 30
    assert max(held) < 2000 + 100  # a chunk and the kept rows (the last row of each run of a step)


def test_chunked_read_refuses_rows_without_a_cycle_number(tmp_path):
    """A whole-file read groups such rows (``,,,,`` lines) into one step
    across the file, which chunks cannot reproduce."""
    preamble, table = _pec_table(PEC_CSV)
    noisy = tmp_path / "noisy.csv"
    noisy.write_text("".join(preamble + table[:4000] + [",,,,\n"] * 3 + table[4000:]), encoding="utf-8")
    with pytest.raises(LoaderError, match="3 row.s. have no cycle number"):
        build_cellpy_file([noisy], tmp_path / "noisy.cellpy", chunk_rows=1000, **PEC_KWARGS)


def test_chunked_read_refuses_cycle_numbers_that_go_back(tmp_path):
    n_rows = len(_pec_table(PEC_CSV)[1]) - 1
    back = _rewritten(PEC_CSV, tmp_path / "back.csv", "Cycle", lambda i, cycle: "0" if i > n_rows - 500 else cycle)
    with pytest.raises(LoaderError, match="comes back"):
        build_cellpy_file([back], tmp_path / "back.cellpy", chunk_rows=1000, **PEC_KWARGS)


@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_chunked_append_to_cellpy_file_matches_whole_file_append(tmp_path, mode):
    results = []
    for chunk_rows in (None, 6):
        base = build_cellpy_file(PEC_FILES[:1], tmp_path / f"cell-{chunk_rows}.cellpy", mode=mode, **PEC_KWARGS)
        kwargs = PEC_KWARGS if mode == "campaign" else {}
        appended = append_to_cellpy_file(base, PEC_FILES, mode=mode, chunk_rows=chunk_rows, **kwargs)
        assert appended == [f.name for f in PEC_FILES[1:]]
        results.append(cellpy.get(base, testing=True))
    _assert_same_cells(results[1], results[0])


@pytest.mark.parametrize("chunk_rows", [None, 6])
def test_append_to_cellpy_file_keeps_step_ir(tmp_path, chunk_rows):
    path = build_cellpy_file(PEC_FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    cellpy.get(path, testing=True).add_step_ir().save(path)
    append_to_cellpy_file(path, PEC_FILES, chunk_rows=chunk_rows)
    full = build_cellpy_file(PEC_FILES, tmp_path / "full.cellpy", **PEC_KWARGS)
    _assert_same_cells(cellpy.get(path, testing=True), cellpy.get(full, testing=True).add_step_ir())


def test_chunked_build_holds_about_one_chunk(tmp_path, many_cycles, monkeypatch, chunk_engine):
    """Rows are read ``chunk_rows`` at a time, and the cell holds one chunk
    and the last row of the step before it (the other kept rows are parked).

    The stream engine reads blocks of about ``chunk_rows`` lines (cut by
    size) and keeps no chunk in the cell."""
    parsed, held = [], []
    reader = {"polars": SpooledRead, "stream": StreamRead}.get(chunk_engine, ChunkedRead)
    read_frame, keep = reader._read_frame, streaming._RawSpool._keep

    def parse_spy(self):
        frame = read_frame(self)
        if frame is not None:
            parsed.append(frame.height)
        return frame

    def keep_spy(self, cell, raw, keep_tail):
        held.append(len(raw))
        return keep(self, cell, raw, keep_tail)

    monkeypatch.setattr(reader, "_read_frame", parse_spy)
    monkeypatch.setattr(streaming._RawSpool, "_keep", keep_spy)
    path = build_cellpy_file([many_cycles], tmp_path / "cell.cellpy", chunk_rows=1000, **PEC_KWARGS)

    built = cellpy.get(path, testing=True)
    assert sum(parsed) == len(built.data.raw)
    if chunk_engine == "stream":
        assert 500 < max(parsed) < 1500
        assert max(held) <= 1000 + 2 * len(built.data.steps)
        return
    assert max(parsed) == 1000
    assert len(held) > 10
    assert max(held[:-1]) <= 1000 + 1
    assert held[-1] <= 1000 + len(built.data.steps)


def test_chunked_get_loads_the_first_chunk_only():
    """Each chunk is ``chunk_rows`` rows, wherever that ends; the load holds the first one."""
    whole = cellpy.get(PEC_CSV, **PEC_KWARGS).data.raw
    chunks = ChunkedRead(1000)
    cell = cellpy.get(PEC_CSV, chunked=chunks, **PEC_KWARGS)
    frames = [cell.data.raw]
    while (frame := chunks.next_frame()) is not None:
        frames.append(frame.to_pandas())
    assert [len(frame) for frame in frames[:-1]] == [1000] * (len(frames) - 1)
    assert pd.concat(frames)["datapoint_num"].tolist() == whole["datapoint_num"].tolist()
    assert chunks.rows == len(whole)


def test_chunked_get_never_falls_back_to_a_whole_file_read(monkeypatch):
    # The harmonized-raw off-switch does not reach a ported loader (#1368):
    # the load still holds the first chunk only.
    monkeypatch.setattr(config.reader, "use_harmonized_raw", False, raising=False)
    chunks = ChunkedRead(1000)
    cell = cellpy.get(PEC_CSV, chunked=chunks, **PEC_KWARGS)
    chunks.close()
    assert 0 < len(cell.data.raw) <= 1000


def test_chunked_column_whose_type_changes(tmp_path, chunk_engine):
    """A text column empty for the first chunk reads as float there. The
    pandas reader would fold text into it later, so it stops and says why;
    the polars spool types each column once for the whole file."""
    preamble, table = _pec_table(PEC_CSV)
    header = table[0].rstrip("\r\n").split(",")
    note = header.index("ReasonCode")
    rows = []
    for i, line in enumerate(table[1:]):
        cells = line.rstrip("\r\n").split(",")
        cells[note] = "" if i < 3000 else "pause"
        rows.append(",".join(cells) + "\n")
    odd = tmp_path / "odd.csv"
    odd.write_text("".join(preamble + table[:1] + rows), encoding="utf-8")
    if chunk_engine in ("polars", "stream"):
        whole, chunked = _build_both([odd], tmp_path, 1000)
        _assert_same_cells(chunked, whole)
        assert chunked.data.raw["reasoncode"].iloc[-1] == "pause"
    else:
        with pytest.raises(LoaderError, match="passthrough_columns"):
            build_cellpy_file([odd], tmp_path / "odd.cellpy", chunk_rows=1000, **PEC_KWARGS)
    build_cellpy_file([odd], tmp_path / "odd.cellpy", chunk_rows=1000, passthrough_columns=[], **PEC_KWARGS)


def test_chunked_datetime_format_is_pinned_from_the_first_chunk():
    """pandas guesses a date format per call; each chunk must use the first guess."""
    first = pd.Series(["02/22/2019 16:23:27", "02/22/2019 16:23:31"], name="date_time")
    later = pd.Series(["13/02/2019 10:00:00", "02/23/2019 10:00:00"], name="date_time", index=[2, 3])
    formats = {}
    chunks = pd.concat([pec_csv.PecCsvReader._to_datetime(s, formats) for s in (first, later)])
    whole = pd.to_datetime(pd.concat([first, later]), errors="coerce")
    pd.testing.assert_series_equal(chunks, whole)
    assert formats == {"date_time": "%m/%d/%Y %H:%M:%S"}


@pytest.mark.parametrize(
    "first",
    [["NaT", "02/22/2019 16:23:27"], ["", "02/22/2019 16:23:27"], ["nan", "NaT"], [None, "02/22/2019 16:23:27"]],
)
def test_chunked_datetime_format_skips_what_pandas_skips(first):
    """pandas guesses from the first value that is not NaN, ``"NaT"``/``"nan"``
    or empty; a chunk starting with one of those must not decide the format."""
    first = pd.Series(first, name="date_time", dtype=object)
    later = pd.Series(["02/22/2019 16:23:31", "2019-02-23 10:00:00"], name="date_time", index=[2, 3], dtype=object)
    formats = {}
    chunks = pd.concat([pec_csv.PecCsvReader._to_datetime(s, formats) for s in (first, later)])
    whole = pd.to_datetime(pd.concat([first, later]), errors="coerce")
    pd.testing.assert_series_equal(chunks, whole)
    assert chunks.iloc[-1] is pd.NaT
    assert formats == {"date_time": "%m/%d/%Y %H:%M:%S"}


def test_chunked_build_with_leading_nat_dates_matches_whole_file(tmp_path):
    def real_time(i, old):
        if i < 3:
            return "NaT"
        if i >= 8000:
            return pd.Timestamp(old).isoformat(sep=" ")
        return old

    odd = _rewritten(PEC_CSV, tmp_path / "odd.csv", "Real Time", real_time)
    whole, chunked = _build_both([odd], tmp_path, chunk_rows=1000)
    assert whole.data.raw[whole.schema.raw.epoch_time_utc].isna().sum() > 3
    _assert_same_cells(whole, chunked)


@pytest.mark.parametrize(
    "kwargs, match",
    [
        (dict(chunk_rows=0), "positive integer"),
        (dict(chunk_rows=True), "positive integer"),
        (dict(chunk_rows=100, instrument="neware_txt"), "lacks chunked-read support"),
        (dict(chunk_rows=100, step_kwargs={"usteps": True}), "step_kwargs"),
    ],
)
def test_chunk_rows_rejects_bad_arguments(tmp_path, kwargs, match):
    with pytest.raises(ValueError, match=match):
        build_cellpy_file(PEC_FILES, tmp_path / "x.cellpy", **{**PEC_KWARGS, **kwargs})


@pytest.mark.parametrize("passthrough", [None, []])
def test_get_chunk_rows_matches_whole_file_get(passthrough, monkeypatch):
    """``cellpy.get(..., chunk_rows=)`` goes through the streaming builder."""
    seen = {}
    real = streaming.build_cellpy_file

    def spy(files, path, **kwargs):
        seen["chunk_rows"] = kwargs.get("chunk_rows")
        return real(files, path, **kwargs)

    monkeypatch.setattr(streaming, "build_cellpy_file", spy)
    extra = {} if passthrough is None else {"passthrough_columns": passthrough}
    whole = cellpy.get(PEC_CSV, **PEC_KWARGS, **extra)
    chunked = cellpy.get(PEC_CSV, chunk_rows=1000, **PEC_KWARGS, **extra)
    assert seen["chunk_rows"] == 1000
    assert "cellpy-chunk-" not in str(chunked.data.loaded_from)
    _assert_same_cells(chunked, whole)


def test_get_chunk_rows_several_files_skip_the_merge_cap(monkeypatch):
    """The chunked path is ``build_cellpy_file``: no ``max_raw_files_to_merge`` cap.

    Steps and summary match an in-memory multi-file ``get``. Raw follows the
    streaming continuation (integer widths can differ from the legacy loader).
    """
    monkeypatch.setattr(config.reader, "max_raw_files_to_merge", 1)
    chunked = cellpy.get(PEC_FILES, chunk_rows=50, **PEC_KWARGS)
    with pytest.raises(ValueError, match="max_raw_files_to_merge"):
        cellpy.get(PEC_FILES, **PEC_KWARGS)

    monkeypatch.setattr(config.reader, "max_raw_files_to_merge", 20)
    whole = cellpy.get(PEC_FILES, **PEC_KWARGS)
    keys = ["test_id", "cycle_num", "step_num"]
    for cell in (chunked, whole):
        cell.data.steps = cell.data.steps.sort_values(keys).reset_index(drop=True)
    pd.testing.assert_frame_equal(chunked.data.summary, whole.data.summary, check_dtype=False)
    pd.testing.assert_frame_equal(chunked.data.steps, whole.data.steps, check_dtype=False)
    # Multi-file get uses the legacy raw columns. Continuation (this path)
    # matches get(first) + append_raw, including the harmonized columns.
    continued = cellpy.get(PEC_FILES[0], **PEC_KWARGS)
    continued.append_raw(PEC_FILES[1:])
    _assert_same_cells(chunked, continued)


@pytest.mark.parametrize(
    "kwargs, match",
    [
        (dict(instrument="neware_txt", chunk_rows=100), "lacks chunked-read support"),
        (dict(**PEC_KWARGS, chunk_rows=0), "positive integer"),
        (dict(**PEC_KWARGS, chunk_rows=True), "positive integer"),
        (dict(**PEC_KWARGS, chunk_rows=100, step_kwargs={"usteps": True}), "step_kwargs"),
        (dict(**PEC_KWARGS, chunk_rows=100, cycle_opening="charge"), "cycle_opening"),
        (dict(**PEC_KWARGS, chunk_rows=100, load_raw=False), "load_raw=False"),
    ],
)
def test_get_chunk_rows_rejects_what_cannot_chunk(kwargs, match):
    with pytest.raises(ValueError, match=match):
        cellpy.get(PEC_CSV, **kwargs)


def test_get_chunk_rows_rejects_a_cellpy_file(tmp_path):
    cell = cellpy.get(PEC_CSV, **PEC_KWARGS)
    path = tmp_path / "cell.cellpy"
    cell.save(path)
    with pytest.raises(ValueError, match="cellpy file"):
        cellpy.get(path, chunk_rows=100, testing=True)


def test_get_chunk_rows_needs_a_raw_file():
    with pytest.raises(ValueError, match="raw pec_csv"):
        cellpy.get(chunk_rows=100)
