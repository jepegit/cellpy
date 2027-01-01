"""Bounded-memory multi-file build / append of v9 ``.cellpy`` files (#1226).

A multi-file ``cellpy.get([f1, ..., fN])`` holds the merged raw frame in
memory, which for a long-lived cell (~90 PEC exports, ~17 M rows) needs tens of
GiB. Here the raw files are folded into the cell one at a time with the
in-memory machinery (`CellpyCell.append_raw` for ``mode="continuation"``,
`CellpyCell.merge` for ``mode="campaign"``), and after each file the new raw
rows are spooled to parquet part files on disk. The cell keeps only the raw
rows that the step table and summary still read: the last row of every
``(test_id, cycle_num, step_num)`` run, plus the whole last cycle in
continuation mode (the next file may continue its last step). ``raw.parquet``
is then streamed from the parts into the v9 zip, so peak memory follows the
largest single raw file instead of the total.

With ``chunk_rows`` a raw file is itself read in chunks, by a loader with
chunked-read support (`SupportsChunkedRead`; today ``pec_csv``). Chunks end
anywhere, also inside a cycle or a step. The steps of the last cycle are then
built from per-step statistics that are merged chunk by chunk (`_StepStats`)
in place of the rows of that cycle, so peak memory follows ``chunk_rows``
however long the cycles are.

Examples:
    >>> from cellpy.readers.streaming import build_cellpy_file, append_to_cellpy_file
    >>> build_cellpy_file(sorted(raw_dir.glob("Test*.csv")), "cell.cellpy", instrument="pec_csv")
    >>> append_to_cellpy_file("cell.cellpy", sorted(raw_dir.glob("Test*.csv")))
    >>> c = cellpy.get("cell.cellpy", load_raw=False)  # steps / summary only
"""

from __future__ import annotations

import logging
import os
import tempfile
import warnings
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Sequence, Union

import numpy as np

from cellpy.exceptions import EmptyRawFile, LoaderError
from cellpy.readers import curation, externals, raw_loading, summaries, updating
from cellpy.readers.cellpy_file import v9 as cellpy_file_v9
from cellpy.readers.cellpy_file.format import V9_RAW_PARQUET

_module_logger = logging.getLogger(__name__)

MODES = ("continuation", "campaign")
#: rows per parquet row group / per batch read back from disk
ROW_GROUP_SIZE = 250_000
#: writer options of the temporary part files: fast to write (dictionary
#: encoding alone is most of a zstd write); `write_raw` encodes the stored member
PART_OPTIONS = dict(compression="lz4", use_dictionary=False, write_statistics=False)

PathLike = Union[str, os.PathLike]


