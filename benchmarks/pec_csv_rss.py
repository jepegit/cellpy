"""Peak RSS of loading one PEC csv export: ``cellpy.get`` and ``build_cellpy_file``.

Runs each workload in a fresh process and reports peak RSS (Linux
``ru_maxrss``), the multiplier over the file size and wall time. The ``*_core``
workloads pass ``passthrough_columns=[]`` (core columns only). Not part of the
pytest suite; commercial exports are private, so pass your own file.

    uv run python benchmarks/pec_csv_rss.py path/to/Test17868.csv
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


def run(name: str, path: Path, workdir: Path) -> dict:
    script = f"""
import json, resource, time, warnings
warnings.simplefilter("ignore")
import logging; logging.disable(logging.CRITICAL)
import cellpy
from cellpy.readers.streaming import build_cellpy_file
path = {str(path)!r}
kw = {KWARGS!r}
out = {str(workdir / f"{name}.cellpy")!r}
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
    parser.add_argument("file", nargs="?", type=Path, default=DEFAULT_FILE)
    args = parser.parse_args()
    size = args.file.stat().st_size / 2**20
    print(f"{args.file.name}: {size:.0f} MiB")
    with tempfile.TemporaryDirectory() as tmp:
        for name in WORKLOADS:
            result = run(name, args.file, Path(tmp))
            if "peak_rss_mib" in result:
                result["x_file"] = round(result["peak_rss_mib"] / size, 1)
            print(f"{name:>10}: {result}")


if __name__ == "__main__":
    main()
