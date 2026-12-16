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
from pathlib import Path
from typing import IO, Sequence, Union

import numpy as np

from cellpy.readers import externals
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
    """

    def __init__(self, workdir: Path, keep_step_starts: bool = False):
        self.workdir = workdir
        self.keep_step_starts = keep_step_starts
        self.parts: list[Path] = []
        self.n_kept = 0
        self.peak_rows = 0
        self._kept_datapoints = None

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
        offsets = {}
        for column in (s.datapoint_num, s.cycle_num):
            offset = np.unique(merged[column].to_numpy() - rows[column].to_numpy())
            if len(offset) != 1:
                raise RuntimeError(f"cannot follow how the merge renumbered {column}; cannot stream")
            offsets[column] = offset[0].item()
        test_ids = merged[s.test_id].unique()
        if len(test_ids) != 1:
            raise RuntimeError("the merged file's rows got more than one test id; cannot stream")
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
                    table = _renumbered(pa.Table.from_batches([batch]), offsets, s.test_id, test_ids[0])
                    writer.write_table(_conform(table, schema))
            parquet.close()
            part.unlink()
        source.parts = []
        self._keep(cell, raw, keep_tail)

    def copy_existing(self, cell, source: Path, keep_tail: bool) -> None:
        """Copy ``source``'s raw member to a part, keeping the rows ``cell`` needs.

        ``cell`` is ``source`` loaded with ``load_raw=False``. Read one row
        group at a time; the rows are copied as stored.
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
                    if self.n_kept:
                        frame = externals.pandas.concat([cell.data.raw, frame], ignore_index=True)
                    self._keep(cell, frame, keep_tail)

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

        schema = pa.unify_schemas([pq.read_schema(part) for part in self.parts], promote_options="permissive")
        with pq.ParquetWriter(
            fh,
            schema,
            compression=cellpy_file_v9.PARQUET_COMPRESSION,
            compression_level=cellpy_file_v9.PARQUET_COMPRESSION_LEVEL,
        ) as writer:
            for part in self.parts:
                for batch in pq.ParquetFile(part).iter_batches(batch_size=ROW_GROUP_SIZE):
                    writer.write_table(_conform(pa.Table.from_batches([batch]), schema))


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


def _chunked_read(chunk_rows):
    """The chunk reader for ``config.reader.chunk_engine`` (``"polars"`` or ``"pandas"``)."""
    from cellpy import config

    engine = getattr(config.reader, "chunk_engine", "polars")
    if engine == "pandas":
        from cellpy.readers.instruments.pec_csv import ChunkedRead

        return ChunkedRead(chunk_rows)
    if engine != "polars":
        raise ValueError(f"config.reader.chunk_engine must be 'polars' or 'pandas', got {engine!r}")
    from cellpy.readers.instruments.pec_csv_spool import SpooledRead

    return SpooledRead(chunk_rows)


def _check_chunk_rows(chunk_rows, instrument, kwargs: dict) -> None:
    if chunk_rows is None:
        return
    _chunked_read(chunk_rows)
    if instrument != "pec_csv":
        raise ValueError(f"chunk_rows reads pec_csv exports in row chunks; got instrument={instrument!r}")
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