class _RawSpool:
    """The raw rows of a cell that are already on disk, as parquet part files.

    ``cell.data.raw`` always starts with ``n_kept`` rows that are on disk
    already; rows after them are pending until the next `flush`. With
    ``keep_step_starts`` the first row of every run is kept too, which a
    campaign ``merge`` reads to give the merged steps their test id.

    ``steps`` is ``None`` while the cell holds the raw rows of its last cycle
    (``keep_tail``). A chunked continuation fold sets it to the `_StepStats`
    that stand in for those rows from then on.
    """

    def __init__(self, workdir: Path, keep_step_starts: bool = False):
        self.workdir = workdir
        self.keep_step_starts = keep_step_starts
        self.parts: list[Path] = []
        self.n_kept = 0
        self.peak_rows = 0
        self.steps: _StepStats | None = None
        self._kept_datapoints = None
        #: part -> {raw column: arrow type the part's column is stored as} (see `apply_int_columns`)
        self.part_casts = {}
        #: first part of the raw file being read, and the cell's raw dtypes before it (see `begin_file`)
        self.file_start = 0
        self.dtypes_before = None
        #: part -> (offsets, test id column, test id) to apply when writing (see `adopt`)
        self.renumber = {}

    def _new_part(self) -> Path:
        part = self.workdir / f"part-{len(self.parts):05d}.parquet"
        self.parts.append(part)
        return part

    def flush(self, cell, keep_tail: bool) -> None:
        """Write the pending raw rows and shrink ``cell.data.raw`` to the kept rows."""
        import pyarrow as pa
        import pyarrow.parquet as pq

        raw = cell.data.raw
        self._check_kept(cell, raw)
        pending = raw.iloc[self.n_kept :]
        if len(pending):
            pq.write_table(
                pa.Table.from_pandas(pending, preserve_index=False),
                self._new_part(),
                row_group_size=ROW_GROUP_SIZE,
                **PART_OPTIONS,
            )
        self._keep(cell, raw, keep_tail)

    def begin_file(self, cell=None) -> None:
        """Note where the parts of the next raw file start (and ``cell``'s raw dtypes before it)."""
        self.file_start = len(self.parts)
        self.dtypes_before = None if cell is None else dict(cell.data.raw.dtypes)

    def _part_schema(self, part):
        import pyarrow.parquet as pq

        schema = pq.read_schema(part)
        for name, kind in self.part_casts.get(part, {}).items():
            index = schema.get_field_index(name)
            if index >= 0:
                schema = schema.set(index, schema.field(index).with_type(kind))
        return schema

    def _store_empty_columns_as_text(self) -> None:
        """Note text as the type of columns that are empty in one part and text in another.

        An empty column is stored as float, which cannot be unified with text.
        """
        import pyarrow as pa
        import pyarrow.parquet as pq

        schemas = {part: self._part_schema(part) for part in self.parts}
        text = {
            field.name
            for schema in schemas.values()
            for field in schema
            if pa.types.is_string(field.type) or pa.types.is_large_string(field.type)
        }
        for part, schema in schemas.items():
            for name in text & set(schema.names):
                if not pa.types.is_floating(schema.field(name).type):
                    continue
                column = pq.read_table(part, columns=[name]).column(name)
                if column.null_count == len(column):
                    self.part_casts.setdefault(part, {})[name] = pa.large_string()

    def write_part(self, rows) -> None:
        """Write the polars frame ``rows`` as the next part (rows not kept in the cell)."""
        rows.write_parquet(self._new_part(), compression="lz4", row_group_size=ROW_GROUP_SIZE, statistics=False)

    def start_step_stats(self, cell, find_ir: bool | None = None) -> None:
        """Hold step statistics in place of the rows of the cell's last cycle (see `_StepStats`)."""
        if self.steps is None:
            self.steps = _StepStats(cell, find_ir)
            self.steps.add(cell.data.raw)
            self.flush(cell, keep_tail=False)

    def fold(self, cell, rows) -> None:
        """Append ``rows`` to the cell's raw through the step statistics: the rows go to disk."""
        self.steps.add(rows)
        updating.widen_raw_for(cell, rows)
        cell.data.raw = externals.pandas.concat([cell.data.raw, rows], ignore_index=True)
        self.flush(cell, keep_tail=False)

    def _check_kept(self, cell, raw) -> None:
        datapoints = raw[cell.schema.raw.datapoint_num].to_numpy()[: self.n_kept]
        if self._kept_datapoints is not None and not np.array_equal(datapoints, self._kept_datapoints):
            raise RuntimeError("raw rows kept in memory changed while folding a raw file; cannot stream")

    def unkeep(self, n_rows: int) -> None:
        """The first ``n_rows`` kept rows left ``cell.data.raw`` (see `_Parked`)."""
        self.n_kept -= n_rows
        self._kept_datapoints = self._kept_datapoints[n_rows:]

    def rekeep(self, cell, n_rows: int) -> None:
        """``n_rows`` rows put back in front of ``cell.data.raw`` count as kept again."""
        self.n_kept += n_rows
        datapoints = cell.data.raw[cell.schema.raw.datapoint_num].to_numpy()
        self._kept_datapoints = datapoints[: self.n_kept].copy()

    def subspool(self) -> "_RawSpool":
        """An empty spool in a new folder under this one, for a file to `adopt`."""
        return _RawSpool(Path(tempfile.mkdtemp(dir=self.workdir, prefix="source-")), keep_step_starts=True)

    def adopt(self, cell, source: "_RawSpool", rows, keep_tail: bool) -> None:
        """Take over ``source``'s parts after ``cell.merge(source_cell, mode="campaign")``.

        ``source`` holds every raw row of the merged cell and ``rows`` is that
        cell's raw (its kept rows) as merged. ``cell.data.raw`` ends with the
        same rows, renumbered by the merge; the renumbering (test id, data
        point and cycle offsets) and the merged dtypes are applied to every
        part of ``source``, and the parts move here.
        """
        import pyarrow as pa
        import pyarrow.parquet as pq

        s = cell.schema.raw
        raw = cell.data.raw
        self._check_kept(cell, raw)
        if len(raw) != self.n_kept + len(rows):
            raise RuntimeError("merged raw rows do not line up with the merged file's rows; cannot stream")
        merged = raw.iloc[self.n_kept :]
        offsets, test_id = self._merge_renumbering(cell, merged, rows)
        if _lazy_adopt():
            self._take_parts(source, offsets, s.test_id, test_id)
            self._keep(cell, raw, keep_tail)
            return
        merged_schema = pa.Schema.from_pandas(merged, preserve_index=False)
        for part in source.parts:
            parquet = pq.ParquetFile(part)
            schema = _adopted_schema(merged_schema, parquet.schema_arrow)
            with pq.ParquetWriter(
                self._new_part(),
                schema,
                compression=cellpy_file_v9.PARQUET_COMPRESSION,
                compression_level=cellpy_file_v9.PARQUET_COMPRESSION_LEVEL,
            ) as writer:
                for batch in parquet.iter_batches(batch_size=ROW_GROUP_SIZE):
                    table = _renumbered(pa.Table.from_batches([batch]), offsets, s.test_id, test_id)
                    writer.write_table(_conform(table, schema))
            parquet.close()
            part.unlink()
        source.parts = []
        self._keep(cell, raw, keep_tail)

    def adopt_many(self, cell, sources: list, keep_tail: bool) -> None:
        """`adopt` for several files merged at once (``cell.merge([...], mode="campaign")``).

        ``sources`` holds ``(spool, rows)`` per merged file, in merge order;
        ``cell.data.raw`` ends with their rows, renumbered by the merge. Only
        for lazy adoption (the renumbering is applied by `write_raw`).
        """
        raw = cell.data.raw
        self._check_kept(cell, raw)
        if len(raw) != self.n_kept + sum(len(rows) for _, rows in sources):
            raise RuntimeError("merged raw rows do not line up with the merged files' rows; cannot stream")
        start = self.n_kept
        for source, rows in sources:
            merged = raw.iloc[start : start + len(rows)]
            offsets, test_id = self._merge_renumbering(cell, merged, rows)
            self._take_parts(source, offsets, cell.schema.raw.test_id, test_id)
            start += len(rows)
        self._keep(cell, raw, keep_tail)

    @staticmethod
    def _merge_renumbering(cell, merged, rows):
        """The data point / cycle offsets and the test id the merge gave ``rows`` (now ``merged``)."""
        s = cell.schema.raw
        offsets = {}
        for column in (s.datapoint_num, s.cycle_num):
            offset = np.unique(merged[column].to_numpy() - rows[column].to_numpy())
            if len(offset) != 1:
                raise RuntimeError(f"cannot follow how the merge renumbered {column}; cannot stream")
            offsets[column] = offset[0].item()
        test_ids = merged[s.test_id].unique()
        if len(test_ids) != 1:
            raise RuntimeError("the merged file's rows got more than one test id; cannot stream")
        test_id = test_ids[0].item() if hasattr(test_ids[0], "item") else test_ids[0]
        return offsets, test_id

    def _take_parts(self, source: "_RawSpool", offsets: dict, test_id_column: str, test_id) -> None:
        """Move ``source``'s parts here, to be renumbered when written (`write_raw`)."""
        for part in source.parts:
            self.parts.append(part)
            self.renumber[part] = (offsets, test_id_column, test_id)
        source.parts = []
        self.part_casts.update(source.part_casts)

    def copy_existing(self, cell, source: Path, keep_tail: bool) -> None:
        """Copy ``source``'s raw member to a part, keeping the rows ``cell`` needs.

        ``cell`` is ``source`` loaded with ``load_raw=False``. Read one row
        group at a time; the rows are copied as stored. With ``steps`` set,
        the rows of the last cycle go into the step statistics and are not
        kept.
        """
        import pyarrow as pa
        import pyarrow.parquet as pq

        columns = list(cell.data.raw.columns)
        with zipfile.ZipFile(source, mode="r") as zf, zf.open(V9_RAW_PARQUET) as fh:
            parquet = pq.ParquetFile(fh)
            schema = parquet.schema_arrow
            if schema.names != columns:
                raise ValueError(f"{source}: stored raw columns {schema.names} differ from the loaded ones {columns}")
            if parquet.metadata.num_rows == 0:
                raise ValueError(f"{source} has no raw rows to append to")
            with pq.ParquetWriter(
                self._new_part(),
                schema,
                compression=cellpy_file_v9.PARQUET_COMPRESSION,
                compression_level=cellpy_file_v9.PARQUET_COMPRESSION_LEVEL,
            ) as writer:
                for batch in parquet.iter_batches(batch_size=ROW_GROUP_SIZE):
                    table = pa.Table.from_batches([batch], schema=schema)
                    writer.write_table(table)
                    frame = cellpy_file_v9._normalize_frame_nulls(table.to_pandas())
                    if self.steps is not None:
                        self.steps.add(frame)
                    if self.n_kept:
                        frame = externals.pandas.concat([cell.data.raw, frame], ignore_index=True)
                    self._keep(cell, frame, keep_tail and self.steps is None)

    def _keep(self, cell, raw, keep_tail: bool) -> None:
        self.peak_rows = max(self.peak_rows, len(raw))
        s = cell.schema.raw
        keys = raw[[s.test_id, s.cycle_num, s.step_num]].to_numpy()
        keep = np.ones(len(raw), dtype=bool)
        changes = (keys[1:] != keys[:-1]).any(axis=1)
        keep[:-1] = changes
        if self.keep_step_starts and len(raw):
            keep[0] = True
            keep[1:] |= changes
        if keep_tail and len(raw):
            cycles = raw[s.cycle_num].to_numpy()
            earlier = np.flatnonzero(cycles != cycles[-1])
            keep[earlier[-1] + 1 if len(earlier) else 0 :] = True
        kept = raw.loc[keep].reset_index(drop=True)
        cell.data.raw = kept
        cell.data.raw_is_reduced = True
        self.n_kept = len(kept)
        self._kept_datapoints = kept[s.datapoint_num].to_numpy().copy()

    def write_raw(self, fh: IO[bytes]) -> None:
        """Stream every part into ``fh`` as one parquet file (dtypes unified).

        Each part keeps its row groups, so a chunked read gives row groups of
        about ``chunk_rows`` rows: joining them up to ``ROW_GROUP_SIZE`` would
        make the file about a tenth smaller but hold a whole row group of
        every column while writing.
        """
        import pyarrow as pa
        import pyarrow.parquet as pq

        self._store_empty_columns_as_text()
        schema = pa.unify_schemas([self._part_schema(part) for part in self.parts], promote_options="permissive")
        if _polars_writes(schema):
            self._write_raw_polars(fh, schema)
            return
        with pq.ParquetWriter(
            fh,
            schema,
            compression=cellpy_file_v9.PARQUET_COMPRESSION,
            compression_level=cellpy_file_v9.PARQUET_COMPRESSION_LEVEL,
        ) as writer:
            for part in self.parts:
                for batch in pq.ParquetFile(part).iter_batches(batch_size=ROW_GROUP_SIZE):
                    table = pa.Table.from_batches([batch])
                    if part in self.renumber:
                        table = _renumbered(table, *self.renumber[part])
                    writer.write_table(_conform(table, schema))

    def _write_raw_polars(self, fh: IO[bytes], schema) -> None:
        """`write_raw` by polars: all cores, no pandas round trip (#1321).

        Each part is cast to the unified ``schema`` (a column a part lacks is
        null), and the file is written with that arrow schema, so it keeps the
        pandas metadata a pandas-written member has.
        """
        import shutil

        import polars as pl

        target = pl.from_arrow(schema.empty_table()).schema
        frames = []
        for part in self.parts:
            frame = pl.scan_parquet(part)
            present = frame.collect_schema().names()
            offsets, test_id_column, test_id = self.renumber.get(part, ({}, None, None))
            columns = []
            for name, dtype in target.items():
                if name not in present:
                    column = pl.lit(None).cast(dtype).alias(name)
                elif name == test_id_column:
                    column = pl.lit(test_id).cast(dtype).alias(name)
                elif offsets.get(name):
                    column = (pl.col(name) + offsets[name]).cast(dtype).alias(name)
                else:
                    column = pl.col(name).cast(dtype)
                columns.append(column)
            frames.append(frame.select(columns))
        merged = self.workdir / "raw.parquet"
        pl.concat(frames, how="vertical", parallel=False).sink_parquet(
            merged,
            arrow_schema=schema,
            compression=cellpy_file_v9.PARQUET_COMPRESSION,
            compression_level=cellpy_file_v9.PARQUET_COMPRESSION_LEVEL,
            row_group_size=ROW_GROUP_SIZE,
        )
        with open(merged, "rb") as src:
            shutil.copyfileobj(src, fh, 1 << 20)
        merged.unlink()


