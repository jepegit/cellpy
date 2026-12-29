"""Opening and saving HDF5 (v8) cellpy-files directly is deprecated (#1439)."""

from __future__ import annotations

import warnings
from pathlib import Path

import pytest

import cellpy
from cellpy import _deprecation, cli_api, legacy

pytest.importorskip("tables")

V8_FILE = "testdata/hdf5/20160805_test001_45_cc_v8.h5"
MATCH = r"v8 \(HDF5, \.h5\) cellpy-file format is deprecated.*cellpy convert"


@pytest.fixture(autouse=True)
def _fresh_deprecation_sites(monkeypatch):
    # warn_once warns once per call site; each test should see its own warning.
    monkeypatch.setattr(_deprecation, "_WARNED_SITES", set())


@pytest.fixture
def no_deprecation_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        yield


@pytest.fixture
def cell():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        c = cellpy.get(V8_FILE)
    _deprecation._WARNED_SITES.clear()
    return c


def _v8_warnings(caught):
    return [w for w in caught if legacy.V8_FORMAT_NAME in str(w.message)]


@pytest.mark.essential
def test_opening_v8_warns_at_the_users_line():
    with pytest.warns(DeprecationWarning, match=MATCH) as caught:
        c = cellpy.get(V8_FILE)
    assert len(c.data.raw) > 0
    (warning,) = _v8_warnings(caught)
    assert Path(warning.filename) == Path(__file__)


@pytest.mark.essential
@pytest.mark.parametrize("name, fmt", [("cell.h5", None), ("cell.cellpy", "v8")])
def test_saving_v8_warns_at_the_users_line(cell, tmp_path, name, fmt):
    with pytest.warns(DeprecationWarning, match=MATCH) as caught:
        cell.save(tmp_path / name, cellpy_file_format=fmt)
    assert (tmp_path / name).is_file()
    (warning,) = _v8_warnings(caught)
    assert Path(warning.filename) == Path(__file__)


def test_reading_v8_metadata_warns():
    with pytest.warns(DeprecationWarning, match=MATCH):
        cellpy.read_meta(V8_FILE)


def test_many_v8_files_give_one_warning():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for _ in range(3):
            cellpy.get(V8_FILE)
    assert len(_v8_warnings(caught)) == 1


@pytest.mark.essential
def test_v9_does_not_warn(cell, tmp_path, no_deprecation_warnings):
    path = tmp_path / "cell.cellpy"
    cell.save(path)
    cellpy.get(path)
    cellpy.read_meta(path)


@pytest.mark.essential
def test_convert_reads_v8_without_warning(tmp_path, no_deprecation_warnings):
    new = cli_api.convert(V8_FILE, tmp_path / "new.cellpy")
    assert len(cellpy.get(new).data.raw) > 0


@pytest.mark.essential
def test_v8_format_is_in_the_deprecation_table():
    _deprecation._seed_known_deprecations()
    entry = _deprecation.get_registry()[legacy.V8_FORMAT_NAME]
    assert entry.removal == legacy.REMOVAL
    assert "cellpy convert" in entry.replacement
