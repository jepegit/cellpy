"""Write large synthetic PEC csv exports for ingest tests and benchmarks (#1314).

Big cycler exports are too large (and often private) to keep in git, so this
script makes them on demand from the small committed ``testdata/data/pec.csv``.
The data rows of the source are written again and again ("copies"); in each
copy the cycle number, the total time and the real time continue from the
copy before, so the result reads like one long test. Several files are
written as continuation files of one test.

Make a ~1 GiB file::

    uv run python benchmarks/synthetic_pec.py /tmp/pec_1g.csv --mib 1024

Make a three-file cell (continuation files, ~500 MiB each)::

    uv run python benchmarks/synthetic_pec.py /tmp/cell.csv --mib 500 --files 3

From Python (tests use this with a small ``copies``)::

    from benchmarks.synthetic_pec import write_synthetic_pec
    paths = write_synthetic_pec(tmp_path / "pec.csv", copies=5)
"""

from __future__ import annotations

import argparse
import datetime as dt
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO / "testdata" / "data" / "pec.csv"
HEADER_START = "Test,Cell,"
REAL_TIME_FORMAT = "%m/%d/%Y %H:%M:%S"


@dataclass
class _Source:
    """The parsed source export: preamble lines and split data rows."""

    preamble: list
    rows: list
    cycle: int  # column index of "Cycle"
    total_time: int  # column index of "Total Time (Seconds)"
    real_time: int  # column index of "Real Time"
    cycles_per_copy: int
    seconds_per_copy: float
    real_times: list  # parsed "Real Time" of each row (None when empty)

    @property
    def bytes_per_copy(self) -> int:
        return sum(len(",".join(row)) + 1 for row in self.rows)


def _read_source(src: Path) -> _Source:
    preamble, rows = [], []
    with open(src, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            preamble.append(line)
            if line.startswith(HEADER_START):
                break
        else:
            raise ValueError(f"{src}: no PEC data header (a line starting with {HEADER_START!r})")
        for line in fh:
            if line.strip(", \r\n"):
                rows.append(line.rstrip("\r\n").split(","))
    header = preamble[-1].rstrip("\r\n").split(",")
    cycle = header.index("Cycle")
    total_time = header.index("Total Time (Seconds)")
    real_time = header.index("Real Time")
    try:
        real_times = [dt.datetime.strptime(r[real_time], REAL_TIME_FORMAT) if r[real_time] else None for r in rows]
    except ValueError:  # another date format: leave the real time as it is
        real_times = [None] * len(rows)
    known = [t for t in real_times if t is not None]
    last_total = max(float(r[total_time]) for r in rows)
    # one extra sample interval between copies, so time keeps increasing
    gap = float(rows[1][total_time]) - float(rows[0][total_time]) if len(rows) > 1 else 1.0
    return _Source(
        preamble=preamble,
        rows=rows,
        cycle=cycle,
        total_time=total_time,
        real_time=real_time,
        cycles_per_copy=max(int(r[cycle]) for r in rows) + 1,
        seconds_per_copy=max(last_total, (max(known) - min(known)).total_seconds() if known else 0) + gap,
        real_times=real_times,
    )


def _write_copy(out, src: _Source, copy: int, clock_copy: int, cycle_length: int = 1) -> None:
    """Write the source rows once, shifted to be copy number ``copy`` of its file.

    Cycle numbers and total time follow ``copy`` (each file starts again,
    as continuation exports do); the real time follows ``clock_copy``, the
    copy number counted over all files. With ``cycle_length > 1`` that many
    consecutive source cycles share one cycle number, making long cycles (the
    steps repeat inside the cycle).
    """
    cycle_shift = copy * src.cycles_per_copy
    seconds = copy * src.seconds_per_copy
    delta = dt.timedelta(seconds=clock_copy * src.seconds_per_copy)
    lines = []
    for row, real_time in zip(src.rows, src.real_times):
        cells = list(row)
        cells[src.cycle] = str((int(cells[src.cycle]) + cycle_shift) // cycle_length)
        cells[src.total_time] = f"{float(cells[src.total_time]) + seconds:.3f}"
        if real_time is not None:
            cells[src.real_time] = (real_time + delta).strftime(REAL_TIME_FORMAT)
        lines.append(",".join(cells))
    out.write("\n".join(lines))
    out.write("\n")


def write_synthetic_pec(
    dst: Path,
    *,
    copies: int | None = None,
    mib: float | None = None,
    files: int = 1,
    cycle_length: int = 1,
    src: Path = DEFAULT_SOURCE,
) -> list:
    """Write ``files`` synthetic PEC exports and return their paths.

    Give either ``copies`` (source data rows per file) or ``mib`` (approximate
    size of each file). With ``files > 1`` the files are named
    ``<stem>_000.csv``, ``<stem>_001.csv``, ... and are the continuation
    files of one test: cycle numbers and total time start again in each file
    (cellpy continues them), the real time keeps increasing.
    """
    if (copies is None) == (mib is None):
        raise ValueError("give exactly one of copies or mib")
    dst = Path(dst)
    source = _read_source(Path(src))
    if copies is None:
        copies = max(1, round(mib * 2**20 / source.bytes_per_copy))
    paths = [dst] if files == 1 else [dst.with_name(f"{dst.stem}_{i:03d}{dst.suffix}") for i in range(files)]
    for i, path in enumerate(paths):
        with open(path, "w", encoding="utf-8", newline="") as out:
            out.writelines(source.preamble)
            for copy in range(copies):
                _write_copy(out, source, copy, i * copies + copy, cycle_length)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dst", type=Path, help="output csv path")
    size = parser.add_mutually_exclusive_group(required=True)
    size.add_argument("--mib", type=float, help="approximate size of each file in MiB")
    size.add_argument("--copies", type=int, help="number of copies of the source data rows per file")
    parser.add_argument("--files", type=int, default=1, help="number of continuation files (default 1)")
    parser.add_argument("--cycle-length", type=int, default=1, help="source cycles merged into one cycle (default 1)")
    parser.add_argument("--src", type=Path, default=DEFAULT_SOURCE, help="source PEC export")
    args = parser.parse_args()
    for path in write_synthetic_pec(
        args.dst, copies=args.copies, mib=args.mib, files=args.files, cycle_length=args.cycle_length, src=args.src
    ):
        print(f"{path}: {path.stat().st_size / 2**20:.0f} MiB")


if __name__ == "__main__":
    main()
