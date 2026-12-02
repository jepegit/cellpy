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

PathLike = Union[str, os.PathLike]


class _RawSpool:
    """The raw rows of a cell that are already on disk, as parquet part files.

    ``cell.data.raw`` always starts with ``n_kept`` rows that are on disk
    already; rows after them are pending until the next `flush`.
    """

    def __init__(self, workdir: Path):
        self.workdir = workdir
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
        datapoints = raw[cell.schema.raw.datapoint_num].to_numpy()[: self.n_kept]
        if self._kept_datapoints is not None and not np.array_equal(datapoints, self._kept_datapoints):
            raise RuntimeError("raw rows kept in memory changed while folding a raw file; cannot stream")
        pending = raw.iloc[self.n_kept :]
        if len(pending):
            pq.write_table(
                pa.Table.from_pandas(pending, preserve_index=False),
                self._new_part(),
                compression=cellpy_file_v9.PARQUET_COMPRESSION,
                compression_level=cellpy_file_v9.PARQUET_COMPRESSION_LEVEL,
                row_group_size=ROW_GROUP_SIZE,
            )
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
        keep[:-1] = (keys[1:] != keys[:-1]).any(axis=1)
        if keep_tail and len(raw):
            cycles = raw[s.cycle_num].to_numpy()
            earlier = np.flatnonzero(cycles != cycles[-1])
            keep[earlier[-1] + 1 if len(earlier) else 0 :] = True
        kept = raw.loc[keep].reset_index(drop=True)
        cell.data.raw = kept
        self.n_kept = len(kept)
        self._kept_datapoints = kept[s.datapoint_num].to_numpy().copy()

    def write_raw(self, fh: IO[bytes]) -> None:
        """Stream every part into ``fh`` as one parquet file (dtypes unified)."""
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


def _fold(cell, file_name, mode: str, kwargs: dict) -> None:
    from cellpy.readers import cellreader

    if mode == "continuation":
        cell.append_raw([file_name], **kwargs)
    else:
        cell.merge(cellreader.get(file_name, **kwargs), mode="campaign")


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
    Temporary parquet parts are written next to ``path`` and removed afterwards.

    Args:
        file_names: raw files, in order.
        path: the ``.cellpy`` file to write (atomically).
        mode: ``"continuation"`` (default) or ``"campaign"``.
        overwrite: replace an existing ``path``.
        **get_kwargs: forwarded to ``cellpy.get`` (``instrument``, ``mass``,
            ``nominal_capacity``, ...). In continuation mode the later files go
            through ``append_raw``, which does not take ``step_kwargs`` or
            ``summary_kwargs`` (other than ``find_ir``), so those raise.

    Returns:
        The written path. Open it with ``cellpy.get(path, load_raw=False)``
        to read steps / summary without the raw rows.

    Raises:
        FileExistsError: ``path`` exists and ``overwrite`` is False.
        ValueError: unknown ``mode``, no files, unsupported kwargs, or a
            remote ``path``.
    """
    from cellpy.readers import cellreader

    _check_mode(mode)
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
    path = _local_target(path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists (pass overwrite=True to replace it)")

    keep_tail = mode == "continuation"
    cell = cellreader.get(files[0], **get_kwargs)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.raw-") as workdir:
        spool = _RawSpool(Path(workdir))
        spool.flush(cell, keep_tail)
        fold_kwargs = {} if mode == "continuation" else get_kwargs
        for file_name in files[1:]:
            _fold(cell, file_name, mode, fold_kwargs)
            spool.flush(cell, keep_tail)
            _module_logger.info(f"build_cellpy_file: folded {Path(str(file_name)).name} ({spool.n_kept} rows kept)")
        _save(cell, path, spool)
    _module_logger.info(f"build_cellpy_file: wrote {path} from {len(files)} raw file(s); peak {spool.peak_rows} rows")
    return path


def append_to_cellpy_file(
    path: PathLike,
    file_names: Sequence[PathLike],
    *,
    mode: str = "continuation",
    out: PathLike = None,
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
        **kwargs: continuation: forwarded to ``append_raw`` (loader keywords
            such as ``model``); campaign: forwarded to ``cellpy.get`` for each
            new file (``instrument``, ``mass``, ...).

    Returns:
        list: names of the appended files (empty, and nothing written, when
        every file was already recorded).

    Raises:
        ValueError: a recorded file changed on disk, ``path`` is not a v9
            file, or unknown ``mode``.
    """
    from cellpy.readers import cellreader

    _check_mode(mode)
    path = Path(path)
    cell = cellreader.get(path, load_raw=False)
    new_files = [f for f in _as_list(file_names) if not cell._raw_file_recorded(f)]
    if not new_files:
        _module_logger.info(f"append_to_cellpy_file: every file is already part of {path.name}")
        return []
    out = _local_target(out if out is not None else path)

    keep_tail = mode == "continuation"
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=f".{out.name}.raw-") as workdir:
        spool = _RawSpool(Path(workdir))
        spool.copy_existing(cell, path, keep_tail)
        for file_name in new_files:
            _fold(cell, file_name, mode, kwargs)
            spool.flush(cell, keep_tail)
        _save(cell, out, spool)
    appended = [Path(str(f)).name for f in new_files]
    _module_logger.info(f"append_to_cellpy_file: appended {appended} to {out}; peak {spool.peak_rows} rows")
    return appended
