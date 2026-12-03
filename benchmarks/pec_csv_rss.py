"""Peak RSS of loading one PEC csv export: ``cellpy.get`` and ``build_cellpy_file``.

Runs each workload in a fresh process and reports peak RSS (Linux
``ru_maxrss``), the multiplier over the file size, wall time and the size of
the written ``.cellpy`` file. The ``*_core`` workloads pass
``passthrough_columns=[]`` (core columns only); ``chunked_<n>`` builds read the
file ``n`` rows at a time (``chunk_rows=n``). Not part of the pytest suite;
commercial exports are private, so pass your own file.

    uv run python benchmarks/pec_csv_rss.py path/to/Test17868.csv
    uv run python benchmarks/pec_csv_rss.py path/to/Test17868.csv --repeat 4 \\
        --chunk-rows 200000 50000 --only build_core chunked

``--repeat 4`` measures a synthetic export with the data rows written four
times, cycle numbers continuing. A whole-file ``get`` or ``build`` (all
columns) of such a file needs more than 10 GiB; leave them out with ``--only``
on a smaller machine.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_FILE = REPO / "testdata" / "data" / "pec.csv"
KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)

WORKLOADS = {
    "get": "cellpy.get(path, **kw)",
    "get_core": "cellpy.get(path, passthrough_columns=[], **kw)",
    "build": "build_cellpy_file([path], out, overwrite=True, **kw)",
    "build_core": "build_cellpy_file([path], out, overwrite=True, passthrough_columns=[], **kw)",
}
CHUNKED = "build_cellpy_file([path], out, overwrite=True, chunk_rows={n}, {extra}**kw)"


def workloads(chunk_rows: list) -> dict:
    found = dict(WORKLOADS)
    for n in chunk_rows:
        found[f"chunked_{n}"] = CHUNKED.format(n=n, extra="")
        found[f"chunked_{n}_core"] = CHUNKED.format(n=n, extra="passthrough_columns=[], ")
    return found


def repeated(src: Path, dst: Path, times: int) -> Path:
    """``src`` with its data rows written ``times`` times, cycle numbers continuing."""
    with open(src, encoding="utf-8", errors="replace") as fh:
        lines = iter(fh)
        preamble = []
        for line in lines:
            preamble.append(line)
            if line.startswith("Test,Cell,"):
                break
        cycle = preamble[-1].split(",").index("Cycle")
        last = max(int(line.split(",")[cycle]) for line in lines if line.strip(", \r\n"))
    with open(dst, "w", encoding="utf-8") as out:
        out.writelines(preamble)
        for copy in range(times):
            with open(src, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh):
                    if i < len(preamble) or not line.strip(", \r\n"):
                        continue
                    cells = line.split(",")
                    cells[cycle] = str(int(cells[cycle]) + copy * (last + 1))
                    out.write(",".join(cells))
    return dst


def run(name: str, code: str, path: Path, workdir: Path) -> dict:
    out = workdir / f"{name}.cellpy"
    script = f"""
import json, resource, time, warnings
warnings.simplefilter("ignore")
import logging; logging.disable(logging.CRITICAL)
import cellpy
from cellpy.readers.streaming import build_cellpy_file
path = {str(path)!r}
kw = {KWARGS!r}
out = {str(out)!r}
t0 = time.time()
{code}
print(json.dumps({{"seconds": round(time.time() - t0, 1),
                  "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)}}))
"""
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO)
    if result.returncode:
        lines = result.stderr.strip().splitlines() or [f"exit code {result.returncode}"]
        return {"error": lines[-1]}
    found = json.loads(result.stdout.strip().splitlines()[-1])
    if out.exists():
        found["out_mib"] = round(out.stat().st_size / 2**20, 1)
        out.unlink()
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", nargs="?", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--chunk-rows", type=int, nargs="*", default=[200_000, 50_000])
    parser.add_argument("--repeat", type=int, default=1, help="write the data rows this many times")
    parser.add_argument("--only", nargs="*", help="run the workloads whose names start with one of these")
    args = parser.parse_args()
    todo = workloads(args.chunk_rows)
    if args.only:
        todo = {name: code for name, code in todo.items() if name.startswith(tuple(args.only))}
    with tempfile.TemporaryDirectory() as tmp:
        path = args.file
        if args.repeat > 1:
            path = repeated(args.file, Path(tmp) / f"{args.file.stem}_x{args.repeat}.csv", args.repeat)
        size = path.stat().st_size / 2**20
        print(f"{path.name}: {size:.0f} MiB")
        for name, code in todo.items():
            result = run(name, code, path, Path(tmp))
            if "peak_rss_mib" in result:
                result["x_file"] = round(result["peak_rss_mib"] / size, 1)
            print(f"{name:>22}: {result}", flush=True)


if __name__ == "__main__":
    main()
