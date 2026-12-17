"""Build PEC exports with two ingest engines and compare the ``.cellpy`` files.

A faster ingest engine is only useful if it gives the same cell. This script
builds each input with ``build_cellpy_file`` once per engine, in a fresh
process (so wall time and peak RSS are the engine's own), and compares the
``raw``, ``steps`` and ``summary`` tables of the results column by column.

An engine is a ``config.reader.chunk_engine`` value (``pandas``, ``polars``,
...) or ``whole`` (no chunks: the whole-file reader). Integers, text and dates
must be equal; floats must agree within ``--rtol`` / ``--atol``. Step means
and standard deviations are merged from chunk statistics, so they can differ
in the last digits; a standard deviation of a large, nearly constant value
(``test_time`` within a short step) loses more digits to cancellation, so
``*_std`` columns are held to ``--std-rtol`` instead.

    # every real fixture export, each file on its own, default engines
    uv run python benchmarks/engine_equivalence.py path/to/pec-fixtures/pec01

    # a synthetic ~1 GiB export, two named engines, all columns
    uv run python benchmarks/engine_equivalence.py --synthetic-mib 1024 \\
        --engines polars pandas --all-columns

    # all files as one campaign cell
    uv run python benchmarks/engine_equivalence.py exports/ --mode campaign

Inputs are ``.csv`` files, ``.csv.zip`` archives (unzipped to a temporary
folder) or folders of those. Exits with status 1 when any comparison fails.
Not part of the pytest suite; ``tests/test_engine_equivalence.py`` runs the
comparison on the committed test files.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TABLES = ("raw", "steps", "summary")
#: rows compared at a time (raw tables can have tens of millions of rows)
SLICE_ROWS = 1_000_000
BUILD_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


@dataclass
class TableReport:
    """How one table of two ``.cellpy`` files compares."""

    table: str
    rows: tuple
    problems: list = field(default_factory=list)
    #: column -> largest relative difference of a float column that passed
    max_rel: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems


def _read_member(path: Path, table: str, workdir: Path) -> Path:
    """Extract ``<table>.parquet`` of the v9 file ``path`` into ``workdir``."""
    target = workdir / f"{path.stem}-{table}.parquet"
    with zipfile.ZipFile(path) as zf:
        with zf.open(f"{table}.parquet") as src, open(target, "wb") as dst:
            while block := src.read(1 << 20):
                dst.write(block)
    return target


def _compare_slice(left, right, report: TableReport, rtol: float, atol: float, offset: int, std_rtol: float) -> None:
    import numpy as np
    import polars as pl

    for name in left.columns:
        if any(name in problem for problem in report.problems):
            continue  # report a column once
        a, b = left.get_column(name), right.get_column(name)
        if a.dtype.is_float() and b.dtype.is_float():
            x, y = a.to_numpy(), b.to_numpy()
            nan_x, nan_y = np.isnan(x), np.isnan(y)
            if not np.array_equal(nan_x, nan_y):
                row = int(np.flatnonzero(nan_x != nan_y)[0]) + offset
                report.problems.append(f"{name}: missing values differ (first at row {row})")
                continue
            x, y = x[~nan_x], y[~nan_y]
            if len(x) == 0:
                continue
            close = np.isclose(x, y, rtol=std_rtol if name.endswith("_std") else rtol, atol=atol)
            scale = np.maximum(np.abs(x), np.abs(y))
            with np.errstate(divide="ignore", invalid="ignore"):
                rel = np.where(scale > 0, np.abs(x - y) / scale, 0.0)
            report.max_rel[name] = max(report.max_rel.get(name, 0.0), float(rel.max()))
            if not close.all():
                row = int(np.flatnonzero(~close)[0])
                report.problems.append(
                    f"{name}: {int((~close).sum())} value(s) differ beyond tolerance "
                    f"(largest relative difference {rel.max():.3g}; e.g. {x[row]!r} vs {y[row]!r})"
                )
        else:
            if a.dtype != b.dtype:
                try:
                    b = b.cast(a.dtype)
                except pl.exceptions.PolarsError:
                    report.problems.append(f"{name}: dtype {a.dtype} vs {b.dtype}")
                    continue
            same = a.eq_missing(b)
            if not same.all():
                row = int(same.not_().arg_true()[0])
                report.problems.append(
                    f"{name}: {int(same.not_().sum())} value(s) differ (first at row {row + offset}: "
                    f"{a[row]!r} vs {b[row]!r})"
                )


def compare_tables(
    left: Path, right: Path, table: str, rtol: float = 1e-9, atol: float = 1e-12, std_rtol: float = 1e-6
) -> TableReport:
    """Compare one table (a parquet file) of two builds, ``SLICE_ROWS`` rows at a time."""
    import polars as pl

    a, b = pl.scan_parquet(left), pl.scan_parquet(right)
    rows = (a.select(pl.len()).collect().item(), b.select(pl.len()).collect().item())
    report = TableReport(table, rows)
    names_a, names_b = a.collect_schema().names(), b.collect_schema().names()
    if names_a != names_b:
        only_a = [n for n in names_a if n not in names_b]
        only_b = [n for n in names_b if n not in names_a]
        if only_a or only_b:
            report.problems.append(f"columns differ: only in first {only_a}, only in second {only_b}")
        else:
            report.problems.append("same columns in a different order")
    schema_a, schema_b = a.collect_schema(), b.collect_schema()
    for name in names_a:
        if name in schema_b and schema_a[name] != schema_b[name]:
            kinds = {schema_a[name].is_float(), schema_b[name].is_float()}
            if kinds != {True}:  # Float32 vs Float64 is compared by value
                report.problems.append(f"{name}: dtype {schema_a[name]} vs {schema_b[name]}")
    if rows[0] != rows[1]:
        report.problems.append(f"row count {rows[0]} vs {rows[1]}")
        return report
    common = [n for n in names_a if n in names_b]
    for offset in range(0, rows[0], SLICE_ROWS):
        left_rows = a.select(common).slice(offset, SLICE_ROWS).collect()
        right_rows = b.select(common).slice(offset, SLICE_ROWS).collect()
        _compare_slice(left_rows, right_rows, report, rtol, atol, offset, std_rtol)
    return report


def compare_cellpy_files(
    left: Path, right: Path, rtol: float = 1e-9, atol: float = 1e-12, std_rtol: float = 1e-6
) -> list:
    """`TableReport` of ``raw``, ``steps`` and ``summary`` of two v9 ``.cellpy`` files."""
    left, right = Path(left), Path(right)
    with tempfile.TemporaryDirectory(prefix="cellpy-compare-") as tmp:
        first, second = Path(tmp) / "first", Path(tmp) / "second"
        first.mkdir()
        second.mkdir()
        reports = []
        for table in TABLES:
            reports.append(
                compare_tables(
                    _read_member(left, table, first),
                    _read_member(right, table, second),
                    table,
                    rtol=rtol,
                    atol=atol,
                    std_rtol=std_rtol,
                )
            )
        return reports


def build(engine: str, files: list, out: Path, mode: str, chunk_rows: int, all_columns: bool) -> dict:
    """Build ``files`` with ``engine`` in a fresh process; wall time and peak RSS."""
    kwargs = dict(BUILD_KWARGS)
    if not all_columns:
        kwargs["passthrough_columns"] = []
    chunks = "None" if engine == "whole" else str(chunk_rows)
    set_engine = "" if engine == "whole" else f"cellpy.config.reader.chunk_engine = {engine!r}"
    script = f"""
