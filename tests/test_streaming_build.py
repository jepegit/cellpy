"""Bounded-memory build / append of v9 ``.cellpy`` files (#1226).

Oracles: the in-memory paths the streaming builder folds with. Continuation
mode must match ``cellpy.get(f1)`` + ``append_raw([f2, ...])`` (and, for steps
and summary, a multi-file ``cellpy.get``); campaign mode must match
``merge(cellpy.get(f), mode="campaign")`` per file. Frames are compared after a
save / load round trip on both sides.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy.readers import streaming
from cellpy.readers.instruments import neware_txt
from cellpy.readers.streaming import append_to_cellpy_file, build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_FILES = [DATA / "pec_multiple_tests" / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)
NEWARE = DATA / "neware_uio.csv"
NEWARE_KWARGS = dict(instrument="neware_txt", model="UIO", mass=1.0, testing=True)
ARBIN_FILES = [DATA / "20160805_test001_45_cc_01.res", DATA / "20160805_test001_45_cc_02.res"]
ARBIN_KWARGS = dict(instrument="arbin_res", mass=1.0, testing=True)


def _split_text_file(src: Path, dst_dir: Path, cuts, header_lines=1) -> list:
    """Write ``src``'s data rows split at ``cuts`` (row positions) as separate files."""
    lines = src.read_text(encoding="utf-8").splitlines(keepends=True)
    header, rows = lines[:header_lines], lines[header_lines:]
    bounds = [0, *cuts, len(rows)]
    files = []
    for i, (start, stop) in enumerate(zip(bounds[:-1], bounds[1:])):
        dst = dst_dir / f"{src.stem}_part{i}{src.suffix}"
        dst.write_text("".join(header + rows[start:stop]), encoding="utf-8")
        files.append(dst)
    return files


@pytest.fixture(scope="module")
def neware_parts(tmp_path_factory):
    """``neware_uio.csv`` cut mid-cycle / mid-step into three continuation files."""
    return _split_text_file(NEWARE, tmp_path_factory.mktemp("neware_parts"), cuts=(2500, 6100))


@pytest.fixture(params=["pec", "neware", "arbin"])
def continuation_case(request, neware_parts):
    if request.param == "pec":
        return PEC_FILES, PEC_KWARGS
    if request.param == "arbin":
        if shutil.which("mdb-export") is None and os.name != "nt":
            pytest.skip("reading Arbin .res needs mdbtools")
        return ARBIN_FILES, ARBIN_KWARGS
    return neware_parts, NEWARE_KWARGS


def _reloaded(cell, path):
    cell.save(path)
    return cellpy.get(path, testing=True)


def _assert_same_frames(left, right, frames=("raw", "steps", "summary"), check_dtype=True):
    for name in frames:
        pd.testing.assert_frame_equal(
            getattr(left.data, name), getattr(right.data, name), obj=name, check_dtype=check_dtype
        )


def _in_memory_continuation(files, kwargs):
    cell = cellpy.get(files[0], **kwargs)
    cell.append_raw(files[1:])
    return cell


def test_build_continuation_matches_append_raw(continuation_case, tmp_path):
    files, kwargs = continuation_case
    out = build_cellpy_file(files, tmp_path / "streamed.cellpy", **kwargs)
    expected = _reloaded(_in_memory_continuation(files, kwargs), tmp_path / "in_memory.cellpy")
    built = cellpy.get(out, testing=True)
    _assert_same_frames(built, expected)
    assert [f.name for f in built.data.raw_data_files] == [Path(f).name for f in files]
    assert built.data.raw_data_files_length == expected.data.raw_data_files_length


def test_build_continuation_steps_and_summary_match_multi_file_get(continuation_case, tmp_path):
    files, kwargs = continuation_case
    built = cellpy.get(build_cellpy_file(files, tmp_path / "streamed.cellpy", **kwargs), testing=True)
    full = _reloaded(cellpy.get(files, **kwargs), tmp_path / "full.cellpy")
    # A multi-file get reads raw with the legacy loader (integer widths can
    # differ) and sorts all step rows by test time, which interleaves files
    # that share a start time (the two Arbin files); compare steps by key.
    keys = ["test_id", "cycle_num", "step_num"]
    for cell in (built, full):
        cell.data.steps = cell.data.steps.sort_values(keys).reset_index(drop=True)
    _assert_same_frames(built, full, frames=("steps", "summary"), check_dtype=False)


def test_build_campaign_matches_merge(tmp_path):
    out = build_cellpy_file(PEC_FILES, tmp_path / "campaign.cellpy", mode="campaign", **PEC_KWARGS)
    merged = cellpy.get(PEC_FILES[0], **PEC_KWARGS)
    for f in PEC_FILES[1:]:
        merged.merge(cellpy.get(f, **PEC_KWARGS), mode="campaign")
    expected = _reloaded(merged, tmp_path / "in_memory.cellpy")
    built = cellpy.get(out, testing=True)
    _assert_same_frames(built, expected)
    assert sorted(built.data.raw["test_id"].unique()) == [0, 1, 2]
    assert built.data.tests.test_ids == expected.data.tests.test_ids


@pytest.mark.parametrize("mode", ["continuation", "campaign"])
def test_build_pec_without_passthrough_columns(tmp_path, mode):
    """``passthrough_columns=[]`` reaches every file (append_raw reuses the loader)."""
    full = cellpy.get(build_cellpy_file(PEC_FILES, tmp_path / "full.cellpy", mode=mode, **PEC_KWARGS), testing=True)
    slim_path = build_cellpy_file(PEC_FILES, tmp_path / "slim.cellpy", mode=mode, passthrough_columns=[], **PEC_KWARGS)
    slim = cellpy.get(slim_path, testing=True)
    columns = list(slim.data.raw.columns)
    assert len(columns) < len(full.data.raw.columns)
    pd.testing.assert_frame_equal(slim.data.raw, full.data.raw[columns])
    _assert_same_frames(slim, full, frames=("steps", "summary"))


