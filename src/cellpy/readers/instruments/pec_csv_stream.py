"""Chunked read of a PEC csv data table straight from the file, without a spool (#1321).

`SpooledRead` first copies the whole data table into a parquet file of text
columns, then reads that file a second time to give every column the dtype
``pandas.read_csv`` would infer for the whole table. Both passes cost about as
much as parsing the csv. `StreamRead` reads the csv once, in batches, with the
same column selection, names, units and dtypes:

- dtypes come from the first `SAMPLE_ROWS` rows and are checked on every
  batch (see `CsvStream._apply_types`); a column of numbers is only known to
  be an integer column at the end of the file, so the build casts it then.
  A batch that shows a guess was wrong (text in a column of numbers) raises
  `EngineFallback`; the build is then redone with the spool engine, so the
  result never differs from it.
- the whole-file facts a chunked read needs before its first chunk (first
  cycle number, capacity scales, cell id, first date) come from one quick
  streaming pass over a handful of columns.

It is the default ``config.reader.chunk_engine`` since 2.4.0b2 (#1321);
``"polars"`` selects the spool engine again.
"""

from __future__ import annotations

import logging

from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.pec_csv_spool import CsvSpool, SpooledRead

_module_logger = logging.getLogger(__name__)

#: rows the dtypes are inferred from
SAMPLE_ROWS = 10_000


class EngineFallback(Exception):
    """The stream engine cannot give the spool engine's result for this file.

    Raised while reading (it is not a `LoaderError`); the build that gets it
    starts again with ``chunk_engine = "polars"``.
    """


