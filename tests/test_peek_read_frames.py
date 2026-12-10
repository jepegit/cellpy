"""Essential tests for ``cellpy.peek`` and ``cellpy.read_frames`` (v9 partial load)."""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy.readers import cellreader
from cellpy.readers.cellpy_file import v9 as cellpy_file_v9
from cellpy.readers.cellpy_file.format import (
    V9_RAW_PARQUET,
    V9_SUMMARY_PARQUET,
)
from cellpy.readers.data_structures import Data


def _make_mini_v9(path: Path) -> Path:
    """Small generated v9 file (no private fixtures)."""
    raw = pd.DataFrame(
        {
            "data_point": range(20),
            "test_time": [float(i) for i in range(20)],
            "step_time": [float(i % 5) for i in range(20)],
            "cycle_index": [i // 5 + 1 for i in range(20)],
            "step_index": [i % 5 + 1 for i in range(20)],
            "current": [0.1] * 20,
            "voltage": [3.0 + 0.01 * i for i in range(20)],
            "charge_capacity": [0.01 * i for i in range(20)],
            "discharge_capacity": [0.0] * 20,
        }
    )
    steps = pd.DataFrame(
        {
            "cycle": [1, 1, 2, 2, 3, 3, 4, 4, 5, 5],
            "step": [1, 2] * 5,
            "step_time": [1.0] * 10,
            "current": [0.1] * 10,
            "voltage": [3.1] * 10,
        }
    )
    summary = pd.DataFrame(
        {
            "cycle_index": [1, 2, 3, 4, 5],
            "discharge_capacity": [1.0, 0.9, 0.8, 0.7, 0.6],
            "charge_capacity": [1.1, 1.0, 0.9, 0.8, 0.7],
            "coulombic_efficiency": [0.91, 0.90, 0.89, 0.88, 0.87],
        }
    )
    cell = cellreader.CellpyCell()
    cell.data = Data()
    cell.data.raw = raw
    cell.data.steps = steps
    cell.data.summary = summary
    cell.data.meta_common.cell_name = "peek_read_frames_mini"
    cell.save(path, overwrite=True)
    return path


@pytest.fixture
def mini_v9(tmp_path):
    return _make_mini_v9(tmp_path / "mini.cellpy")


@pytest.mark.essential
def test_peek_reports_meta_frames_and_sizes(mini_v9):
    manifest = cellpy.peek(mini_v9)
    assert manifest.cellpy_file_version == 9
    assert manifest.tests["0"]["cell_name"] == "peek_read_frames_mini"
    assert "mass" in manifest.cell
    assert set(manifest.frames) >= {"raw", "steps", "summary"}
    assert "cycle_num" in manifest.columns["summary"]
    assert manifest.num_rows["summary"] == 5
    assert manifest.cycle_count == 5
    assert manifest.member_sizes[V9_SUMMARY_PARQUET] > 0
    assert manifest.member_sizes[V9_RAW_PARQUET] > manifest.member_sizes[V9_SUMMARY_PARQUET]
    as_dict = manifest.as_dict()
    assert as_dict["cycle_count"] == 5
    assert cellpy.peek(mini_v9).path == str(mini_v9)


@pytest.mark.essential
def test_peek_does_not_decode_parquet_bodies(mini_v9, monkeypatch):
    def _boom(*_a, **_k):
        raise AssertionError("parquet body must not be decoded by peek")

    monkeypatch.setattr(cellpy_file_v9, "_read_parquet_member", _boom)
    manifest = cellpy.peek(mini_v9)
    assert manifest.cycle_count == 5


@pytest.mark.essential
def test_read_frames_summary_matches_full_load(mini_v9):
    full = cellpy.get(mini_v9, load_raw=False)
    partial = cellpy.read_frames(mini_v9, frames=("summary",))
    assert list(partial.data.summary.columns) == list(full.data.summary.columns)
    pd.testing.assert_frame_equal(
        partial.data.summary.reset_index(drop=True),
        full.data.summary.reset_index(drop=True),
        check_dtype=False,
    )
    assert len(partial.data.steps) == 0
    assert len(partial.data.raw) == 0


@pytest.mark.essential
def test_read_frames_summary_does_not_open_steps_or_raw(mini_v9, monkeypatch):
    opened: list[str] = []
    real = cellpy_file_v9._read_parquet_member

    def _track(zf, name, **kwargs):
        opened.append(name)
        return real(zf, name, **kwargs)

    monkeypatch.setattr(cellpy_file_v9, "_read_parquet_member", _track)
    # Also guard the empty-raw schema path.
    monkeypatch.setattr(
        cellpy_file_v9,
        "_empty_raw_member",
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError("raw schema must not be read for summary-only")
        ),
    )
    cell = cellpy.read_frames(mini_v9, frames=("summary",))
    assert opened == [V9_SUMMARY_PARQUET]
    assert len(cell.data.summary) == 5


