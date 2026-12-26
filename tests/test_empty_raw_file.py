"""Raw files with a header but no data rows (#1288).

A test that was set up but never ran leaves such a file. It raises
`EmptyRawFile`, and the streamed builders can leave it out (``skip_empty``).
"""

from __future__ import annotations

import warnings
from pathlib import Path

import pandas as pd
import pytest

import cellpy
import cellpy.config as config
from cellpy.exceptions import EmptyRawFile, LoaderError, NoDataFound
from cellpy.readers.streaming import append_to_cellpy_file, build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_FILES = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, nominal_capacity=1.0, testing=True)
NEWARE = DATA / "neware_uio.csv"
NEWARE_KWARGS = dict(instrument="neware_txt", model="UIO", mass=1.0, testing=True)


def _header_only(src: Path, dst: Path, first_column: str) -> Path:
    """Write ``src`` up to and including its column header line (starts with ``first_column``)."""
    lines = src.read_bytes().splitlines(keepends=True)
    header = next(i for i, line in enumerate(lines) if line.startswith(first_column.encode()))
    dst.write_bytes(b"".join(lines[: header + 1]))
    return dst


@pytest.fixture
def empty_pec(tmp_path):
    """Three header-only PEC exports."""
    return [_header_only(PEC_FILES[0], tmp_path / f"Empty{i}.csv", "Test,") for i in range(3)]


@pytest.fixture
def empty_neware(tmp_path):
    lines = NEWARE.read_bytes().splitlines(keepends=True)
    path = tmp_path / "empty_neware.csv"
    path.write_bytes(lines[0])
    return path


def _assert_same_cell(path, expected_path):
    built, expected = cellpy.get(path, testing=True), cellpy.get(expected_path, testing=True)
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(built.data, name), getattr(expected.data, name), obj=name)
    assert [f.name for f in built.data.raw_data_files] == [f.name for f in expected.data.raw_data_files]
    assert built.data.raw_data_files_length == expected.data.raw_data_files_length


# --- the exception -------------------------------------------------------


def test_exception_is_caught_by_the_types_raised_before():
    for old in (NoDataFound, LoaderError, OSError):
        assert issubclass(EmptyRawFile, old)
    assert str(EmptyRawFile("no data rows in x")) == "no data rows in x"


@pytest.mark.parametrize("chunk_rows", [None, 500])
@pytest.mark.parametrize("engine", ["pandas", "polars", "stream"])
def test_get_pec(empty_pec, chunk_rows, engine):
    with config.override(reader={"chunk_engine": engine}):
        with pytest.raises(EmptyRawFile, match="Empty0.csv"):
            cellpy.get(empty_pec[0], chunk_rows=chunk_rows, **PEC_KWARGS)


def test_get_neware(empty_neware):
    with pytest.raises(EmptyRawFile, match="empty_neware.csv"):
        cellpy.get(empty_neware, **NEWARE_KWARGS)


def test_get_without_instrument_keeps_the_type_and_the_hint(empty_pec):
    with config.override(instruments={"tester": "pec_csv"}):
        with pytest.raises(EmptyRawFile, match="instrument"):
            cellpy.get(empty_pec[0], testing=True)


def test_append_raw(empty_pec):
    cell = cellpy.get(PEC_FILES[0], **PEC_KWARGS)
    with pytest.raises(EmptyRawFile):
        cell.append_raw([empty_pec[0]])


@pytest.mark.parametrize("returned", ["none", "empty"])
def test_legacy_loader_without_data(empty_neware, monkeypatch, returned):
    """The off-switch path (``use_harmonized_raw = False``) raises it as well."""
    from cellpy.readers.data_structures import Data

    cell = cellpy.cellreader.CellpyCell()
    cell.set_instrument("neware_txt", model="UIO")
    result = None if returned == "none" else Data()
    monkeypatch.setattr(cell, "loader_class", None)
    monkeypatch.setattr(cell, "loader", lambda *args, **kwargs: result)
    with config.override(reader={"use_harmonized_raw": False}):
        with pytest.raises(EmptyRawFile):
            cell.from_raw(empty_neware)


def test_missing_file_is_not_an_empty_file(tmp_path):
    with pytest.raises(NoDataFound) as caught:
        cellpy.get(tmp_path / "missing.csv", **PEC_KWARGS)
    assert not isinstance(caught.value, EmptyRawFile)


