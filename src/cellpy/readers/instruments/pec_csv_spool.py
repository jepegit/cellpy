"""Columnar spool of a PEC csv data table for chunked reads (#1314).

A chunked ``pec_csv`` read (``chunk_rows``) used to parse the export with
``pandas.read_csv`` one chunk at a time, then convert each chunk to polars.
That costs about half of the run time and keeps one core busy. Here the data
table is instead streamed once by polars (``scan_csv`` → ``sink_parquet``,
all cores, flat memory) into a parquet file in a temporary folder, with the
same column selection, names and unit conversions as `DataLoader._vendor_frame`.
`SpooledRead` then hands on the rows of that parquet file in chunks, exactly
as `ChunkedRead` does.

Types follow what ``pandas.read_csv`` infers for the whole table (int when
every value is an integer, float when every value is a number, else text),
decided once from the parquet file, so a chunk never disagrees with another
chunk about a column's type. Date columns are parsed per chunk with the
format pandas guesses from the first date value of the file.

A file with rows the spool cannot tell apart the way pandas does (rows
without a cycle number: blank lines, which pandas skips, or lines of empty
fields, which a chunked read refuses) is read by the pandas `ChunkedRead`.
"""

from __future__ import annotations

import csv
import logging
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.pec_csv import ChunkedRead

_module_logger = logging.getLogger(__name__)

#: rows per parquet row group of the spool
SPOOL_ROW_GROUP_SIZE = 250_000
#: strings ``pandas.read_csv`` reads as missing (its default ``na_values``)
PANDAS_NA_VALUES = [
    "",
    "#N/A",
    "#N/A N/A",
    "#NA",
    "-1.#IND",
    "-1.#QNAN",
    "-NaN",
    "-nan",
    "1.#IND",
    "1.#QNAN",
    "<NA>",
    "N/A",
    "NA",
    "NULL",
    "NaN",
    "None",
    "n/a",
    "nan",
    "null",
]
#: columns parsed as dates (canonical or sanitised names)
DATE_COLUMNS = ("date_time", "position_start_time")
#: canonical columns with numbers (the time columns are handled on their own)
_TIME_SEMANTICS = {"test_time", "step_time"}


def _aggregate_by_batch(path, aggregations, batch_size: int = SPOOL_ROW_GROUP_SIZE) -> dict:
    """``aggregations`` over the parquet file, one batch at a time.

    Each name ends in what combines the batches: ``|min``, ``|scale`` (max),
    ``|first`` (first value that is not null), anything else is summed.
    (A lazy query over the whole file holds far more memory than one batch.)
    """
    import polars as pl
    import pyarrow.parquet as pq

    facts = {}
    with pq.ParquetFile(path) as source:
        for batch in source.iter_batches(batch_size=batch_size):
            row = pl.from_arrow(batch).select(aggregations).row(0, named=True)
            for name, value in row.items():
                known = facts.get(name)
                if name not in facts or known is None:
                    facts[name] = value
                elif value is None or name.endswith("|first"):
                    continue
                elif name.endswith("|min"):
                    facts[name] = min(known, value)
                elif name.endswith("|scale"):
                    facts[name] = max(known, value)
                else:
                    facts[name] = known + value
    if not facts:  # no rows: the aggregations of an empty frame
        facts = pl.scan_parquet(path).select(aggregations).collect().row(0, named=True)
    return facts


class SpoolUnsupported(Exception):
    """The file needs the pandas reader (see the module docstring)."""


def _mangled(names: list) -> list:
    """Column names as ``pandas.read_csv`` gives them (``Unnamed: i``, ``x.1``)."""
    seen = {}
    out = []
    for i, name in enumerate(names):
        name = name if name else f"Unnamed: {i}"
        if name in seen:
            seen[name] += 1
            candidate = f"{name}.{seen[name]}"
            while candidate in seen:
                seen[name] += 1
                candidate = f"{name}.{seen[name]}"
            seen[candidate] = 0
            out.append(candidate)
        else:
            seen[name] = 0
            out.append(name)
    return out


def _polars_format(pandas_format: str) -> str:
    """A strftime format as polars (chrono) parses it."""
    return pandas_format.replace(".%f", "%.f")