class CsvStream(CsvSpool):
    """The data table of one PEC export, read batch by batch from the csv.

    Same attributes as `CsvSpool` after `build`; nothing is written to disk.
    """

    def __init__(self, loader):
        super().__init__(loader, workdir=".")  # type: ignore[arg-type]
        self.path = None  # type: ignore[assignment]
        self._lazy = None
        #: the whole data table (text columns), when it fits in one batch
        self._whole = None
        #: cell id column -> "int" / "float": what every batch must hold for the sample's dtype
        self._checks = {}
        #: passthrough number columns (read as Float64) -> whether every value so far is an integer
        self._integral = {}

    def build(self, batch_size: int | None = None) -> "CsvStream":
        """Infer dtypes from the first rows and read the whole-file facts.

        A data table that fits in one batch of ``batch_size`` rows is read
        once, whole, and typed exactly as `CsvSpool` types it.
        """
        import polars as pl

        lazy, pec_columns = self._plan()
        names = lazy.collect_schema().names()
        if batch_size is not None and self._read_whole(names, batch_size):
            return self
        try:
            sample = lazy.head(SAMPLE_ROWS).collect()
            types = sample.select(self._type_aggregations(names)).row(0, named=True)
            facts = (
                lazy.select([pl.len().alias("__rows__"), *self._fact_aggregations(names)])
                .collect(engine="streaming")
                .row(0, named=True)
            )
        except pl.exceptions.ComputeError as exc:
            raise LoaderError(f"{self.loader.name}: could not read the data table: {exc}") from exc
        self._apply_types(types)
        self._apply_facts(facts)
        self.n_rows = facts["__rows__"]
        self._lazy = lazy
        self._check_rows()
        return self

    def _read_whole(self, names, batch_size: int) -> bool:
        """Read a data table that fits in one batch whole (see `build`); False when it does not fit."""
        import polars as pl

        offset = self._data_offset()
        size = self.loader.temp_file_path.stat().st_size - offset
        if size > self._block_bytes(batch_size, offset):
            return False
        expressions, options = self._read_plan(names)
        if not _has_text(self.loader.temp_file_path, offset):
            return False
        try:
            # polars maps the file itself (no copy of it in memory)
            table = pl.read_csv(
                str(self.loader.temp_file_path), skip_lines=self.loader.number_of_header_lines + 1, **options
            ).select(expressions)
        except pl.exceptions.ComputeError as exc:
            raise LoaderError(f"{self.loader.name}: could not read the data table: {exc}") from exc
        self._whole = table
        facts = table.select(self._type_aggregations(names) + self._fact_aggregations(names)).row(0, named=True)
        CsvSpool._apply_types(self, facts)  # every row is here: the exact dtypes
        self._apply_facts(facts)
        self.n_rows = facts["__rows__"]
        self._check_rows()
        return True

    def _read_plan(self, names):
        """The expressions that make the vendor columns ``names`` and the read options that parse only what they use."""
        expressions = [e for e in self._expressions if e.meta.output_name() in names]
        used = {name for e in expressions for name in e.meta.root_names()}
        options = dict(self._csv_options)
        options["columns"] = [i for i, name in enumerate(options["schema"]) if name in used]
        return expressions, options

    def _block_bytes(self, batch_size: int, offset: int) -> int:
        return max(1 << 16, int(batch_size * self._bytes_per_row(offset)))

    def _apply_types(self, facts: dict) -> None:
        """Dtypes from the sample, made safe for the rest of the file.

        ``pandas.read_csv`` gives a column int64 when every value of the whole
        file is an integer and none is missing, float64 when every value is a
        number, text otherwise. The sample cannot tell int from float for the
        whole file, so:

        - columns of integers in the sample are read as Float64, and every
          batch notes whether all values are still integers; `int_columns`
          names those that were, which the build casts back to int64 where
          harmonizing does not give the column its own dtype (`streaming`);
        - other columns of numbers in the sample are checked for text;
        - the cell id column keeps the sample's dtype, checked on every batch.

        A text value in a column read as numbers raises `EngineFallback`.
        """
        import polars as pl

        super()._apply_types(facts)
        for name in self._typed_columns:
            if name == "__cell_id__":
                if self._cell_id_dtype == pl.Int64:
                    self._checks[name] = "int"
                elif self._cell_id_dtype == pl.Float64:
                    self._checks[name] = "float"
            elif self.dtypes[name] == pl.Int64:
                self.dtypes[name] = pl.Float64
                self._integral[name] = True
            elif self.dtypes[name] == pl.Float64 and name not in self._numeric:
                self._integral[name] = False  # checked for text only

    @property
    def int_columns(self) -> list:
        """Columns read as Float64 whose values all were integers (pandas reads them as int64)."""
        # a canonical number column with a unit factor is a float column in pandas too
        return [name for name, integral in self._integral.items() if integral and self._numeric.get(name, 1.0) == 1.0]

    def _checked(self, text):
        """``text`` (a batch of text columns) typed, after checking it against the dtypes (see `_apply_types`)."""
        import polars as pl

        frame = self._typed(text.select(self.columns))
        numbers = [name for name, kind in self._checks.items() if kind == "float"] + list(self._integral)
        integers = [name for name, kind in self._checks.items() if kind == "int"]
        integers += [name for name, integral in self._integral.items() if integral]
        if not numbers and not integers:
            return frame
        if numbers:
            typed = frame.select([pl.col(name).null_count() for name in numbers if name in frame.columns])
            if "__cell_id__" in numbers:
                typed = typed.with_columns(
                    text.select(pl.col("__cell_id__").cast(pl.Float64, strict=False).null_count())
                )
            before = text.select([pl.col(name).null_count() for name in typed.columns]).row(0, named=True)
            for name, nulls in typed.row(0, named=True).items():
                if nulls > before[name]:
                    raise EngineFallback(
                        f"{self.loader.name}: column {name!r} has text after {SAMPLE_ROWS} rows of numbers"
                    )
        if integers:
            # pandas reads "1.0" as a float, so integers are told from the text
            failed = text.select(
                [(pl.col(name).cast(pl.Int64, strict=False).null_count() > 0).alias(name) for name in integers]
            ).row(0, named=True)
            for name, not_integral in failed.items():
                if not not_integral:
                    continue
                if name in self._integral:
                    self._integral[name] = False
                else:
                    raise EngineFallback(
                        f"{self.loader.name}: column {name!r} is not all integers after the first rows"
                    )
        return frame

    def _data_offset(self) -> int:
        """Byte offset of the first data line (after the header row)."""
        with open(self.loader.temp_file_path, "rb") as fh:
            for _ in range(self.loader.number_of_header_lines + 1):
                if not fh.readline():
                    break
            return fh.tell()

    def _typed_batches(self, batch_size: int):
        """The data table read in blocks of whole lines of about ``batch_size`` rows.

        Blocks are read one at a time (the next one while the caller works on
        this one), so memory holds about two blocks however fast the caller
        is. A file whose lines are not its rows (a quoted field across lines)
        gives another row count than the whole-file pass: `EngineFallback`.
        """
        import polars as pl

        if self._whole is not None:
            whole, self._whole = self._whole.select(self.columns), None
            for start in range(0, whole.height, batch_size):
                yield self._typed(whole.slice(start, batch_size))
            return
        offset = self._data_offset()
        block_bytes = self._block_bytes(batch_size, offset)
        selected = self.columns + (["__cell_id__"] if "__cell_id__" in self._checks else [])
        expressions, options = self._read_plan(selected)

        def parsed(blocks):
            for block in blocks:
                yield self._checked(pl.read_csv(block, **options).select(expressions))

        rows = 0
        for frame in _prefetched(parsed(_line_blocks(self.loader.temp_file_path, offset, block_bytes))):
            rows += frame.height
            yield frame
        if rows != self.n_rows:
            raise EngineFallback(
                f"{self.loader.name}: read {rows} rows in blocks of lines, but the table has {self.n_rows}"
            )

    def _bytes_per_row(self, offset: int) -> float:
        with open(self.loader.temp_file_path, "rb") as fh:
            fh.seek(offset)
            sample = fh.read(1 << 20)
        lines = sample.count(b"\n")
        return len(sample) / lines if lines else len(sample) or 1.0