def _release_memory() -> None:
    """Give the C heap's free pages back to the system (glibc), between files.

    pandas and polars frames of one file leave freed but fragmented pages
    behind; over many files they add up in the peak resident memory.
    """
    import ctypes

    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):  # not glibc
        pass


def _lazy_adopt() -> bool:
    """Whether `_RawSpool.adopt` leaves the renumbering to `write_raw` (``chunk_engine = "stream"``)."""
    from cellpy import config

    return getattr(config.reader, "chunk_engine", "stream") == "stream"


def _polars_writes(schema) -> bool:
    """Whether `_RawSpool._write_raw_polars` can write a raw member of ``schema``.

    The pandas path writes object columns after turning ``None`` into NaN;
    columns of other kinds (numbers, text, dates, booleans) are the same
    either way.
    """
    import pyarrow as pa

    for field in schema:
        kind = field.type
        if not (
            pa.types.is_integer(kind)
            or pa.types.is_floating(kind)
            or pa.types.is_boolean(kind)
            or pa.types.is_string(kind)
            or pa.types.is_large_string(kind)
            or pa.types.is_timestamp(kind)
        ):
            return False
    return True


def _conform(table, schema):
    """``table`` with ``schema``'s columns, order and types (missing ones null)."""
    import pyarrow as pa

    columns = [
        (
            table.column(field.name).cast(field.type)
            if field.name in table.column_names
            else pa.nulls(table.num_rows, type=field.type)
        )
        for field in schema
    ]
    return pa.Table.from_arrays(columns, schema=schema)


def _adopted_schema(merged, part):
    """``merged`` with the ``part`` type for columns that are all null in ``merged``."""
    import pyarrow as pa

    fields = [
        part.field(field.name) if pa.types.is_null(field.type) and field.name in part.names else field
        for field in merged
    ]
    return pa.schema(fields, metadata=merged.metadata)


def _renumbered(table, offsets: dict, test_id_column: str, test_id):
    """``table`` with the offsets added to its columns and ``test_id_column`` set to ``test_id``."""
    import pyarrow as pa
    import pyarrow.compute as pc

    for name, offset in offsets.items():
        if offset:
            index = table.schema.get_field_index(name)
            column = table.column(index)
            table = table.set_column(index, name, pc.add(column, pa.scalar(offset).cast(column.type)))
    index = table.schema.get_field_index(test_id_column)
    column = pa.array(np.full(table.num_rows, test_id)).cast(table.schema.field(index).type)
    return table.set_column(index, test_id_column, column)


def _chunked_loader(instrument):
    """The loader class of ``instrument`` if it can read in chunks, else ``None``.

    Routes on the `SupportsChunkedRead` capability, not on the name, and
    imports only the named instrument's loader module.
    """
    from cellpy.readers.data_structures import generate_default_factory
    from cellpy.readers.instruments.contract import SupportsChunkedRead

    if not isinstance(instrument, str):
        return None
    try:
        loader_cls = generate_default_factory().loader_class(instrument)
    except (ValueError, ImportError, AttributeError) as exc:
        _module_logger.debug(f"no loader class for instrument {instrument!r}: {exc}")
        return None
    if isinstance(loader_cls, type) and issubclass(loader_cls, SupportsChunkedRead):
        return loader_cls
    return None


def _chunked_read(chunk_rows, instrument):
    """A new chunk reader (`ChunkReader`) of ``instrument``'s loader."""
    loader_cls = _chunked_loader(instrument)
    if loader_cls is None:
        raise ValueError(
            f"chunk_rows reads a file in row chunks, but instrument {instrument!r} lacks chunked-read support "
            "(its loader does not implement SupportsChunkedRead)"
        )
    return loader_cls.chunked_reader(chunk_rows)


def _cell_instrument(cell, kwargs: dict, mode: str = "continuation"):
    """The instrument that reads ``cell``'s next raw file (``kwargs``' in campaign mode)."""
    if mode != "continuation":
        return kwargs.get("instrument")
    return (getattr(cell.data, "_provenance", None) or {}).get("source_type") or cell.tester