@pytest.mark.essential
def test_read_frames_column_projection(mini_v9):
    cell = cellpy.read_frames(
        mini_v9,
        frames=("summary",),
        columns=["cycle_num", "discharge_capacity"],
    )
    assert set(cell.data.summary.columns) == {"cycle_num", "discharge_capacity", "test_id"}
    assert list(cell.data.summary["discharge_capacity"]) == [1.0, 0.9, 0.8, 0.7, 0.6]


@pytest.mark.essential
def test_read_frames_cycle_selection(mini_v9):
    cell = cellpy.read_frames(mini_v9, frames=("summary",), cycles=[2, 4])
    assert list(cell.data.summary["cycle_num"]) == [2, 4]
    cell2 = cellpy.read_frames(mini_v9, frames=("summary",), cycles=range(3, 5))
    assert list(cell2.data.summary["cycle_num"]) == [3, 4]


@pytest.mark.essential
def test_read_frames_accepts_cycle_alias_in_columns(mini_v9):
    cell = cellpy.read_frames(
        mini_v9, frames=("summary",), columns=["cycle", "charge_capacity"]
    )
    assert "cycle_num" in cell.data.summary.columns
    assert "charge_capacity" in cell.data.summary.columns


@pytest.mark.essential
def test_read_frames_steps_and_summary(mini_v9):
    cell = cellpy.read_frames(mini_v9, frames=("summary", "steps"))
    assert len(cell.data.summary) == 5
    assert len(cell.data.steps) == 10
    assert len(cell.data.raw) == 0


@pytest.mark.essential
def test_read_frames_rejects_hdf5_and_bad_frames(mini_v9, tmp_path):
    with pytest.raises(ValueError, match="unknown frame"):
        cellpy.read_frames(mini_v9, frames=("nope",))
    # Non-zip path
    other = tmp_path / "not.zip"
    other.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="v9"):
        cellpy.read_frames(other, frames=("summary",))


@pytest.mark.essential
def test_read_frames_microbench_note(tmp_path):
    """Timing note for the PR: summary-only should beat full load_raw=False.

    Inflates raw so the zip is larger while summary stays tiny; asserts the
    partial path stays competitive (best-effort on a busy CI box).
    """
    heavy = tmp_path / "heavy.cellpy"
    n = 80_000
    raw = pd.DataFrame(
        {
            "data_point": range(n),
            "test_time": [float(i) for i in range(n)],
            "step_time": [0.0] * n,
            "cycle_index": [i // 100 + 1 for i in range(n)],
            "step_index": [1] * n,
            "current": [0.1] * n,
            "voltage": [3.0] * n,
            "charge_capacity": [0.0] * n,
            "discharge_capacity": [0.0] * n,
        }
    )
    steps = pd.DataFrame(
        {
            "cycle": list(range(1, 201)) * 4,
            "step": [1, 2, 3, 4] * 200,
            "step_time": [1.0] * 800,
            "current": [0.1] * 800,
            "voltage": [3.1] * 800,
        }
    )
    summary = pd.DataFrame(
        {
            "cycle_index": list(range(1, 201)),
            "discharge_capacity": [1.0 - i * 0.001 for i in range(200)],
            "charge_capacity": [1.1 - i * 0.001 for i in range(200)],
            "coulombic_efficiency": [0.9] * 200,
        }
    )
    cell = cellreader.CellpyCell()
    cell.data = Data()
    cell.data.raw = raw
    cell.data.steps = steps
    cell.data.summary = summary
    cell.data.meta_common.cell_name = "heavy_partial"
    cell.save(heavy, overwrite=True)

    t0 = time.perf_counter()
    cellpy.get(heavy, load_raw=False)
    full_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    cellpy.read_frames(heavy, frames=("summary",))
    partial_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    cellpy.peek(heavy)
    peek_s = time.perf_counter() - t0

    # Soft check: partial should not be much slower than full (skips steps).
    assert partial_s < full_s * 2.5 or partial_s < 0.5
    assert peek_s < full_s * 2.5 or peek_s < 0.5
    print(
        f"microbench heavy={heavy.stat().st_size / 1e6:.2f}MiB "
        f"load_raw=False={full_s:.4f}s read_frames(summary)={partial_s:.4f}s "
        f"peek={peek_s:.4f}s"
    )
