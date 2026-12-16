"""Spike (#1314): PEC csv → core-column parquet with polars or pyarrow, no cellpy.

Measures how fast the raw parse alone can be when the csv is streamed to
parquet by a columnar reader, to compare with the ``chunk_rows`` build in
``pec_csv_rss.py``. Only the core columns are kept, typed up front, and
``Real Time`` is parsed to a datetime. Not part of the pytest suite.

    uv run python benchmarks/synthetic_pec.py /tmp/pec_1g.csv --mib 1024
    uv run python benchmarks/pec_csv_sink_spike.py /tmp/pec_1g.csv polars_sink
    uv run python benchmarks/pec_csv_sink_spike.py /tmp/pec_1g.csv arrow
"""

from __future__ import annotations

import argparse
import resource
import tempfile
import time
from pathlib import Path

CORE = {
    "Test": "int",
    "Step": "int",
    "Cycle": "int",
    "Total Time (Seconds)": "float",
    "Step Time (Seconds)": "float",
    "Real Time": "str",
    "Voltage (mV)": "float",
    "Current (mA)": "float",
    "Charge Capacity (mAh)": "float",
    "Discharge Capacity (mAh)": "float",
    "Charge Capacity (mWh)": "float",
    "Discharge Capacity (mWh)": "float",
}
REAL_TIME_FORMAT = "%m/%d/%Y %H:%M:%S"


def header_line(path: Path) -> tuple[int, list]:
    """Index and cells of the data header line (``Test,Cell,...``)."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh):
            if line.startswith("Test,Cell,"):
                return i, line.rstrip("\r\n").split(",")
    raise ValueError(f"{path}: no PEC data header")


def polars_sink(path: Path, out: Path, skip: int, columns: list) -> None:
    """Lazy scan → select/cast → streaming ``sink_parquet``."""
    import polars as pl

    kinds = {"int": pl.Int64, "float": pl.Float64, "str": pl.String}
    schema = {c: kinds[CORE[c]] for c in columns}
    lf = pl.scan_csv(path, skip_rows=skip, schema_overrides=schema, infer_schema=False).select(columns)
    lf = lf.with_columns(pl.col(c).cast(t) for c, t in schema.items())
    lf = lf.with_columns(pl.col("Real Time").str.to_datetime(REAL_TIME_FORMAT, strict=False))
    lf.sink_parquet(out, row_group_size=500_000)


def arrow(path: Path, out: Path, skip: int, columns: list) -> None:
    """``pyarrow.csv.open_csv`` record batches → ``ParquetWriter``."""
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq

    kinds = {"int": pa.int64(), "float": pa.float64(), "str": pa.string()}
    reader = pacsv.open_csv(
        path,
        read_options=pacsv.ReadOptions(skip_rows=skip, block_size=64 << 20),
        convert_options=pacsv.ConvertOptions(
            include_columns=columns, column_types={c: kinds[CORE[c]] for c in columns}
        ),
    )
    writer = None
    for batch in reader:
        table = pa.Table.from_batches([batch])
        index = table.schema.get_field_index("Real Time")
        parsed = pc.strptime(table.column(index), format=REAL_TIME_FORMAT, unit="us", error_is_null=True)
        table = table.set_column(index, "Real Time", parsed)
        writer = writer or pq.ParquetWriter(out, table.schema)
        writer.write_table(table)
    writer.close()


METHODS = {"polars_sink": polars_sink, "arrow": arrow}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("method", choices=sorted(METHODS))
    args = parser.parse_args()
    import pyarrow.parquet as pq

    skip, header = header_line(args.file)
    columns = [c for c in CORE if c in header]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "raw.parquet"
        t0 = time.time()
        METHODS[args.method](args.file, out, skip, columns)
        seconds = time.time() - t0
        rows = pq.ParquetFile(out).metadata.num_rows
        out_mib = out.stat().st_size / 2**20
    print(
        f"{args.method}: {seconds:.1f} s, peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MiB, "
        f"{rows} rows, parquet {out_mib:.0f} MiB"
    )


if __name__ == "__main__":
    main()