def _check_chunk_rows(chunk_rows, instrument, kwargs: dict) -> None:
    if chunk_rows is None:
        return
    _chunked_read(chunk_rows, instrument)
    extra = set(kwargs.get("summary_kwargs") or {}) - {"find_ir"}
    if kwargs.get("step_kwargs") or extra:
        raise ValueError(
            "chunk_rows folds the chunks of a file like append_raw, which does not take step_kwargs "
            f"or summary_kwargs {sorted(extra)}"
        )


def _check_cycle_opening(mode: str, chunk_rows, n_files: int = 2) -> None:
    """Refuse ``cycle_opening`` where only part of the raw is in memory.

    Renumbering needs the whole raw of a test; continuation folds and chunked
    reads only hold its tail. Campaign mode renumbers each file on its own.
    """
    if chunk_rows is not None or (mode == "continuation" and n_files > 1):
        raise ValueError(
            "cycle_opening renumbers the whole raw of a test, but continuation folds and chunk_rows "
            "keep only its tail in memory; use cellpy.get([...], cycle_opening=...) or mode='campaign'"
        )


def _check_cccv_split(chunk_rows) -> None:
    """Refuse ``cccv_split`` with ``chunk_rows``: the CV part is found from the rows of the whole step."""
    if chunk_rows is not None:
        raise ValueError(
            "cccv_split needs every row of a step at once, but chunk_rows reads a file in pieces; "
            "leave out chunk_rows"
        )


def auto_chunk_rows(file_names, instrument, kwargs: dict):
    """The ``chunk_rows`` a call that gave none reads with, or ``None`` (#1314).

    A whole-file ``pec_csv`` read needs several times the file size in memory
    (about 7× with every column), so a big export is read in chunks unless
    the caller says otherwise: when the largest local raw file is at least
    ``config.reader.auto_chunk_mib`` MiB, it is read
    ``config.reader.auto_chunk_rows`` rows at a time. Off (``None``) for
    instruments without chunked-read support (`SupportsChunkedRead`), remote
    files, or keywords a chunked read refuses (``step_kwargs``,
    ``summary_kwargs`` beyond ``find_ir``, ``cycle_opening``, ``cccv_split``).
    Set ``config.reader.auto_chunk_mib = None`` to always read whole files.
    """
    from cellpy import config
    from cellpy.internals.connections import OtherPath

    threshold = getattr(config.reader, "auto_chunk_mib", None)
    if not threshold:
        return None
    if kwargs.get("step_kwargs") or set(kwargs.get("summary_kwargs") or {}) - {"find_ir"}:
        return None
    if kwargs.get("cycle_opening") is not None or kwargs.get("chunked") is not None:
        return None
    if kwargs.get("cccv_split"):
        return None
    sizes = []
    for file_name in _as_list(file_names):
        if OtherPath(file_name).is_external or not os.path.isfile(str(file_name)):
            return None
        sizes.append(os.path.getsize(str(file_name)))
    if not sizes or max(sizes) < threshold * 2**20 or _chunked_loader(instrument) is None:
        return None
    rows = getattr(config.reader, "auto_chunk_rows", 200_000)
    _module_logger.info(f"reading {instrument} in chunks of {rows} rows (largest file {max(sizes) / 2**20:.0f} MiB)")
    return rows


def _whole_file_fallback(what: str, exc: Exception) -> None:
    warnings.warn(
        f"{what}: a chunked read (switched on for a big file) refused it ({exc}); reading it whole instead. "
        "Set config.reader.auto_chunk_mib = None to always read whole files.",
        UserWarning,
        stacklevel=3,
    )


def _get(file_name, kwargs: dict, spool: _RawSpool, keep_tail: bool, chunk_rows=None):
    """``cellpy.get(file_name, **kwargs)`` with its raw rows spooled.

    With ``chunk_rows`` only the first chunk (``chunk_rows`` rows) is loaded;
    the other chunks are folded in one by one (see `_fold_chunks`).
    """
    from cellpy.readers import cellreader

    spool.begin_file()
    if chunk_rows is None:
        cell = cellreader.get(file_name, **kwargs)
    else:
        chunks = _chunked_read(chunk_rows, kwargs.get("instrument"))
        if getattr(chunks, "polars_fold", False):
            # steps and summary are made once, from the statistics of all chunks
            cell = cellreader.get(file_name, chunked=chunks, **{**kwargs, "auto_summary": False})
            find_ir = (kwargs.get("summary_kwargs") or {}).get("find_ir", True)
            if len(cell.data.raw):
                spool.start_step_stats(cell, find_ir=find_ir)
        else:
            cell = cellreader.get(file_name, chunked=chunks, **kwargs)
            if cell.data.summary is not None and not cell.data.summary.empty:
                spool.start_step_stats(cell)
        _fold_chunks(cell, chunks, spool)
    spool.flush(cell, keep_tail)
    return cell


def _fold_chunks(cell, chunks, spool: _RawSpool, shift: dict | None = None) -> None:
    """Fold the chunks ``chunks`` has left into ``cell``, and remake its steps and summary.

    A chunk ends anywhere, so its rows are not folded like a continuation
    file: they go to disk and into the step statistics (`_RawSpool.fold`), and
    the cell keeps the last row of each step. One chunk is in memory at a
    time, and a chunk costs the same wherever in the file it is. ``shift``
    holds the offsets that continue the cell's earlier files
    (``merger.shift_continuation_raw`` keywords).
    """
    from cellpy.readers.merger import shift_continuation_raw

    if shift is None and getattr(chunks, "polars_fold", False):
        return _fold_polars_chunks(cell, chunks, spool)
    s = cell.schema.raw
    find_ir = summaries.summary_has_ir(cell)
    parked = _Parked()
    try:
        while (native := chunks.next_frame()) is not None:
            if spool.steps is None:
                raise ValueError(f"{chunks.loader.name}: the first chunk gives no summary to fold the other rows into")
            raw = native.to_pandas()
            del native
            if shift is not None:
                shift_continuation_raw(raw, **shift)
            raw[s.test_id] = cell.data.active_test_id
            if list(raw.columns) != list(cell.data.raw.columns):
                raw = updating.union_raw_columns(cell, raw, chunks.loader.name)
            parked.park(cell, spool)
            spool.fold(cell, raw)
            del raw
    finally:
        chunks.close()
    parked.restore(cell, spool)
    _finish_fold(cell, chunks, spool, find_ir)


