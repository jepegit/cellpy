"""Peak RSS of a many-file cell: in-memory merge vs ``build_cellpy_file`` (#1226).

Generates ``--files`` synthetic continuation files (each ``--copies`` × the
rows of ``testdata/data/neware_uio.csv``, cycles and data points continuing)
and runs each workload in a fresh process, reporting peak RSS (Linux
``ru_maxrss``) and wall time. Not part of the pytest suite.

    uv run python benchmarks/streaming_build_rss.py --files 20 --copies 20
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NEWARE = REPO / "testdata" / "data" / "neware_uio.csv"
KWARGS = dict(instrument="neware_txt", model="UIO", mass=1.0, testing=True)

WORKLOADS = {
    "single_file": "c = cellpy.get(files[0], **kw); c.save(out)",
    "in_memory": "c = cellpy.get(files[0], **kw)\nfor f in files[1:]: c.append_raw([f])\nc.save(out)",
    "streaming": "build_cellpy_file(files, out, overwrite=True, **kw)",
    "streaming_append_one": "append_to_cellpy_file(out_streaming, files_plus_one)",
    "in_memory_campaign": (
        "c = cellpy.get(files[0], **kw)\nfor f in files[1:]: c.merge(cellpy.get(f, **kw), mode='campaign')\nc.save(out)"
    ),
    "streaming_campaign": "build_cellpy_file(files, out, mode='campaign', overwrite=True, **kw)",
}


def make_files(workdir: Path, n_files: int, copies: int) -> list:
    lines = NEWARE.read_text(encoding="utf-8").splitlines()
    header, rows = lines[0], [line.split(",") for line in lines[1:] if line]
    n_rows = len(rows)
    n_cycles = max(int(r[1]) for r in rows)
    block = []
    for j in range(copies):
        for r in rows:
            block.append(",".join([str(int(r[0]) + j * n_rows), str(int(r[1]) + j * n_cycles), *r[2:]]))
    text = "\n".join([header, *block]) + "\n"
    files = []
    for i in range(n_files + 1):
        path = workdir / f"synthetic_{i:03d}.csv"
        path.write_text(text, encoding="utf-8")
        files.append(path)
    return files


def run(name: str, files: list, workdir: Path) -> dict:
    script = f"""
import json, resource, time, warnings
warnings.simplefilter("ignore")
import logging; logging.disable(logging.CRITICAL)
import cellpy
from cellpy.readers.streaming import build_cellpy_file, append_to_cellpy_file
files = {[str(f) for f in files[:-1]]!r}
files_plus_one = {[str(f) for f in files]!r}
kw = {KWARGS!r}
out = {str(workdir / f"{name}.cellpy")!r}
out_streaming = {str(workdir / "streaming.cellpy")!r}
t0 = time.time()
{WORKLOADS[name]}
print(json.dumps({{"seconds": round(time.time() - t0, 1),
                  "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)}}))
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO)
    if result.returncode:
        return {"error": result.stderr.strip().splitlines()[-1]}
    return json.loads(result.stdout.strip().splitlines()[-1])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--files", type=int, default=20)
    parser.add_argument("--copies", type=int, default=20)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        files = make_files(workdir, args.files, args.copies)
        size = sum(f.stat().st_size for f in files[:-1]) / 2**20
        print(f"{args.files} files x {args.copies * 9065} rows, {size:.0f} MiB of CSV")
        for name in WORKLOADS:
            print(f"{name:>22}: {run(name, files, workdir)}")


if __name__ == "__main__":
    main()