def auto_chunk_rows(file_names, instrument, kwargs: dict):
    """The ``chunk_rows`` a call that gave none reads with, or ``None`` (#1314).

    A whole-file ``pec_csv`` read needs several times the file size in memory
    (about 7× with every column), so a big export is read in chunks unless
    the caller says otherwise: when the largest local raw file is at least
    ``config.reader.auto_chunk_mib`` MiB, it is read
    ``config.reader.auto_chunk_rows`` rows at a time. Off (``None``) for other
    instruments, remote files, or keywords a chunked read refuses
    (``step_kwargs``, ``summary_kwargs`` beyond ``find_ir``, ``cycle_opening``).
    Set ``config.reader.auto_chunk_mib = None`` to always read whole files.
    """
    from cellpy import config
    from cellpy.internals.connections import OtherPath

    threshold = getattr(config.reader, "auto_chunk_mib", None)
    if not threshold or instrument != "pec_csv":
        return None
    if kwargs.get("step_kwargs") or set(kwargs.get("summary_kwargs") or {}) - {"find_ir"}:
        return None
    if kwargs.get("cycle_opening") is not None or kwargs.get("chunked") is not None:
        return None
    sizes = []
    for file_name in _as_list(file_names):
        if OtherPath(file_name).is_external or not os.path.isfile(str(file_name)):
            return None
        sizes.append(os.path.getsize(str(file_name)))
    if not sizes or max(sizes) < threshold * 2**20:
        return None
    rows = getattr(config.reader, "auto_chunk_rows", 200_000)
    _module_logger.info(f"reading pec_csv in chunks of {rows} rows (largest file {max(sizes) / 2**20:.0f} MiB)")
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

    With ``chunk_rows`` only the first chunk (about ``chunk_rows`` rows, up
    to the end of a cycle) is loaded; the other chunks are folded in one by
    one (see `_fold_chunks`).
    """
    from cellpy.readers import cellreader

    if chunk_rows is None:
        cell = cellreader.get(file_name, **kwargs)
    else:
        chunks = _chunked_read(chunk_rows)
        cell = cellreader.get(file_name, chunked=chunks, **kwargs)
        _fold_chunks(cell, chunks, spool)
    spool.flush(cell, keep_tail)
    return cell


def _fold_chunks(cell, chunks, spool: _RawSpool, shift: dict = None) -> None:
    """Fold the chunks ``chunks`` has left into ``cell``, as `CellpyCell.append_raw` folds a file.

    The rows in memory are spooled before each chunk is read, keeping the last
    row of each step and the last cycle (as between continuation files), so
    one chunk plus the kept rows is in memory at a time. ``shift`` holds the
    offsets that continue the cell's earlier files
    (``_shift_continuation_raw`` keywords).
    """
    from cellpy.readers.cellreader import _shift_continuation_raw

    s = cell.schema.raw
    find_ir = cell._summary_has_ir()
    columns = list(cell.data.raw.columns)
    parked = _Parked()
    try:
        while True:
            spool.flush(cell, keep_tail=True)
            native = chunks.next_frame()
            if native is None:
                break
            if chunks.exhausted:
                parked.restore(cell, spool)
            else:
                parked.park(cell, spool)
            if cell.data.summary is None or cell.data.summary.empty:
                raise ValueError(f"{chunks.loader.name}: the first chunk gives no summary to fold the other rows into")
            raw = native.to_pandas()
            del native
            if shift is not None:
                _shift_continuation_raw(raw, **shift)
            raw[s.test_id] = cell.data.active_test_id
            if list(raw.columns) != columns:
                mismatch = sorted(set(raw.columns) ^ set(columns))
                if mismatch:
                    raise ValueError(f"{chunks.loader.name}: raw columns differ between chunks ({mismatch})")
                raw = raw[columns]
            cell._fold_continuation_raw(raw, find_ir=find_ir)
            del raw
    finally:
        chunks.close()
    if parked:
        raise RuntimeError("the last chunk of the file was not recognised; cannot stream")
    chunks.finish(cell.data)


def _first_true(mask) -> int:
    """Index of the first ``True`` in ``mask`` (its length when there is none)."""
    hits = np.flatnonzero(mask)
    return int(hits[0]) if len(hits) else len(mask)


class _Parked:
    """Raw rows and steps of finished cycles, set aside while chunks are folded.

    Each fold rebuilds the summary from all steps and kept raw rows in the
    cell, so with all of them in the cell a fold costs more the further into
    the file it is (a long export folds in time that grows with the square of
    its length). Before every chunk but the last, the kept raw rows and the
    steps of all cycles before the last one are moved here; the fold only
    needs the last cycle to continue the step table. They go back before the
    last chunk, whose fold then builds the summary of the whole file from the
    same rows and steps as without parking. The parked raw rows are on disk
    already (`_RawSpool`), so only the spool's count of kept rows changes.
    """

    def __init__(self):
        self.raw = []
        self.steps = []

    def __bool__(self):
        return bool(self.raw or self.steps)

    def park(self, cell, spool: "_RawSpool") -> None:
        data = cell.data
        raw, steps = data.raw, data.steps
        if steps is None or not len(steps) or not len(raw):
            return
        cycle_column = cell.schema.raw.cycle_num
        last = raw[cycle_column].iloc[-1]
        n_raw = _first_true(raw[cycle_column].to_numpy() >= last)
        n_raw = min(n_raw, spool.n_kept)
        step_cycles = steps[cell.schema.steps.cycle_num].to_numpy()
        n_steps = _first_true(step_cycles >= last)
        if n_raw:
            self.raw.append(raw.iloc[:n_raw])
            data.raw = raw.iloc[n_raw:].reset_index(drop=True)
            spool.unkeep(n_raw)
        if n_steps:
            self.steps.append(steps.iloc[:n_steps])
            data.steps = steps.iloc[n_steps:].reset_index(drop=True)

    def restore(self, cell, spool: "_RawSpool") -> None:
        pd = externals.pandas
        data = cell.data
        if self.raw:
            n_raw = sum(len(frame) for frame in self.raw)
            data.raw = pd.concat([*self.raw, data.raw], ignore_index=True)
            spool.rekeep(cell, n_raw)
        if self.steps:
            data.steps = pd.concat([*self.steps, data.steps], ignore_index=True)
        self.raw, self.steps = [], []


def _as_list(file_names) -> list:
    if isinstance(file_names, (str, os.PathLike)):
        return [file_names]
    return list(file_names)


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
            cell.append_raw([file_name], **kwargs)
        else:
            cell.merge(cellreader.get(file_name, **kwargs), mode="campaign")
        spool.flush(cell, keep_tail=mode == "continuation")
    elif mode == "continuation":
        if cell._raw_file_recorded(file_name):
            return
        chunks = _chunked_read(chunk_rows)
        cell._ensure_loader_for_update(**kwargs)
        shift = cell._append_raw_file(file_name, find_ir=cell._summary_has_ir(), chunked=chunks)
        _fold_chunks(cell, chunks, spool, shift)
        spool.flush(cell, keep_tail=True)
    else:
        subspool = spool.subspool()
        source = _get(file_name, kwargs, subspool, False, chunk_rows)
        cell.merge(source, mode="campaign")
        spool.adopt(cell, subspool, source.data.raw, keep_tail=False)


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
    chunk_rows: int = None,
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
    instead: each file is read that many rows at a time and the chunks are
    folded in like continuation files, so one big export never sits in memory
    whole. The frames are the same as without ``chunk_rows``.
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
            `auto_chunk_rows`). The rows of
            the cycle in progress are also held, so memory follows
            ``chunk_rows`` plus the longest cycle. Smaller is leaner and
            slower; a few hundred thousand rows suits a 1 GiB export.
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
        FileExistsError: ``path`` exists and ``overwrite`` is False.
        ValueError: unknown ``mode``, no files, unsupported kwargs, a
            remote ``path``, or ``chunk_rows`` with an instrument other than
            ``pec_csv``.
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
    path = _local_target(path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists (pass overwrite=True to replace it)")

    if chunk_rows is None:
        auto = auto_chunk_rows(files, get_kwargs.get("instrument"), get_kwargs)
        if auto is not None:
            from cellpy.exceptions import LoaderError

            try:
                return _build(files, path, mode, auto, get_kwargs, keep_cell)
            except LoaderError as exc:
                _whole_file_fallback("build_cellpy_file", exc)
    return _build(files, path, mode, chunk_rows, get_kwargs, keep_cell)


def _build(files: list, path: Path, mode: str, chunk_rows, get_kwargs: dict, keep_cell) -> Path:
    """`build_cellpy_file` once its arguments are checked."""
    keep_tail = mode == "continuation"
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.raw-") as workdir:
        spool = _RawSpool(Path(workdir))
        cell = _get(files[0], get_kwargs, spool, keep_tail, chunk_rows)
        fold_kwargs = {} if mode == "continuation" else get_kwargs
        for file_name in files[1:]:
            _fold(cell, file_name, mode, fold_kwargs, spool, chunk_rows)
            _module_logger.info(f"build_cellpy_file: folded {Path(str(file_name)).name} ({spool.n_kept} rows kept)")
        _save(cell, path, spool)
    if keep_cell is not None:
        keep_cell.append(cell)
    _module_logger.info(f"build_cellpy_file: wrote {path} from {len(files)} raw file(s); peak {spool.peak_rows} rows")
    return path


def append_to_cellpy_file(
    path: PathLike,
    file_names: Sequence[PathLike],
    *,
    mode: str = "continuation",
    out: PathLike = None,
    chunk_rows: int = None,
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
        **kwargs: continuation: forwarded to ``append_raw`` (loader keywords
            such as ``model``); campaign: forwarded to ``cellpy.get`` for each
            new file (``instrument``, ``mass``, ...).

    Returns:
        list: names of the appended files (empty, and nothing written, when
        every file was already recorded).

    Raises:
        ValueError: a recorded file changed on disk, ``path`` is not a v9
            file, unknown ``mode``, or ``chunk_rows`` for a cell that is not
            from ``pec_csv`` exports.
    """
    from cellpy.readers import cellreader

    _check_mode(mode)
    path = Path(path)
    cell = cellreader.get(path, load_raw=False)
    if chunk_rows is not None:
        instrument = kwargs.get("instrument")
        if mode == "continuation":
            instrument = (getattr(cell.data, "_provenance", None) or {}).get("source_type") or cell.tester
        _check_chunk_rows(chunk_rows, instrument, kwargs)
    new_files = [f for f in _as_list(file_names) if not cell._raw_file_recorded(f)]
    if not new_files:
        _module_logger.info(f"append_to_cellpy_file: every file is already part of {path.name}")
        return []
    if cell.cycle_opening is not None:
        _check_cycle_opening(mode, chunk_rows)
        if mode == "campaign":
            kwargs.setdefault("cycle_opening", cell.cycle_opening)
    out = _local_target(out if out is not None else path)

    if chunk_rows is None and cell.cycle_opening is None:
        instrument = kwargs.get("instrument")
        if mode == "continuation":
            instrument = (getattr(cell.data, "_provenance", None) or {}).get("source_type") or cell.tester
        auto = auto_chunk_rows(new_files, instrument, kwargs)
        if auto is not None:
            from cellpy.exceptions import LoaderError

            try:
                return _append(cell, path, new_files, mode, out, auto, kwargs)
            except LoaderError as exc:
                _whole_file_fallback("append_to_cellpy_file", exc)
                cell = cellreader.get(path, load_raw=False)
    return _append(cell, path, new_files, mode, out, chunk_rows, kwargs)


def _append(cell, path: Path, new_files: list, mode: str, out: Path, chunk_rows, kwargs: dict) -> list:
    """`append_to_cellpy_file` once its arguments are checked."""
    keep_tail = mode == "continuation"
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}.raw-") as workdir:
        spool = _RawSpool(Path(workdir))
        spool.copy_existing(cell, path, keep_tail)
        for file_name in new_files:
            _fold(cell, file_name, mode, kwargs, spool, chunk_rows)
        _save(cell, out, spool)
    appended = [Path(str(f)).name for f in new_files]
    _module_logger.info(f"append_to_cellpy_file: appended {appended} to {out}; peak {spool.peak_rows} rows")
    return appended