def _fold_polars_chunks(cell, chunks, spool: _RawSpool) -> None:
    """`_fold_chunks` for chunks that stay polars frames (``chunk_engine = "stream"``, #1321).

    Each chunk goes to the step statistics and to its own part file (written
    by polars). Of its rows only those that can be the first or last row of
    a step are collected (the rows where the step changes, and the chunk's
    first and last row); `_RawSpool._keep` picks the rows to keep from them
    at the end. There is no pandas copy of a chunk and no rebuilt
    ``cell.data.raw`` per chunk. The cell ends with the same raw rows, steps
    and summary as `_fold_chunks` gives.
    """
    import polars as pl

    s = cell.schema.raw
    keys = [s.test_id, s.cycle_num, s.step_num]
    if spool.steps is None:
        raise ValueError(f"{chunks.loader.name}: the first chunk gives no summary to fold the other rows into")
    columns = list(cell.data.raw.columns)
    template = pl.from_pandas(cell.data.raw.head(1))
    test_id = pl.lit(cell.data.active_test_id).cast(template.schema[s.test_id]).alias(s.test_id)
    changes = pl.any_horizontal([pl.col(k) != pl.col(k).shift(1) for k in keys]) | pl.any_horizontal(
        [pl.col(k) != pl.col(k).shift(-1) for k in keys]
    )
    edge = (pl.int_range(pl.len()) == 0) | (pl.int_range(pl.len()) == pl.len() - 1)
    find_ir = spool.steps.find_ir if spool.steps.find_ir is not None else summaries.summary_has_ir(cell)
    candidates = []
    try:
        while (native := chunks.next_frame()) is not None:
            rows = native.with_columns(test_id)
            del native
            if rows.columns != columns:
                rows = _union_polars_columns(rows, template, chunks.loader.name)
            spool.steps.add(rows)
            spool.write_part(rows)
            candidates.append(updating.align_dtypes(rows.filter(changes.fill_null(True) | edge), template))
            spool.peak_rows = max(spool.peak_rows, rows.height)
            del rows
    finally:
        chunks.close()
    if candidates:
        tail = pl.concat(candidates, how="vertical_relaxed").to_pandas()
        updating.widen_raw_for(cell, tail)
        tail = tail.astype({name: cell.data.raw[name].dtype for name in columns}, copy=False)
        raw = externals.pandas.concat([cell.data.raw, tail], ignore_index=True)
        # every row of ``raw`` is on disk; keep the first / last rows of the steps among them
        spool.n_kept = 0
        spool._kept_datapoints = None
        spool._keep(cell, raw, keep_tail=False)
    _finish_fold(cell, chunks, spool, find_ir)


def _finish_fold(cell, chunks, spool: _RawSpool, find_ir: bool) -> None:
    """Remake the steps and summary after the last chunk, and finish the file's record."""
    if spool.steps is not None:
        spool.steps.summarize(cell, find_ir=find_ir)
    apply_int_columns(cell, chunks, spool)
    chunks.finish(cell.data)


def apply_int_columns(cell, chunks, spool: _RawSpool) -> None:
    """Give the columns ``chunks`` read as floats but found to be all integers the int64 dtype.

    ``pandas.read_csv`` reads a column of integers as int64. The stream
    engine (#1321) can only tell at the end of the file, so it reads such
    columns as floats. Here the parts of the file are marked to be stored as
    int64 (`_RawSpool.write_raw` then gives the column the common type of all
    files' parts, as ``pd.concat`` would), and the kept rows become int64
    where every file read so far has the column as integers.
    """
    import pyarrow as pa

    names = [name for name in getattr(chunks, "int_columns", ()) if name in cell.data.raw.columns]
    if not names:
        return
    for part in spool.parts[spool.file_start :]:
        spool.part_casts.setdefault(part, {}).update({name: pa.int64() for name in names})
    before = spool.dtypes_before
    for name in names:
        if before is None or (name in before and before[name].kind in "iu"):
            cell.data.raw[name] = cell.data.raw[name].astype("int64")


def _union_polars_columns(rows, template, source: str):
    """``rows`` with ``template``'s columns in its order (missing ones null); a new column is refused."""
    import polars as pl

    added = [name for name in rows.columns if name not in template.columns]
    if added:
        from cellpy.readers.instruments.pec_csv_stream import EngineFallback

        raise EngineFallback(f"{source}: a chunk has columns the first chunk has not: {added}")
    return rows.select(
        [
            pl.col(name) if name in rows.columns else pl.lit(None, dtype=dtype).alias(name)
            for name, dtype in template.schema.items()
        ]
    )


class _StepStats:
    """Per-step statistics of raw rows that are no longer in memory.

    A step is all the rows of one step number in a cycle, and a cycle can come
    back to the same step number many times, so a step is not complete before
    its cycle is. To make the steps of a cycle that is read in chunks without
    holding its rows, each chunk is reduced to the statistics of its steps
    (``cellpycore.step_stats``: count, mean, variance, min, max, first and
    last of each signal), which are merged into those of the chunks before
    it. The step table is made from the merged statistics; means and
    standard deviations equal those of the rows within floating-point
    rounding, everything else exactly. The summary reads the last raw row of
    each step only, and `_RawSpool` keeps those rows.

    The statistics start at the last cycle the cell has when they are made:
    the steps of the cycles before it are final. Every raw row from that
    cycle on goes through `add` once, in order.
    """

    def __init__(self, cell, find_ir: bool | None = None):
        """Statistics that continue ``cell``'s steps and summary.

        With ``find_ir`` the cell is a fresh read of one file with raw rows
        and no steps or summary yet (``cellpy.get(..., auto_summary=False)``):
        the statistics start at its first row, and the summary is made once,
        at the end, with ``find_ir``.
        """
        self.schema = cell.core.schema
        #: statistics of the cycles that have ended, and of the last cycle so far
        self.finished = []
        self.open = None
        self.find_ir = find_ir
        if find_ir is not None:
            self.first_cycle = cell.data.raw[self.schema.raw.cycle_num].min()
            self.earlier_steps = None
            return
        steps, summary = cell.data.steps, cell.data.summary
        columns = cell.schema.steps
        if steps is None or summary is None or steps.empty or summary.empty:
            raise ValueError("the cell has no steps and summary to continue; cannot fold chunks into it")
        if columns.test_id in steps.columns and steps[columns.test_id].nunique() > 1:
            raise ValueError("the cell holds more than one test; a chunked read continues a single test")
        self.first_cycle = steps[columns.cycle_num].max()
        self.earlier_steps = steps[steps[columns.cycle_num] < self.first_cycle].reset_index(drop=True)

    def add(self, raw) -> None:
        """Merge in the statistics of the rows ``raw`` (pandas or polars), which follow the rows added before."""
        import polars as pl
        from cellpycore.step_stats import merge_step_stats, partial_step_stats

        from cellpy.readers.native_core import _core_raw

        cycle = self.schema.raw.cycle_num
        if isinstance(raw, pl.DataFrame):
            rows = raw.select([column for column in self.schema.raw.dtype_map() if column in raw.columns])
        else:
            rows = _core_raw(raw, self.schema)
        rows = rows.filter(pl.col(cycle) >= self.first_cycle)
        if rows.is_empty():
            return
        stats = partial_step_stats(rows, schema=self.schema)
        if self.open is not None:
            if stats[cycle].min() < self.open[cycle].max():
                raise RuntimeError("cycle numbers go back between chunks; cannot stream")
            stats = merge_step_stats(self.open, stats, schema=self.schema)
        in_last_cycle = pl.col(cycle) == stats[cycle].max()
        self.finished.append(stats.filter(~in_last_cycle))
        self.open = stats.filter(in_last_cycle)

    def summarize(self, cell, find_ir: bool) -> None:
        """Remake ``cell``'s steps (from the statistics) and its summary.

        The steps of the cycles that have ended are final after this; only
        the statistics of the last cycle are kept.
        """
        import polars as pl

        stats = pl.concat([*self.finished, self.open], how="diagonal_relaxed")
        summaries.summarize_step_stats(cell, self.earlier_steps, stats, find_ir=find_ir)
        self.find_ir = None
        steps, cycle = cell.data.steps, cell.schema.steps.cycle_num
        self.first_cycle = self.open[self.schema.raw.cycle_num].max()
        self.earlier_steps = steps[steps[cycle] < self.first_cycle].reset_index(drop=True)
        self.finished = []