class CsvSpool:
    """The data table of one PEC export as a parquet file of vendor-frame columns.

    Attributes after `build`:
        path: the parquet file.
        n_rows: rows of the data table.
        dtypes: column → polars dtype each chunk is cast to.
        date_formats: date column → (pandas format, resolution); format ``"mixed"``:
            parse per value, ``None``: the column has no date.
        cell_id: the first cell id value of the file (``None`` when none).
        cycle_min, cycle_missing, scales: what `ChunkedRead` scans the whole file for.
    """

    def __init__(self, loader, workdir: Path):
        self.loader = loader
        self.workdir = Path(workdir)
        self.path = self.workdir / "table.parquet"
        self.n_rows = 0
        self.dtypes = {}
        self.date_formats = {}
        self.cell_id = None
        self.cycle_min = None
        self.cycle_missing = 0
        self.scales = {}
        self.columns = []

    def _header(self) -> list:
        loader = self.loader
        with open(str(loader.temp_file_path), encoding="utf-8-sig", errors="replace", newline="") as fh:
            for i, line in enumerate(fh):
                if i == loader.number_of_header_lines:
                    return next(csv.reader([line], delimiter=loader.pec_file_delimiter))
        raise LoaderError(f"{loader.name}: no data table header")

    def build(self) -> "CsvSpool":
        """Stream the data table into `path` and work out types and whole-file facts."""
        import polars as pl

        lazy, pec_columns = self._plan()
        try:
            lazy.sink_parquet(self.path, row_group_size=SPOOL_ROW_GROUP_SIZE)
        except pl.exceptions.ComputeError as exc:
            raise LoaderError(f"{self.loader.name}: could not read the data table: {exc}") from exc
        self._inspect(pec_columns)
        self._check_rows()
        return self

    def _check_rows(self) -> None:
        if not self.n_rows:
            raise SpoolUnsupported("no data rows")
        if self.cycle_missing:
            # blank lines (pandas skips them, polars reads rows of nulls) or
            # rows without a cycle number (a chunked read refuses them)
            raise SpoolUnsupported(f"{self.cycle_missing} row(s) without a cycle number")

    def _plan(self):
        """The data table as a lazy frame of text columns (vendor-frame names), and the PEC columns found."""
        import polars as pl

        loader = self.loader
        header = self._header()
        names = _mangled(header)
        placeholders = [f"_c{i}" for i in range(len(names))]
        wanted = loader._wanted_columns()
        selected = {placeholder: name for placeholder, name in zip(placeholders, names) if wanted(name)}
        pec_columns = loader._find_pec_columns(list(selected.values()))

        # the cell id column (first one whose sanitised name is cell_id), as _take_cell_id
        extra = None if loader.passthrough_columns is None else set(loader.passthrough_columns)
        self._cell_id_column = None
        drop_cell_id = None
        for placeholder, name in selected.items():
            if loader._sanitize_column_name(name) == "cell_id":
                self._cell_id_column = placeholder
                if extra is not None and not {name, "cell_id"} & extra:
                    drop_cell_id = placeholder
                break

        canonical_of = {column: loader._CANONICAL[semantic] for semantic, column in pec_columns.items()}
        semantic_of = {column: semantic for semantic, column in pec_columns.items()}
        canonical_names = set(loader._CANONICAL.values())
        expressions = []
        # canonical number columns → unit factor (times are converted to float seconds here)
        self._numeric = {}
        self._text = []  # columns kept as text in the spool and typed per chunk
        for placeholder, name in selected.items():
            if placeholder == drop_cell_id:
                continue
            if name in canonical_of:
                out = canonical_of[name]
                semantic = semantic_of[name]
                if semantic == "date_time":
                    expressions.append(pl.col(placeholder).alias(out))
                    self._text.append(out)
                elif semantic in _TIME_SEMANTICS:
                    expressions.append(self._time_expression(placeholder, name).alias(out))
                else:
                    # kept as text: its dtype (int or float) is decided for the whole file
                    expressions.append(pl.col(placeholder).alias(out))
                    self._numeric[out] = loader._get_unit_factor(semantic, name)
            else:
                out = name if name in canonical_names else (loader._sanitize_column_name(name) or name)
                expressions.append(pl.col(placeholder).alias(out))
                self._text.append(out)
        if self._cell_id_column is not None:
            expressions.append(pl.col(self._cell_id_column).alias("__cell_id__"))

        #: how a block of data-table lines is read (`CsvStream` reads the file in blocks)
        self._csv_options = dict(
            has_header=False,
            schema={placeholder: pl.String for placeholder in placeholders},
            null_values=PANDAS_NA_VALUES,
            separator=loader.pec_file_delimiter,
            encoding="utf8",
        )
        self._expressions = expressions
        lazy = pl.scan_csv(
            str(loader.temp_file_path), skip_lines=loader.number_of_header_lines + 1, **self._csv_options
        )
        return lazy.select(expressions), pec_columns

    def _time_expression(self, placeholder, header):
        """``_convert_time_column`` as a polars expression."""
        import polars as pl

        loader = self.loader
        unit = loader._normalize_header_token(loader._extract_unit_label(header))
        if unit in loader._TIME_FACTORS:
            factor = loader._TIME_FACTORS[unit]
            expression = pl.col(placeholder).cast(pl.Float64, strict=False)
            return expression * factor if factor != 1.0 else expression
        if unit == "hoursinhhmmssxxx":
            parts = pl.col(placeholder).str.split_exact(":", 2).struct
            h, m, s = (parts.field(f"field_{i}").cast(pl.Float64, strict=False) for i in range(3))
            return h * 3600 + m * 60 + s
        return pl.col(placeholder).cast(pl.Float64, strict=False)

    def _inspect(self, pec_columns) -> None:
        """Types and whole-file facts, from one pass over the parquet file."""
        import polars as pl

        names = pl.scan_parquet(self.path).collect_schema().names()
        facts = _aggregate_by_batch(self.path, self._type_aggregations(names) + self._fact_aggregations(names))
        self._apply_types(facts)
        self._apply_facts(facts)

    def _typed_names(self, names) -> list:
        """The columns whose dtype is inferred (text and numeric, not dates)."""
        typed = [name for name in self._text if name not in DATE_COLUMNS] + list(self._numeric)
        if "__cell_id__" in names:
            typed.append("__cell_id__")
        return typed

    def _type_aggregations(self, names) -> list:
        """What `_apply_types` needs: per typed column its nulls and failed float / int casts."""
        import polars as pl

        self.columns = [name for name in names if name != "__cell_id__"]
        self._typed_columns = self._typed_names(names)
        aggregations = [pl.len().alias("__rows__")]
        for name in self._typed_columns:
            column = pl.col(name)
            aggregations += [
                column.null_count().alias(f"{name}|nulls"),
                column.cast(pl.Float64, strict=False).null_count().alias(f"{name}|float_nulls"),
                column.cast(pl.Int64, strict=False).null_count().alias(f"{name}|int_nulls"),
            ]
        return aggregations

    def _fact_aggregations(self, names) -> list:
        """What `_apply_facts` needs: cell id, first dates, cycle range, capacity scales."""
        import polars as pl

        aggregations = []
        if "__cell_id__" in names:
            aggregations.append(pl.col("__cell_id__").drop_nulls().first().alias("__cell_id__|first"))
        for name in DATE_COLUMNS:
            if name in self._text:
                valid = pl.col(name).is_not_null() & ~pl.col(name).is_in(["NaT", "nat", "NAT"])
                aggregations.append(pl.col(name).filter(valid).first().alias(f"{name}|first"))

        def number(name):
            return pl.col(name).cast(pl.Float64, strict=False) * self._numeric[name]

        if "cycle" in self._numeric:
            aggregations += [
                number("cycle").min().alias("cycle|min"),
                number("cycle").null_count().alias("cycle|missing"),
            ]
        for semantic in ("charge_capacity", "discharge_capacity", "charge_energy", "discharge_energy"):
            if semantic in self._numeric:
                aggregations.append(number(semantic).abs().max().alias(f"{semantic}|scale"))
        return aggregations

    def _apply_types(self, facts: dict) -> None:
        """Each typed column's dtype as ``pandas.read_csv`` infers it, from `_type_aggregations`."""
        import polars as pl

        self.n_rows = facts["__rows__"]
        dtypes = {
            name: self._text_dtype(facts[f"{name}|nulls"], facts[f"{name}|float_nulls"], facts[f"{name}|int_nulls"])
            for name in self._typed_columns
        }
        self._cell_id_dtype = dtypes.pop("__cell_id__", None)
        for name, factor in self._numeric.items():
            # pandas.to_numeric: text that is not a number becomes NaN (float); a factor makes floats
            if dtypes[name] == pl.String or factor != 1.0:
                dtypes[name] = pl.Float64
        self.dtypes.update(dtypes)

    def _apply_facts(self, facts: dict) -> None:
        """Whole-file facts from `_fact_aggregations` (after `_apply_types`)."""
        if "__cell_id__|first" in facts:
            self.cell_id = self._cell_id_value(facts["__cell_id__|first"], self._cell_id_dtype)
        for name in DATE_COLUMNS:
            if name in self._text:
                self.date_formats[name] = self._date_format(facts[f"{name}|first"])
        if "cycle" in self._numeric:
            self.cycle_min = facts["cycle|min"]
            self.cycle_missing = facts["cycle|missing"]
        self.scales = {
            semantic: facts[f"{semantic}|scale"]
            for semantic in ("charge_capacity", "discharge_capacity", "charge_energy", "discharge_energy")
            if f"{semantic}|scale" in facts
        }

    def _text_dtype(self, nulls: int, float_nulls: int, int_nulls: int):
        """The dtype ``pandas.read_csv`` infers for a column of text values."""
        import polars as pl

        if nulls == self.n_rows:
            return pl.Float64  # an empty column reads as NaN floats
        if int_nulls == 0:
            return pl.Int64
        if float_nulls == nulls:
            return pl.Float64
        return pl.String

    @staticmethod
    def _date_format(value):
        from pandas.tseries.api import guess_datetime_format

        if value is None:
            return None, "ns"
        fmt = guess_datetime_format(value) or "mixed"
        # the resolution pandas parses this column to (it differs between pandas versions)
        unit = np.datetime_data(pd.to_datetime(pd.Series([value]), errors="coerce", format=fmt).dtype)[0]
        return fmt, unit

    @staticmethod
    def _cell_id_value(text, dtype):
        """The cell id as ``_take_cell_id`` reads it from the pandas frame."""
        import polars as pl

        if text is None or dtype == pl.String:
            return text
        if dtype == pl.Int64:
            return np.int64(int(text))
        return np.float64(float(text))

    def batches(self, batch_size: int):
        """Vendor frames of ``batch_size`` rows, in file order.

        The columns, names, dtypes and values of `DataLoader._vendor_frame`
        for the same rows (before the cycle shift).
        """
        import polars as pl

        start = 0
        for frame in self._typed_batches(batch_size):
            frame = frame.select(
                pl.int_range(start + 1, start + frame.height + 1, dtype=pl.Int64).alias("data_point"),
                pl.all(),
                pl.lit(0, dtype=pl.Int64).alias("sub_step_index"),
                pl.lit(0.0, dtype=pl.Float64).alias("sub_step_time"),
            )
            start += frame.height
            yield frame

    def _typed_batches(self, batch_size: int):
        """The columns (`columns`) of ``batch_size`` rows at a time, in file order, typed (`_typed`)."""
        import polars as pl
        import pyarrow.parquet as pq

        with pq.ParquetFile(self.path) as source:
            for batch in source.iter_batches(batch_size=batch_size, columns=self.columns):
                yield self._typed(pl.from_arrow(batch))

    def _typed(self, frame):
        import polars as pl

        casts = []
        for name, dtype in self.dtypes.items():
            cast = pl.col(name).cast(dtype, strict=False)
            factor = self._numeric.get(name, 1.0)
            casts.append(cast * factor if factor != 1.0 else cast)
        frame = frame.with_columns(casts) if casts else frame
        for name, (fmt, unit) in self.date_formats.items():
            if name not in frame.columns:
                continue
            if fmt is None or fmt == "mixed" or unit not in ("ns", "us", "ms"):
                values = frame.get_column(name).to_pandas()
                parsed = pd.to_datetime(values, errors="coerce", format=fmt)
                series = pl.from_pandas(parsed).alias(name)
            else:
                series = (
                    frame.get_column(name)
                    .str.to_datetime(_polars_format(fmt), strict=False, time_unit=unit)
                    .alias(name)
                )
            frame = frame.with_columns(series)
        return frame