import json, resource, time, warnings, logging
warnings.simplefilter("ignore"); logging.disable(logging.CRITICAL)
import cellpy, cellpy.config
from cellpy.readers.streaming import build_cellpy_file
{set_engine}
t0 = time.perf_counter()
build_cellpy_file({[str(f) for f in files]!r}, {str(out)!r}, overwrite=True, mode={mode!r},
                  chunk_rows={chunks}, **{kwargs!r})
print(json.dumps({{"seconds": round(time.perf_counter() - t0, 2),
                  "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}}))
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO)
    if result.returncode:
        lines = result.stderr.strip().splitlines() or [f"exit code {result.returncode}"]
        return {"error": lines[-1]}
    return json.loads(result.stdout.strip().splitlines()[-1])


def collect_inputs(paths: list, workdir: Path) -> list:
    """``.csv`` files from ``paths`` (files or folders); ``.csv.zip`` are unzipped into ``workdir``."""
    found = []
    for path in paths:
        path = Path(path)
        candidates = sorted(path.iterdir()) if path.is_dir() else [path]
        for candidate in candidates:
            if candidate.name.lower().endswith(".csv.zip"):
                with zipfile.ZipFile(candidate) as zf:
                    zf.extractall(workdir)
                found.append(workdir / candidate.name[: -len(".zip")])
            elif candidate.suffix.lower() == ".csv":
                found.append(candidate)
    return found


def _groups(files: list, mode: str) -> list:
    if mode == "each":
        return [[f] for f in files]
    return [files]


def run(args) -> int:
    with tempfile.TemporaryDirectory(prefix="cellpy-equivalence-") as tmp:
        tmp = Path(tmp)
        files = collect_inputs(args.inputs, tmp)
        if args.synthetic_mib:
            try:
                from benchmarks.synthetic_pec import write_synthetic_pec
            except ImportError:  # run as a script
                from synthetic_pec import write_synthetic_pec
            files += write_synthetic_pec(tmp / "synthetic.csv", mib=args.synthetic_mib)
        if not files:
            print("no input files", file=sys.stderr)
            return 2
        build_mode = "campaign" if args.mode == "each" else args.mode
        first, second = args.engines
        failed = 0
        rows = []
        for group in _groups(files, args.mode):
            label = group[0].name if len(group) == 1 else f"{len(group)} files ({args.mode})"
            outs, timings = [], []
            for engine in (first, second):
                out = tmp / f"{engine}.cellpy"
                timings.append(build(engine, group, out, build_mode, args.chunk_rows, args.all_columns))
                outs.append(out)
            errors = [t["error"] for t in timings if "error" in t]
            if errors:
                same_error = len(errors) == 2 and errors[0] == errors[1]
                status = "both fail" if same_error else "BUILD FAILS"
                failed += not same_error
                rows.append((label, timings, status, "; ".join(dict.fromkeys(errors))))
                continue
            reports = compare_cellpy_files(outs[0], outs[1], rtol=args.rtol, atol=args.atol, std_rtol=args.std_rtol)
            bad = [r for r in reports if not r.ok]
            failed += bool(bad)
            detail = "; ".join(f"{r.table}: {' | '.join(r.problems[:3])}" for r in bad)
            rows.append((label, timings, "DIFFERENT" if bad else "same", detail))
            for out in outs:
                out.unlink(missing_ok=True)
        _print_report(rows, first, second)
        return 1 if failed else 0


def _print_report(rows: list, first: str, second: str) -> None:
    print(f"| file | {first} s / MiB | {second} s / MiB | speed-up | result |")
    print("| --- | --- | --- | --- | --- |")
    total = [0.0, 0.0]
    for label, timings, status, detail in rows:
        cells = []
        for i, t in enumerate(timings):
            if "error" in t:
                cells.append("error")
            else:
                cells.append(f"{t['seconds']} / {t['peak_rss_mib']}")
                total[i] += t["seconds"]
        ok = all("error" not in t for t in timings) and timings[1]["seconds"] > 0
        speed = f"{timings[0]['seconds'] / timings[1]['seconds']:.1f}x" if ok else ""
        print(f"| {label} | {cells[0]} | {cells[1]} | {speed} | {status} |")
        if detail:
            print(f"|   | {detail} | | | |")
    if len(rows) > 1 and total[1] > 0:
        print(f"| total | {total[0]:.1f} | {total[1]:.1f} | {total[0] / total[1]:.1f}x | |")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("inputs", nargs="*", type=Path, help="csv / csv.zip files or folders")
    parser.add_argument(
        "--engines",
        nargs=2,
        default=["pandas", "polars"],
        metavar=("FIRST", "SECOND"),
        help="chunk_engine values or 'whole' (default: pandas polars; FIRST is the reference)",
    )
    parser.add_argument(
        "--mode",
        choices=["each", "campaign", "continuation"],
        default="each",
        help="each file on its own (default), or all files in one build",
    )
    parser.add_argument("--chunk-rows", type=int, default=200_000)
    parser.add_argument("--all-columns", action="store_true", help="keep passthrough columns (default: core only)")
    parser.add_argument("--synthetic-mib", type=float, help="also compare a synthetic export of this size")
    parser.add_argument("--rtol", type=float, default=1e-9)
    parser.add_argument("--atol", type=float, default=1e-12)
    parser.add_argument("--std-rtol", type=float, default=1e-6, help="relative tolerance of *_std columns")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