class _Parked:
    """Kept raw rows, set aside while chunks are folded.

    The cell keeps the last raw row of every step, and `_RawSpool.fold` goes
    through all the rows in the cell. With all kept rows in the cell a chunk
    costs more the further into the file it is. Before each chunk the kept
    rows but the last one (which tells whether the chunk continues its step)
    are moved here; they go back when the file is read, for the summary. The
    parked rows are on disk already (`_RawSpool`), so only the spool's count
    of kept rows changes.
    """

    def __init__(self):
        self.raw = []

    def park(self, cell, spool: "_RawSpool") -> None:
        n_rows = spool.n_kept - 1
        if n_rows > 0:
            raw = cell.data.raw
            self.raw.append(raw.iloc[:n_rows])
            cell.data.raw = raw.iloc[n_rows:].reset_index(drop=True)
            spool.unkeep(n_rows)

    def restore(self, cell, spool: "_RawSpool") -> None:
        if self.raw:
            n_rows = sum(len(frame) for frame in self.raw)
            cell.data.raw = externals.pandas.concat([*self.raw, cell.data.raw], ignore_index=True)
            spool.rekeep(cell, n_rows)
            self.raw = []


def _as_list(file_names) -> list:
    if isinstance(file_names, (str, os.PathLike)):
        return [file_names]
    return list(file_names)


@contextmanager
def _skipping_empty(file_name, empty_files: list | None = None):
    """Note ``file_name`` in ``empty_files`` if reading it raises `EmptyRawFile`.

    ``empty_files=None`` means that empty files are not to be skipped: the
    exception passes through.
    """
    try:
        yield
    except EmptyRawFile:
        if empty_files is None:
            raise
        _module_logger.debug(f"{file_name} has no data rows; skipping it")
        empty_files.append(file_name)


def _report_skipped(what: str, empty_files: list, skipped: list) -> None:
    """Warn about the files left out and add them to the caller's ``skipped`` list, in file order."""
    if not empty_files:
        return
    names = ", ".join(Path(str(f)).name for f in empty_files)
    warnings.warn(
        f"{what}: skipped {len(empty_files)} raw file(s) without data rows: {names}",
        UserWarning,
        stacklevel=3,
    )
    if skipped is not None:
        skipped.extend(empty_files)


def _check_mode(mode: str) -> None:
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; use one of {MODES}")


def _local_target(path: PathLike) -> Path:
    from cellpy.internals.connections import OtherPath

    if OtherPath(path).is_external:
        raise ValueError(f"{path}: streaming to a remote path is not supported")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _fold(cell, file_name, mode: str, kwargs: dict, spool: _RawSpool, chunk_rows=None) -> None:
    """Fold one more raw file into ``cell`` and spool its raw rows."""
    from cellpy.readers import cellreader

    if chunk_rows is None:
        if mode == "continuation":
            if spool.steps is not None:
                raise RuntimeError("the rows of the last cycle are not in memory; cannot append a whole file")
            cell.append_raw([file_name], **kwargs)
        else:
            cell.merge(cellreader.get(file_name, **kwargs), mode="campaign")
        spool.flush(cell, keep_tail=mode == "continuation")
    elif mode == "continuation":
        if updating.raw_file_recorded(cell, file_name):
            return
        chunks = _chunked_read(chunk_rows, _cell_instrument(cell, kwargs))
        raw_loading.ensure_loader(cell, **kwargs)
        spool.start_step_stats(cell)
        spool.begin_file(cell)  # after the rows of the files before are written
        shift = updating.append_raw_file(cell, file_name, fold=lambda rows: spool.fold(cell, rows), chunked=chunks)
        _fold_chunks(cell, chunks, spool, shift)
    else:
        subspool = spool.subspool()
        source = _get(file_name, kwargs, subspool, False, chunk_rows)
        cell.merge(source, mode="campaign")
        spool.adopt(cell, subspool, source.data.raw, keep_tail=False)


#: files read before they are merged into the cell at once (`_merge_all`)
MERGE_BATCH = 16


def _merge_all(cell, file_names, kwargs: dict, spool: _RawSpool, chunk_rows, empty_files: list | None = None) -> None:
    """Read each file into its own spool and merge them into ``cell`` in order (campaign).

    Gives what one `_fold` per file gives, but faster (#1321):

    - files are read biggest first; with ``config.reader.build_read_workers``
      above 1, that many at a time, in threads (most of a read is polars,
      which runs without the GIL), as long as together they take no more
      memory than reading the biggest file alone (`_read_memory`). Results
      held for the merge, and how much memory the files really take, still
      raise the peak somewhat (90 PEC exports: 2 workers, about 25% faster and
      5-10% more memory);
    - the cell's frames are joined once per `MERGE_BATCH` files read, not
      once per file.

    Add files without data rows to ``empty_files`` in merge order, even for repeated paths.
    """
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    from cellpy import config
    from cellpy.readers import thread_warnings

    file_names = list(file_names)
    sizes = [_read_memory(name) for name in file_names]
    budget = max(sizes, default=0)
    workers = max(1, int(getattr(config.reader, "build_read_workers", 1) or 1))
    pending = sorted(range(len(file_names)), key=lambda i: -sizes[i])  # biggest first
    done = {}  # index -> (spool, cell), or None for a skipped file
    merged = 0

    def read(index):
        subspool = spool.subspool()
        try:
            source = _get(file_names[index], kwargs, subspool, False, chunk_rows)
        except EmptyRawFile:
            if empty_files is None:
                raise
            return None  # record the skip in merge_ready, not in worker completion order
        _release_memory()
        _module_logger.info(f"build_cellpy_file: read {Path(str(file_names[index])).name}")
        return subspool, source

    def merge_ready():
        # merge the files read so far, in file order, a batch at a time
        nonlocal merged
        ready = merged
        while ready in done:
            ready += 1
        if ready - merged >= MERGE_BATCH or ready == len(file_names):
            sources = []
            for i in range(merged, ready):
                source = done.pop(i)
                if source is None:
                    empty_files.append(file_names[i])
                else:
                    sources.append(source)
            _merge_sources(cell, spool, sources)
            merged = ready

    if workers == 1:
        for index in pending:
            done[index] = read(index)
            merge_ready()
        return
    with thread_warnings.threads(), ThreadPoolExecutor(workers) as pool:
        running = {}
        while pending or running:
            used = sum(sizes[i] for i in running.values())
            for index in list(pending):
                if len(running) >= workers:
                    break
                if running and used + sizes[index] > budget:
                    continue
                pending.remove(index)
                running[pool.submit(read, index)] = index
                used += sizes[index]
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                done[running.pop(future)] = future.result()
            merge_ready()