@pytest.fixture
def neware_reads(monkeypatch):
    """File names the Neware loader reads from here on."""
    reads = []
    original = neware_txt.DataLoader.loader

    def spy(self, file_name, *args, **kwargs):
        reads.append(Path(str(file_name)).name)
        return original(self, file_name, *args, **kwargs)

    monkeypatch.setattr(neware_txt.DataLoader, "loader", spy)
    return reads


def test_append_to_cellpy_file_reads_only_new_files(neware_parts, neware_reads, tmp_path):
    target = build_cellpy_file(neware_parts[:1], tmp_path / "cell.cellpy", **NEWARE_KWARGS)
    neware_reads.clear()

    appended = append_to_cellpy_file(target, neware_parts)

    assert appended == [f.name for f in neware_parts[1:]]
    assert neware_reads == appended
    expected = _reloaded(_in_memory_continuation(neware_parts, NEWARE_KWARGS), tmp_path / "in_memory.cellpy")
    _assert_same_frames(cellpy.get(target, testing=True), expected)

    stamp = os.stat(target).st_mtime_ns
    assert append_to_cellpy_file(target, neware_parts) == []
    assert os.stat(target).st_mtime_ns == stamp


def test_append_to_cellpy_file_campaign_to_new_path(tmp_path):
    base = build_cellpy_file(PEC_FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    out = tmp_path / "grown.cellpy"

    appended = append_to_cellpy_file(base, PEC_FILES, mode="campaign", out=out, **PEC_KWARGS)

    assert appended == [f.name for f in PEC_FILES[1:]]
    built = build_cellpy_file(PEC_FILES, tmp_path / "built.cellpy", mode="campaign", **PEC_KWARGS)
    expected = cellpy.get(built, testing=True)
    _assert_same_frames(cellpy.get(out, testing=True), expected)
    assert len(cellpy.get(base, testing=True).data.raw_data_files) == 1


def test_append_to_cellpy_file_rejects_changed_recorded_file(tmp_path):
    files = [shutil.copy(f, tmp_path / f.name) for f in PEC_FILES]
    target = build_cellpy_file(files[:2], tmp_path / "cell.cellpy", **PEC_KWARGS)
    with open(files[1], "a", encoding="utf-8") as fh:
        fh.write("\n")
    with pytest.raises(ValueError, match="changed on disk"):
        append_to_cellpy_file(target, files)


def test_load_raw_false_reads_frames_but_not_raw_rows(neware_parts, tmp_path):
    path = build_cellpy_file(neware_parts, tmp_path / "cell.cellpy", **NEWARE_KWARGS)
    full = cellpy.get(path, testing=True)

    light = cellpy.get(path, load_raw=False, testing=True)

    assert len(light.data.raw) == 0
    assert list(light.data.raw.columns) == list(full.data.raw.columns)
    _assert_same_frames(light, full, frames=("steps", "summary"))

    light.data.meta_common.mass = 2.5
    light.save(tmp_path / "resaved.cellpy")
    resaved = cellpy.get(tmp_path / "resaved.cellpy", testing=True)
    _assert_same_frames(resaved, full, frames=("raw", "steps"))
    assert resaved.data.meta_common.mass == 2.5
    with pytest.raises(ValueError, match="load_raw=False"):
        light.save(tmp_path / "resaved.h5")
    with pytest.raises(ValueError, match="append_to_cellpy_file"):
        light.append_raw(NEWARE)


def test_build_keeps_raw_in_memory_bounded(tmp_path, monkeypatch):
    """Twelve multi-cycle files: the cell never holds much more than one file's rows."""
    files = [shutil.copy(NEWARE, tmp_path / f"neware_{i:02d}.csv") for i in range(12)]
    held = []
    original = streaming._RawSpool._keep

    def spy(self, cell, raw, keep_tail):
        held.append(len(raw))
        return original(self, cell, raw, keep_tail)

    monkeypatch.setattr(streaming._RawSpool, "_keep", spy)

    built = cellpy.get(build_cellpy_file(files, tmp_path / "cell.cellpy", **NEWARE_KWARGS), testing=True)

    one_file = len(cellpy.get(NEWARE, **NEWARE_KWARGS).data.raw)
    assert len(built.data.raw) == 12 * one_file
    assert max(held) < 1.25 * one_file
    expected = _reloaded(_in_memory_continuation(files, NEWARE_KWARGS), tmp_path / "in_memory.cellpy")
    _assert_same_frames(built, expected)


def test_build_refuses_existing_target_and_bad_arguments(tmp_path):
    target = build_cellpy_file(PEC_FILES[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    with pytest.raises(FileExistsError):
        build_cellpy_file(PEC_FILES, target, **PEC_KWARGS)
    with pytest.raises(ValueError, match="unknown mode"):
        build_cellpy_file(PEC_FILES, tmp_path / "x.cellpy", mode="stack", **PEC_KWARGS)
    with pytest.raises(ValueError, match="step_kwargs"):
        build_cellpy_file(PEC_FILES, tmp_path / "x.cellpy", step_kwargs={"usteps": True}, **PEC_KWARGS)
    build_cellpy_file(PEC_FILES, target, overwrite=True, **PEC_KWARGS)
    assert len(cellpy.get(target, testing=True).data.raw_data_files) == 3