def _has_text(path, offset: int) -> bool:
    """Whether the file has anything but whitespace after ``offset``."""
    with open(path, "rb") as fh:
        fh.seek(offset)
        while block := fh.read(1 << 16):
            if not block.isspace():
                return True
    return False


def _line_blocks(path, offset: int, block_bytes: int):
    """Blocks of whole lines of the file from ``offset``, about ``block_bytes`` each."""
    with open(path, "rb") as fh:
        fh.seek(offset)
        rest = b""
        while block := fh.read(block_bytes):
            block = rest + block
            end = block.rfind(b"\n") + 1
            if end == 0:
                rest = block
                continue
            rest = block[end:]
            yield block[:end]
        if rest.strip():
            yield rest


def _prefetched(blocks):
    """``blocks``, with the next one read in a thread while the current one is used."""
    from concurrent.futures import ThreadPoolExecutor

    iterator = iter(blocks)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(next, iterator, None)
        while (block := pending.result()) is not None:
            pending = pool.submit(next, iterator, None)
            yield block


class StreamRead(SpooledRead):
    """`SpooledRead` that reads the csv in batches instead of through a spool (see the module docstring)."""

    #: the chunks are folded as polars frames (``streaming._fold_polars_chunks``)
    polars_fold = True

    def _make_spool(self, loader):
        return CsvStream(loader).build(self.chunk_rows), None

    @property
    def int_columns(self) -> list:
        """Raw (native) names of the columns read as floats whose values all were integers."""
        if self.spool is None or not isinstance(self.spool, CsvStream):
            return []
        declarations = self._declarations or self.loader.declarations()  # type: ignore[union-attr]
        # a column harmonize maps to the schema gets the schema's dtype
        return [declarations.passthrough[name] for name in self.spool.int_columns if name in declarations.passthrough]