def _read_memory(name) -> float:
    """About how much memory reading the file ``name`` takes, in bytes (infinite when unknown: read alone).

    Measured on PEC exports (#1321): a small file, read whole, takes about
    2.5 times its size; a big one, read in chunks, about half its size plus
    300 MiB.
    """
    try:
        size = float(os.path.getsize(name))
    except (OSError, TypeError, ValueError):
        return float("inf")
    return min(2.5 * size, 0.5 * size + 300 * 2**20)


def _merge_sources(cell, spool: _RawSpool, sources: list) -> None:
    if not sources:
        return
    cell.merge([source for _, source in sources], mode="campaign")
    spool.adopt_many(cell, [(subspool, source.data.raw) for subspool, source in sources], keep_tail=False)
    sources.clear()
    _release_memory()


def _save(cell, path: Path, spool: _RawSpool) -> None:
    units = None
    try:
        units = cell.cellpy_units.to_frame()["value"].to_dict()
    except Exception:  # noqa: BLE001 - units are optional in meta.json (as in CellpyCell.save)
        _module_logger.debug("could not serialize cellpy_units for v9 meta", exc_info=True)
    cellpy_file_v9.save(cell.data, path, cellpy_units=units, raw_writer=spool.write_raw)


def build_cellpy_file(
    file_names: Sequence[PathLike],
    path: PathLike,
    *,
    mode: str = "continuation",
    overwrite: bool = False,
    chunk_rows: int | None = None,
    skip_empty: bool = False,
    skipped: list | None = None,
    **get_kwargs,
) -> Path:
    """Build a v9 ``.cellpy`` from many raw files without holding the merged raw.

    The first file is loaded with ``cellpy.get(file_names[0], **get_kwargs)``.
    Each further file is then folded in and its raw rows spooled to disk:

    - ``mode="continuation"``: the files are one test resumed across files,
      folded with `CellpyCell.append_raw` (data points and cycles continue, test
      time is shifted). Same frames as ``cellpy.get(f1)`` followed by
      ``append_raw([f2, ..., fN])``; steps and summary also equal a
      multi-file ``cellpy.get([f1, ..., fN])``.
    - ``mode="campaign"``: each file is a distinct test, loaded with
      ``cellpy.get(f, **get_kwargs)`` and folded with
      ``merge(..., mode="campaign")``, as BatBase's ``load_merged_cell`` does.

    ``config.reader.max_raw_files_to_merge`` does not apply: memory is bounded
    by the largest single file (plus one row per step), not by the file count.
    With ``chunk_rows`` (``pec_csv`` only) it is bounded by ``chunk_rows``
    instead: each file is read that many rows at a time, so one big export
    never sits in memory whole. Raw and summary are the same as without
    ``chunk_rows``; so are the steps, except that their means and standard
    deviations are merged from the chunks and can differ in the last digits.
    Temporary parquet parts are written next to ``path`` and removed afterwards.

    Args:
        file_names: raw files, in order.
        path: the ``.cellpy`` file to write (atomically).
        mode: ``"continuation"`` (default) or ``"campaign"``.
        overwrite: replace an existing ``path``.
        chunk_rows: read each raw file this many rows at a time (``pec_csv``
            only; ``None``, the default, reads each file whole, except a local
            ``pec_csv`` file of at least ``config.reader.auto_chunk_mib`` MiB, which
            is read ``config.reader.auto_chunk_rows`` rows at a time; see
            `auto_chunk_rows`). A chunk can end inside a cycle, so memory
            follows ``chunk_rows`` however long the cycles are. Smaller is
            leaner and slower; a few hundred thousand rows suits a 1 GiB
            export.
        skip_empty: leave out raw files that have no data rows (a header
            only, from a test that never ran), with one warning that names
            them. By default such a file raises `EmptyRawFile`. Files that
            are missing or cannot be read always raise.
        skipped: a list that the files left out by ``skip_empty`` are added
            to, as given in ``file_names``.
        **get_kwargs: forwarded to ``cellpy.get`` (``instrument``, ``mass``,
            ``nominal_capacity``, ``cell_name``, ...). ``cell_name`` is stored
            on the written file. In continuation mode, or with
            ``chunk_rows``, rows are folded like ``append_raw``, which does
            not take ``step_kwargs`` or ``summary_kwargs`` (other than
            ``find_ir``), so those raise.

    Returns:
        The written path. Open it with ``cellpy.get(path, load_raw=False)``
        to read steps / summary without the raw rows.

    Raises:
        EmptyRawFile: a raw file has no data rows (with ``skip_empty``: none
            of the files has).
        FileExistsError: ``path`` exists and ``overwrite`` is False.
        ValueError: unknown ``mode``, no files, unsupported kwargs, a
            remote ``path``, or ``chunk_rows`` with an instrument that lacks
            chunked-read support (all but ``pec_csv``).
    """
    _check_mode(mode)
    # cellpy.get(chunk_rows=) keeps this cell so a v9 round trip does not drop
    # loader custom_info (pec_metadata). Not a public argument.
    keep_cell = get_kwargs.pop("_keep_cell", None)
    files = _as_list(file_names)
    if not files:
        raise ValueError("build_cellpy_file needs at least one raw file")
    if get_kwargs.get("auto_summary") is False:
        raise ValueError("build_cellpy_file always makes steps and summary (auto_summary=False given)")
    if mode == "continuation":
        extra = set(get_kwargs.get("summary_kwargs") or {}) - {"find_ir"}
        if get_kwargs.get("step_kwargs") or extra:
            raise ValueError(
                "continuation mode folds files with append_raw, which does not take step_kwargs "
                f"or summary_kwargs {sorted(extra)}; use mode='campaign' or cellpy.get"
            )
    _check_chunk_rows(chunk_rows, get_kwargs.get("instrument"), get_kwargs)
    if get_kwargs.get("cycle_opening") is not None:
        _check_cycle_opening(mode, chunk_rows, n_files=len(files))
    if get_kwargs.get("cccv_split"):
        _check_cccv_split(chunk_rows)
    path = _local_target(path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists (pass overwrite=True to replace it)")

    empty_files = [] if skip_empty else None
    built = None
    if chunk_rows is None:
        auto = auto_chunk_rows(files, get_kwargs.get("instrument"), get_kwargs)
        if auto is not None:
            try:
                built = _build(files, path, mode, auto, get_kwargs, keep_cell, empty_files)
            except EmptyRawFile:
                raise  # no rows to find by reading the file whole either
            except LoaderError as exc:
                _whole_file_fallback("build_cellpy_file", exc)
    if built is None:
        built = _build(files, path, mode, chunk_rows, get_kwargs, keep_cell, empty_files)
    _report_skipped("build_cellpy_file", empty_files, skipped)
    return built


def _engine_fallback(run):
    """``run()``; when the stream engine gives up on a file, ``run()`` again with the spool engine."""
    from cellpy import config
    from cellpy.readers.instruments.pec_csv_stream import EngineFallback

    try:
        return run()
    except EngineFallback as reason:
        _module_logger.info(f"chunk_engine 'stream' cannot read this file the same way ({reason}); using 'polars'")
        engine = config.reader.chunk_engine
        config.reader.chunk_engine = "polars"
        try:
            return run()
        finally:
            config.reader.chunk_engine = engine


def _build(files: list, path: Path, mode: str, chunk_rows, get_kwargs: dict, keep_cell, empty_files=None) -> Path:
    """`build_cellpy_file` once its arguments are checked."""
    return _engine_fallback(lambda: _build_once(files, path, mode, chunk_rows, get_kwargs, keep_cell, empty_files))


def _build_once(files: list, path: Path, mode: str, chunk_rows, get_kwargs: dict, keep_cell, empty_files=None) -> Path:
    keep_tail = mode == "continuation"
    if empty_files is not None:
        empty_files.clear()  # a second run (see `_engine_fallback`) finds them again
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.raw-") as workdir:
        spool = _RawSpool(Path(workdir))
        cell = None
        remaining = list(files)
        while cell is None:
            if not remaining:
                raise EmptyRawFile(f"none of the {len(files)} raw files has data rows")
            file_name = remaining.pop(0)
            with _skipping_empty(file_name, empty_files):
                cell = _get(file_name, get_kwargs, spool, keep_tail, chunk_rows)
        fold_kwargs = {} if mode == "continuation" else get_kwargs
        if mode == "campaign" and chunk_rows is not None and _lazy_adopt():
            _merge_all(cell, remaining, get_kwargs, spool, chunk_rows, empty_files)
        else:
            for file_name in remaining:
                with _skipping_empty(file_name, empty_files):
                    _fold(cell, file_name, mode, fold_kwargs, spool, chunk_rows)
                _release_memory()
                _module_logger.info(
                    f"build_cellpy_file: folded {Path(str(file_name)).name} ({spool.n_kept} rows kept)"
                )
        _save(cell, path, spool)
    if keep_cell is not None:
        keep_cell.append(cell)
    n_read = len(files) - len(empty_files or [])
    _module_logger.info(f"build_cellpy_file: wrote {path} from {n_read} raw file(s); peak {spool.peak_rows} rows")
    return path


def append_to_cellpy_file(
    path: PathLike,
    file_names: Sequence[PathLike],
    *,
    mode: str = "continuation",
    out: PathLike = None,
    chunk_rows: int | None = None,
    skip_empty: bool = False,
    skipped: list | None = None,
    **kwargs,
) -> list:
    """Append new raw files to an existing v9 ``.cellpy`` in bounded memory.

    The file's raw rows are never loaded as a whole: they are copied to the new
    file one row group at a time, keeping only the rows the step table and
    summary need. Only raw files not recorded in the cellpy-file (name, size and
    mtime) are read, so the full, growing file list can be passed every time.
    ``mode="continuation"`` gives the same frames as ``cellpy.get(path)``
    followed by ``append_raw(file_names)``; ``mode="campaign"`` as
    ``merge(cellpy.get(f), mode="campaign")`` per new file.

    Args:
        path: an existing v9 ``.cellpy`` file.
        file_names: raw files, in order.
        mode: ``"continuation"`` (default) or ``"campaign"``.
        out: where to write the result (default: replace ``path`` atomically).
        chunk_rows: read each new raw file this many rows at a time
            (``pec_csv`` only), as in `build_cellpy_file`.
        skip_empty: leave out new raw files that have no data rows, with a
            warning, as in `build_cellpy_file`. A file left out is not
            recorded, so it is read again by the next call that lists it, and
            appended once it has rows.
        skipped: a list that the files left out by ``skip_empty`` are added to.
        **kwargs: continuation: forwarded to ``append_raw`` (loader keywords
            such as ``model``); campaign: forwarded to ``cellpy.get`` for each
            new file (``instrument``, ``mass``, ...).

    Returns:
        list: names of the appended files (empty, and nothing written, when
        every file was already recorded or left out by ``skip_empty``).

    Raises:
        EmptyRawFile: a new raw file has no data rows and ``skip_empty`` is False.
        ValueError: a recorded file changed on disk, ``path`` is not a v9
            file, unknown ``mode``, or ``chunk_rows`` for a cell whose instrument
            lacks chunked-read support (all but ``pec_csv``).
    """
    from cellpy.readers import cellreader

    _check_mode(mode)
    path = Path(path)
    cell = cellreader.get(path, load_raw=False)
    curation.refuse_only_processed(cell.data, "append_to_cellpy_file()")
    if chunk_rows is not None:
        _check_chunk_rows(chunk_rows, _cell_instrument(cell, kwargs, mode), kwargs)
    new_files = [f for f in _as_list(file_names) if not updating.raw_file_recorded(cell, f)]
    if not new_files:
        _module_logger.info(f"append_to_cellpy_file: every file is already part of {path.name}")
        return []
    if cell.cycle_opening is not None:
        _check_cycle_opening(mode, chunk_rows)
        if mode == "campaign":
            kwargs.setdefault("cycle_opening", cell.cycle_opening)
    if cell.data.cccv_split:
        _check_cccv_split(chunk_rows)
        if mode == "campaign":
            kwargs.setdefault("cccv_split", cell.data.cccv_split)
    out = _local_target(out if out is not None else path)

    empty_files = [] if skip_empty else None
    appended = None
    if chunk_rows is None and cell.cycle_opening is None and not cell.data.cccv_split:
        auto = auto_chunk_rows(new_files, _cell_instrument(cell, kwargs, mode), kwargs)
        if auto is not None:
            try:
                appended = _append(cell, path, new_files, mode, out, auto, kwargs, empty_files)
            except EmptyRawFile:
                raise  # no rows to find by reading the file whole either
            except LoaderError as exc:
                _whole_file_fallback("append_to_cellpy_file", exc)
                cell = cellreader.get(path, load_raw=False)
    if appended is None:
        appended = _append(cell, path, new_files, mode, out, chunk_rows, kwargs, empty_files)
    _report_skipped("append_to_cellpy_file", empty_files, skipped)
    return appended


def _append(
    cell, path: Path, new_files: list, mode: str, out: Path, chunk_rows, kwargs: dict, empty_files=None
) -> list:
    """`append_to_cellpy_file` once its arguments are checked."""
    from cellpy.readers import cellreader

    cells = [cell]

    def run():
        if cells[0] is None:  # the first run changed the cell: open it again
            cells[0] = cellreader.get(path, load_raw=False)
        current, cells[0] = cells[0], None
        return _append_once(current, path, new_files, mode, out, chunk_rows, kwargs, empty_files)

    return _engine_fallback(run)


def _append_once(
    cell, path: Path, new_files: list, mode: str, out: Path, chunk_rows, kwargs: dict, empty_files=None
) -> list:
    keep_tail = mode == "continuation"
    appended = []
    if empty_files is not None:
        empty_files.clear()  # a second run (see `_engine_fallback`) finds them again
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}.raw-") as workdir:
        spool = _RawSpool(Path(workdir))
        if keep_tail and chunk_rows is not None:
            spool.steps = _StepStats(cell)
        spool.copy_existing(cell, path, keep_tail)
        for file_name in new_files:
            with _skipping_empty(file_name, empty_files):
                _fold(cell, file_name, mode, kwargs, spool, chunk_rows)
                appended.append(Path(str(file_name)).name)
        if not appended:
            _module_logger.info(f"append_to_cellpy_file: no new file has data rows; {path.name} is unchanged")
            return []
        _save(cell, out, spool)
    _module_logger.info(f"append_to_cellpy_file: appended {appended} to {out}; peak {spool.peak_rows} rows")
    return appended
