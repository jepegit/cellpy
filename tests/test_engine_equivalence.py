"""The ingest-engine comparison of ``benchmarks/engine_equivalence.py``.

The comparison is the safety net for a faster ingest engine: it must find a
changed value, a changed dtype and a missing column, and must pass two
engines that give the same cell.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import polars as pl
import pytest

import cellpy.config as config
from benchmarks.engine_equivalence import compare_cellpy_files, compare_tables
from cellpy.readers.streaming import build_cellpy_file

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True, passthrough_columns=[])


def _parquet(path: Path, **columns) -> Path:
    pl.DataFrame(columns).write_parquet(path)
    return path


def test_equal_tables_pass(tmp_path):
    a = _parquet(tmp_path / "a.parquet", x=[1, 2, 3], y=[0.1, 0.2, None], s=["a", "b", None])
    report = compare_tables(a, a, "raw")
    assert report.ok, report.problems


def test_float_within_tolerance_passes(tmp_path):
    a = _parquet(tmp_path / "a.parquet", y=[1.0, 2.0])
    b = _parquet(tmp_path / "b.parquet", y=[1.0, 2.0 * (1 + 1e-12)])
    assert compare_tables(a, b, "steps").ok


@pytest.mark.parametrize(
    "second, expected",
    [
        (dict(x=[1, 2, 4], y=[0.1, 0.2, 0.3]), "x: 1 value(s) differ"),
        (dict(x=[1, 2, 3], y=[0.1, 0.2, 0.31]), "y: 1 value(s) differ beyond tolerance"),
        (dict(x=[1, 2, 3], y=[0.1, 0.2, None]), "y: missing values differ"),
        (dict(x=[1, 2, 3]), "only in first ['y']"),
        (dict(x=[1, 2], y=[0.1, 0.2]), "row count 3 vs 2"),
        (dict(x=["1", "2", "3"], y=[0.1, 0.2, 0.3]), "x: dtype Int64 vs String"),
    ],
)
def test_differences_are_found(tmp_path, second, expected):
    a = _parquet(tmp_path / "a.parquet", x=[1, 2, 3], y=[0.1, 0.2, 0.3])
    b = _parquet(tmp_path / "b.parquet", **second)
    report = compare_tables(a, b, "raw")
    assert any(expected in problem for problem in report.problems), report.problems


def test_chunk_engines_build_the_same_cell(tmp_path, monkeypatch):
    outs = []
    for engine in ("pandas", "polars"):
        monkeypatch.setattr(config.reader, "chunk_engine", engine, raising=False)
        out = tmp_path / f"{engine}.cellpy"
        build_cellpy_file([DATA / "pec.csv"], out, chunk_rows=700, **PEC_KWARGS)
        outs.append(out)
    reports = compare_cellpy_files(*outs)
    assert [r.table for r in reports] == ["raw", "steps", "summary"]
    assert all(r.rows[0] > 0 for r in reports)
    assert all(r.ok for r in reports), [r.problems for r in reports]


def test_a_changed_raw_value_is_found(tmp_path):
    out = tmp_path / "cell.cellpy"
    build_cellpy_file([DATA / "pec.csv"], out, chunk_rows=700, **PEC_KWARGS)
    changed = tmp_path / "changed.cellpy"
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(changed, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "raw.parquet":
                (tmp_path / "raw.parquet").write_bytes(data)
                raw = pl.read_parquet(tmp_path / "raw.parquet")
                name = next(c for c in raw.columns if raw[c].dtype == pl.Float64)
                raw = raw.with_columns(
                    pl.when(pl.int_range(pl.len()) == 5).then(pl.col(name) + 1).otherwise(pl.col(name)).alias(name)
                )
                raw.write_parquet(tmp_path / "raw.parquet")
                data = (tmp_path / "raw.parquet").read_bytes()
            dst.writestr(item, data)
    raw_report = compare_cellpy_files(out, changed)[0]
    assert not raw_report.ok
    assert f"{name}: 1 value(s) differ" in raw_report.problems[0]
