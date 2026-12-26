"""Multi-file loading and ``CellpyCell.append_raw`` (#1226).

The oracle is a full ``cellpy.get([f1, f2, f3])``: a cell built from the first
files and then ``append_raw``-ed with the rest must carry the same raw / steps /
summary frames, while reading only the new raw file(s).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pandas as pd
import pytest

import cellpy
import cellpy.config as config
from cellpy.readers import cellreader
from cellpy.readers.instruments import pec_csv

pytestmark = pytest.mark.essential

PEC_DIR = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec_multiple_tests"
PEC_FILES = [PEC_DIR / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


def _assert_frames_identical(cell, full, frames=("raw", "steps", "summary")):
    for name in frames:
        pd.testing.assert_frame_equal(
            getattr(cell.data, name).reset_index(drop=True),
            getattr(full.data, name).reset_index(drop=True),
            obj=name,
        )


@pytest.fixture(scope="module")
def full_cell():
    return cellpy.get(PEC_FILES, **KWARGS)


@pytest.fixture
def loader_reads(monkeypatch):
    """File names passed to the PEC loader from here on."""
    reads = []
    original = pec_csv.LOADER.load

    def spy(self, source, *args, **kwargs):
        reads.append(Path(str(source)).name)
        return original(self, source, *args, **kwargs)

    monkeypatch.setattr(pec_csv.LOADER, "load", spy)
    return reads


def test_multi_file_raw_matches_per_file_offsets():
    """``from_raw([f1, f2, f3])`` = each file offset to follow the ones before it."""
    hn = cellreader.headers_normal
    singles = []
    for f in PEC_FILES:
        c = cellreader.CellpyCell(native_schema=False)
        c.set_instrument("pec_csv")
        c.from_raw(f)
        singles.append(c.data)

    expected = []
    last_dp = last_cycle = 0
    for single in singles:
        raw = single.raw.drop(columns=[hn.test_id_txt]).copy()
        if expected:
            diff = (single.meta_common.start_datetime - singles[0].meta_common.start_datetime).total_seconds()
            raw[hn.data_point_txt] += last_dp
            raw[hn.cycle_index_txt] += last_cycle
            raw[hn.test_time_txt] += diff
        last_dp = max(last_dp, raw[hn.data_point_txt].max())
        last_cycle = max(last_cycle, raw[hn.cycle_index_txt].max())
        expected.append(raw)
    expected = pd.concat(expected, ignore_index=True)

    merged = cellreader.CellpyCell(native_schema=False)
    merged.set_instrument("pec_csv")
    merged.from_raw(PEC_FILES)
    got = merged.data.raw.drop(columns=[hn.test_id_txt])
    pd.testing.assert_frame_equal(got, expected)
    assert [f.name for f in merged.data.raw_data_files] == [f.name for f in PEC_FILES]
    assert len(merged.data.loaded_from) == len(PEC_FILES)


def test_append_raw_matches_full_build(full_cell, loader_reads):
    cell = cellpy.get(PEC_FILES[:2], **KWARGS)
    loader_reads.clear()

    appended = cell.append_raw(PEC_FILES[2])

    assert appended == ["Test25209.csv"]
    assert loader_reads == ["Test25209.csv"]
    _assert_frames_identical(cell, full_cell)
    assert [f.name for f in cell.data.raw_data_files] == [f.name for f in PEC_FILES]
    assert cell.data.raw_data_files_length == full_cell.data.raw_data_files_length
    assert cell.data._provenance["raw_file_names"] == [f.name for f in PEC_FILES]


def test_append_raw_into_cellpy_file(full_cell, loader_reads, tmp_path):
    path = tmp_path / "cell.cellpy"
    cellpy.get(PEC_FILES[:2], **KWARGS).save(path)
    cell = cellpy.get(path, testing=True)
    loader_reads.clear()

    assert cell.append_raw(PEC_FILES) == ["Test25209.csv"]
    assert loader_reads == ["Test25209.csv"]
    _assert_frames_identical(cell, full_cell)

    cell.save(path)
    reloaded = cellpy.get(path, testing=True)
    _assert_frames_identical(reloaded, full_cell)
    assert [f.name for f in reloaded.data.raw_data_files] == [f.name for f in PEC_FILES]


def test_append_raw_after_add_step_ir_matches_full_build():
    full = cellpy.get(PEC_FILES, **KWARGS).add_step_ir()
    cell = cellpy.get(PEC_FILES[:1], **KWARGS).add_step_ir()
    assert cell.append_raw(PEC_FILES) == ["Test25205.csv", "Test25209.csv"]
    _assert_frames_identical(cell, full)


def test_append_raw_skips_recorded_files(loader_reads):
    cell = cellpy.get(PEC_FILES, **KWARGS)
    loader_reads.clear()

    assert cell.append_raw(PEC_FILES) == []
    assert loader_reads == []


def test_append_raw_onto_single_file_cell(full_cell):
    """One raw dialect (#1371): a single-file base appended to equals the full build."""
    cell = cellpy.get(PEC_FILES[0], **KWARGS)

    assert cell.append_raw(PEC_FILES[1:]) == ["Test25205.csv", "Test25209.csv"]

    _assert_frames_identical(cell, full_cell)


def test_single_and_multi_file_raw_have_the_same_dialect(full_cell):
    """One file and several files give the same raw columns and dtypes (#1371)."""
    single = cellpy.get(PEC_FILES[0], **KWARGS)

    assert list(single.data.raw.columns) == list(full_cell.data.raw.columns)
    # The only allowed difference is pd.concat widening an integer column to
    # float where another file holds non-integer values.
    for column in single.data.raw.columns:
        one, many = single.data.raw[column].dtype, full_cell.data.raw[column].dtype
        assert one == many or (one.kind in "iu" and many.kind == "f"), (column, one, many)


def test_append_raw_rejects_changed_recorded_file(tmp_path):
    files = [shutil.copy(f, tmp_path / f.name) for f in PEC_FILES]
    cell = cellpy.get(files[:2], **KWARGS)
    stat = os.stat(files[0])
    os.utime(files[0], (stat.st_atime, stat.st_mtime + 10))

    with pytest.raises(ValueError, match="changed on disk"):
        cell.append_raw(files)


def test_in_memory_merge_limit_points_to_streaming(monkeypatch):
    monkeypatch.setattr(config.reader, "max_raw_files_to_merge", 1)

    with pytest.raises(ValueError, match="build_cellpy_file"):
        cellpy.get(PEC_FILES[:2], **KWARGS)

    cell = cellpy.get(PEC_FILES[0], **KWARGS)
    with pytest.raises(ValueError, match="append_to_cellpy_file"):
        cell.append_raw(PEC_FILES[1:])


def test_append_raw_rejects_legacy_cell():
    cell = cellreader.CellpyCell(native_schema=False)
    with pytest.raises(ValueError, match="native-schema"):
        cell.append_raw(PEC_FILES[0])