def make_spool(loader):
    """Build a `CsvSpool` for ``loader``'s file in a new temporary folder.

    Returns ``(spool, workdir)``; remove ``workdir`` when done
    (`remove_workdir`).
    """
    workdir = Path(tempfile.mkdtemp(prefix="cellpy-pec-spool-"))
    try:
        return CsvSpool(loader, workdir).build(), workdir
    except BaseException:
        remove_workdir(workdir)
        raise


def remove_workdir(workdir) -> None:
    if workdir is not None:
        shutil.rmtree(workdir, ignore_errors=True)


class SpooledRead(ChunkedRead):
    """`ChunkedRead` that parses the file once into a `CsvSpool` (polars).

    Same chunks, frames and records as `ChunkedRead`; only the parse
    differs. A file the spool cannot read (`SpoolUnsupported`) is read by
    `ChunkedRead` as before.
    """

    #: the file is read once, so ``parse`` need not copy a local file first
    reads_once = True

    def __init__(self, chunk_rows):
        super().__init__(chunk_rows)
        self.spool = None
        self._workdir = None
        self._batches = None

    def _make_spool(self, loader):
        """``(spool, workdir)`` for ``loader``'s file (see `make_spool`)."""
        return make_spool(loader)

    def start(self, loader):
        """Spool the file and return its first chunk (called by ``parse``)."""
        try:
            self.spool, self._workdir = self._make_spool(loader)
        except SpoolUnsupported as reason:
            _module_logger.info("%s: reading with pandas (%s)", loader.name, reason)
            return super().start(loader)
        self.loader = loader
        spool = self.spool
        self.shift_cycles = spool.cycle_min == 0
        self.scales = dict(spool.scales)
        self.cell_id = spool.cell_id
        self._batches = spool.batches(self.chunk_rows)
        try:
            first = self._next_vendor()
        except Exception:
            self.close()
            raise
        if first is None:
            self.close()
            raise LoaderError(f"{loader.name}: the data table has no rows")
        self._last_cycle = first.get_column("cycle").max()
        return first

    def close(self):
        if self.spool is None:
            return super().close()
        if self._batches is not None:
            self._batches.close()
            self._batches = None
        remove_workdir(self._workdir)
        self._workdir = None

    def _read_frame(self):
        import polars as pl

        if self.spool is None:
            return super()._read_frame()
        if self._batches is None:
            return None
        frame = next(self._batches, None)
        if frame is None:
            self.close()
            return None
        loader = self.loader
        if self.rows == 0:
            loader._cell_id = self.cell_id
            loader._keep_shell(frame.to_pandas())
            loader._parsed_columns = list(frame.columns)
        self._track(frame)
        if self.shift_cycles:
            frame = frame.with_columns(pl.col("cycle") + 1)
        return frame

    def _track(self, frame):
        """`ChunkedRead.track` for a polars vendor frame."""
        import polars as pl

        must_have = [
            canonical
            for canonical, attr in self.loader._COLUMN_KEY_TO_CELLPY_HEADER.items()
            if attr in self.loader._MUST_HAVE_RAW_COLUMNS and canonical in frame.columns
        ]
        valid = frame.select(pl.all_horizontal(pl.col(must_have).is_not_null())).to_series()
        positions = np.flatnonzero(valid.to_numpy())
        if len(positions):
            self._last_valid = frame.slice(int(positions[-1]), 1).select("data_point").to_pandas()
        if frame.height:
            self._last_row = frame.slice(frame.height - 1, 1).select("data_point").to_pandas()
        self.rows += frame.height