def test_unreadable_file_is_not_an_empty_file(tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_text("not a PEC export\n")
    with pytest.raises(LoaderError) as caught:
        cellpy.get(broken, **PEC_KWARGS)
    assert not isinstance(caught.value, EmptyRawFile)


# --- skip_empty ----------------------------------------------------------


@pytest.mark.parametrize("chunk_rows", [None, 500])
@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_build_skips_empty_first_middle_and_last_file(empty_pec, tmp_path, mode, chunk_rows):
    first, middle, last = empty_pec
    files = [first, PEC_FILES[0], middle, *PEC_FILES[1:], last]
    kwargs = dict(mode=mode, chunk_rows=chunk_rows, **PEC_KWARGS)
    skipped = []
    with pytest.warns(UserWarning, match="Empty0.csv, Empty1.csv, Empty2.csv"):
        built = build_cellpy_file(files, tmp_path / "built.cellpy", skip_empty=True, skipped=skipped, **kwargs)
    assert skipped == empty_pec
    _assert_same_cell(built, build_cellpy_file(PEC_FILES, tmp_path / "expected.cellpy", **kwargs))


@pytest.mark.parametrize("engine", ["pandas", "polars", "stream"])
def test_build_skips_empty_files_with_every_chunk_engine(empty_pec, tmp_path, engine):
    files = [empty_pec[0], PEC_FILES[0], empty_pec[1], PEC_FILES[1], empty_pec[2]]
    kwargs = dict(mode="campaign", chunk_rows=500, **PEC_KWARGS)
    with config.override(reader={"chunk_engine": engine, "build_read_workers": 2}):
        with pytest.warns(UserWarning, match="without data rows"):
            built = build_cellpy_file(files, tmp_path / "built.cellpy", skip_empty=True, **kwargs)
        _assert_same_cell(built, build_cellpy_file(PEC_FILES[:2], tmp_path / "expected.cellpy", **kwargs))


@pytest.mark.parametrize("chunk_rows", [None, 500])
def test_build_reports_repeated_empty_paths_in_input_order(empty_pec, tmp_path, chunk_rows, monkeypatch):
    first, second, _ = empty_pec
    files = [first, PEC_FILES[0], second, PEC_FILES[1], first]
    # Make the chunked campaign read the last path before the middle one.
    monkeypatch.setattr("cellpy.readers.streaming._read_memory", lambda path: 2 if path == first else 1)
    skipped = []
    kwargs = dict(mode="campaign", chunk_rows=chunk_rows, **PEC_KWARGS)
    with config.override(reader={"chunk_engine": "stream", "build_read_workers": 2}):
        with pytest.warns(UserWarning, match="Empty0.csv, Empty1.csv, Empty0.csv"):
            build_cellpy_file(files, tmp_path / "built.cellpy", skip_empty=True, skipped=skipped, **kwargs)
    assert skipped == [first, second, first]


@pytest.mark.parametrize("position", [0, 1])
def test_build_raises_on_an_empty_file_by_default(empty_pec, tmp_path, position):
    files = list(PEC_FILES[:1])
    files.insert(position, empty_pec[0])
    with pytest.raises(EmptyRawFile):
        build_cellpy_file(files, tmp_path / "built.cellpy", **PEC_KWARGS)
    assert not (tmp_path / "built.cellpy").exists()


@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_build_raises_when_every_file_is_empty(empty_pec, tmp_path, mode):
    with pytest.raises(EmptyRawFile, match="none of the 3 raw files"):
        build_cellpy_file(empty_pec, tmp_path / "built.cellpy", mode=mode, skip_empty=True, **PEC_KWARGS)
    assert not (tmp_path / "built.cellpy").exists()


def test_build_still_raises_on_an_unreadable_file(empty_pec, tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_text("not a PEC export\n")
    with pytest.raises(LoaderError, match="broken.csv"):
        build_cellpy_file([PEC_FILES[0], broken], tmp_path / "built.cellpy", skip_empty=True, **PEC_KWARGS)


@pytest.mark.parametrize("chunk_rows", [None, 500])
@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_append_skips_empty_first_middle_and_last_file(empty_pec, tmp_path, mode, chunk_rows):
    read = dict(mode=mode, chunk_rows=chunk_rows)
    get_kwargs = PEC_KWARGS if mode == "campaign" else {}
    paths = [build_cellpy_file(PEC_FILES[:1], tmp_path / f"{name}.cellpy", **read, **PEC_KWARGS) for name in "ab"]
    first, middle, last = empty_pec
    skipped = []
    with pytest.warns(UserWarning, match="Empty0.csv, Empty1.csv, Empty2.csv"):
        appended = append_to_cellpy_file(
            paths[0],
            [first, PEC_FILES[1], middle, PEC_FILES[2], last],
            skip_empty=True,
            skipped=skipped,
            **read,
            **get_kwargs,
        )
    assert appended == [f.name for f in PEC_FILES[1:]]
    assert skipped == empty_pec
    append_to_cellpy_file(paths[1], PEC_FILES[1:], **read, **get_kwargs)
    _assert_same_cell(*paths)


def test_append_with_only_empty_new_files_leaves_the_file_alone(empty_pec, tmp_path):
    """The growing file list can be passed again while an empty file is still in it."""
    path = build_cellpy_file(PEC_FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    before = path.read_bytes()
    with pytest.warns(UserWarning, match="without data rows"):
        assert append_to_cellpy_file(path, [PEC_FILES[0], empty_pec[0]], skip_empty=True) == []
    assert path.read_bytes() == before


def test_append_raises_on_an_empty_file_by_default(empty_pec, tmp_path):
    path = build_cellpy_file(PEC_FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    with pytest.raises(EmptyRawFile):
        append_to_cellpy_file(path, empty_pec[:1])


def test_a_skipped_file_is_appended_once_it_has_rows(empty_pec, tmp_path):
    path = build_cellpy_file(PEC_FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    with pytest.warns(UserWarning, match="without data rows"):
        append_to_cellpy_file(path, empty_pec[:1], skip_empty=True)
    empty_pec[0].write_bytes(PEC_FILES[1].read_bytes())
    assert append_to_cellpy_file(path, empty_pec[:1], skip_empty=True) == [empty_pec[0].name]


def test_auto_chunked_read_of_an_empty_file_is_not_retried(empty_pec, tmp_path, monkeypatch):
    """The whole-file fallback of a big file is for files a chunked read refuses, not for empty ones."""
    monkeypatch.setattr(config.reader, "auto_chunk_mib", 1e-6, raising=False)
    path = tmp_path / "cell.cellpy"
    with warnings.catch_warnings():
        warnings.filterwarnings("error", message=".*reading it whole instead")
        with pytest.raises(EmptyRawFile):
            cellpy.get(empty_pec[0], **PEC_KWARGS)
        with pytest.raises(EmptyRawFile):
            build_cellpy_file(empty_pec[:1], path, **PEC_KWARGS)
        build_cellpy_file(PEC_FILES[:1], path, **PEC_KWARGS)
        with pytest.raises(EmptyRawFile):
            append_to_cellpy_file(path, empty_pec[:1])
