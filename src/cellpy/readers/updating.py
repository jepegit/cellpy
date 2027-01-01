"""Refresh a cell from raw files that grew, or append new ones: ``CellpyCell.update`` and ``append_raw``.

Functions take the ``CellpyCell`` as their first argument; the class keeps thin
methods with the public signatures and docstrings (see also `cellpy.readers.slicing`).

Only this module writes the cell's ``_load_marker`` (where the next `update`
starts to read), apart from the start value in ``CellpyCell.__init__``. Set it
only when the rows up to it are in the cell, or the next update skips rows.

- `update` reads the new rows of a growing file (`_update_incremental`), or
  every file again when that is not possible (`_update_full_reload`).
- `append_raw` adds whole new files (`append_raw_file`).
- Both hand the new rows to cellpy-core in `update_from_raw_rows`.

``cellpy.readers.streaming`` uses the functions without a leading underscore to
do the same for files that do not fit in memory.

The cell is positional-only in functions that take ``**kwargs``, because
``cell=`` is also a loader option.
"""

import copy
import datetime
import logging
import numbers
import os
import warnings
from typing import TYPE_CHECKING

from cellpycore import units as core_units

import cellpy.config as config
import cellpy.internals.connections as internals
from cellpy.exceptions import EmptyRawFile, LoaderError, NoDataFound
from cellpy.parameters.internal_settings import raw_limits_are_recorded
from cellpy.readers import data_structures as ds
from cellpy.readers import curation, externals, merger, raw_loading, step_tables, summaries, summary_extras
from cellpy.readers.raw_loading import DB_READER_INSTRUMENTS

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)

#: how far apart (seconds) a source-recorded mtime and the loaded ``st_mtime``
#: may be and still count as the same file (ISO strings often drop sub-seconds)
SOURCE_MTIME_TOLERANCE = 1.0


def _mtime_epoch(value):
    """Epoch seconds for a `FileRef.mtime` (number or ISO-8601 text), else None.

    A naive timestamp is taken as UTC.
    """
    if value is None:
        return None
    if isinstance(value, numbers.Real):
        return float(value)
    try:
        moment = datetime.datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    return moment.timestamp()


def update(cell: "CellpyCell", /, force=False, reapply_counter_resets=None, **loader_kwargs):
    """See ``CellpyCell.update``."""
    data = cell.data
    fids = [f for f in (data.raw_data_files or []) if f is not None]
    if not fids:
        raise NoDataFound("cannot update: no raw source recorded on this cell")

    if not force and not _raw_sources_changed(cell, fids):
        logger.info("update: raw source(s) unchanged")
        return False

    curation.refuse_only_processed(data, "update()")
    if curation.has_original(cell):
        return update_original(
            cell, lambda: update(cell, force=True, reapply_counter_resets=reapply_counter_resets, **loader_kwargs)
        )

    raw_loading.ensure_loader(cell, **loader_kwargs)

    from cellpy.readers.instruments.contract import SupportsIncrementalLoad

    if reapply_counter_resets is None:
        reapply_counter_resets = getattr(config.reader, "reapply_counter_resets", True)
    loader = cell.loader_class
    from cellpy.readers.instruments.binding import ContractLoaderBinding

    if isinstance(loader, ContractLoaderBinding):
        # Protocol checks look at the class, not at the binding's
        # delegated attributes: ask the ported loader itself.
        loader = loader.loader
    # New rows carry the tester's cycle counter, so a renumbered cell reloads.
    can_go_incremental = (
        len(fids) == 1
        and cell.native_schema
        and cell.cycle_opening is None
        and getattr(config.reader, "use_harmonized_raw", True)
        and isinstance(loader, SupportsIncrementalLoad)
    )
    if can_go_incremental:
        try:
            return _update_incremental(cell, fids[0], loader, reapply_counter_resets)
        except (ValueError, LoaderError) as exc:
            logger.info(f"update: incremental path declined ({exc}); reloading")
    return _update_full_reload(cell, fids, reapply_counter_resets, **loader_kwargs)


def update_original(cell: "CellpyCell", add_rows):
    """Run ``add_rows`` on the original data of a cleaned cell, and apply the recipe again (#1436).

    ``add_rows`` takes no arguments and adds raw rows to ``cell``. Returns what
    it returns; a false value means that no rows were added. If anything fails,
    the cell is as it was before.
    """
    cleaned, load_marker, source_complete = cell.data, cell._load_marker, cell.source_complete
    recipe = cleaned.cleaning_steps
    cell.data = curation.copy_data(cleaned)
    try:
        curation.put_original_back(cell)
        result = add_rows()
        if result:
            curation.apply_recipe(cell, recipe)
    except BaseException:
        cell.data, cell._load_marker, cell.source_complete = cleaned, load_marker, source_complete
        raise
    if not result:
        # Same rows, but the size and time of the raw file may have been noted.
        cleaned.raw_data_files = cell.data.raw_data_files
        cleaned.raw_data_files_length = cell.data.raw_data_files_length
        cell.data = cleaned
    return result


def _raw_sources_changed(cell: "CellpyCell", fids) -> bool:
    """True if any recorded raw file differs from disk in size or mtime.

    Sources without file stats (databases, missing files) count as changed
    so the caller still tries to refresh them. A file whose metadata-source
    record (`external_links[*].file_refs`, #1124) carries the same size /
    mtime as the load is taken as unchanged without touching the disk.
    """
    for fid in fids:
        if getattr(fid, "is_db", False) or not fid.full_name:
            return True
        hint = _source_file_hint(cell, fid)
        if hint is not None and _source_hint_matches_loaded(hint[1], fid):
            logger.debug(f"update: {fid.name} unchanged per {hint[0]!r} record; stat skipped")
            continue
        current = ds.FileID(fid.full_name)
        if current.name is None:
            return True
        if fid.size is None or fid.last_modified is None:
            return True
        if int(current.size) != int(fid.size):
            return True
        if float(current.last_modified) != float(fid.last_modified):
            return True
    return False


def _source_file_hint(cell: "CellpyCell", fid):
    """``(source_name, FileRef)`` recorded for this raw file, or None.

    Matches on the URI (as given, then as ``OtherPath.full_path``); when
    no URI matches, a single ref sharing the file name is accepted.
    """
    links = getattr(cell.data, "external_links", None) or {}
    by_name = []
    for source_name, link in links.items():
        for ref in getattr(link, "file_refs", ()) or ():
            if uri_is_path(ref.uri, fid.full_name):
                return source_name, ref
            if fid.name and _uri_basename(ref.uri) == fid.name:
                by_name.append((source_name, ref))
    if len(by_name) == 1:
        return by_name[0]
    return None


def ref_points_at(ref, full_names) -> bool:
    if any(uri_is_path(ref.uri, name) for name in full_names):
        return True
    base = _uri_basename(ref.uri)
    return any(_uri_basename(name) == base for name in full_names)


def _marker_from_raw(cell: "CellpyCell"):
    """Derive a `LoadMarker` from the loaded raw when none is stored.

    Both seek fields are filled so any implementing loader can read the
    one it uses: ``row_count`` = row index of the first row of the last
    cycle (text loaders); ``last_source_datapoint_num`` = the datapoint
    just before that row (arbin). Rewinding to the cycle start mirrors the
    loaders' own marker policy (see ``instruments/incremental.py``).
    """
    import polars as pl

    from cellpy.readers.instruments.contract import LoadMarker
    from cellpy.readers.instruments.incremental import last_cycle_start

    raw = cell.data.raw
    frame = raw if isinstance(raw, pl.DataFrame) else pl.from_pandas(raw)
    if frame.height == 0:
        return None
    cycle_column = cell.schema.raw.cycle_num
    start_row = last_cycle_start(frame, cycle_column)
    datapoint_column = cell.schema.raw.datapoint_num
    datapoint = int(frame.get_column(datapoint_column)[start_row])
    return LoadMarker(last_source_datapoint_num=datapoint - 1, row_count=start_row)


def _update_incremental(cell: "CellpyCell", fid, loader, reapply_counter_resets=True) -> bool:
    import polars as pl

    marker = getattr(cell, "_load_marker", None) or _marker_from_raw(cell)
    if marker is None:
        raise ValueError("no raw rows to derive a load marker from")
    source = fid.full_name if not getattr(fid, "is_db", False) else fid.name
    try:
        chunk = loader.load_since(source, marker)
    finally:
        # Loaders built on AtomicLoad may have made a temporary copy.
        if hasattr(loader, "remove_temporary_copy"):
            loader.remove_temporary_copy()
    if chunk.new_raw is None or chunk.new_raw.height == 0:
        _accept_chunk(cell, chunk, fid)
        return False

    test_id_column = cell.schema.raw.test_id
    new_raw = chunk.new_raw.with_columns(pl.lit(int(cell.data.active_test_id)).alias(test_id_column))
    # Widen first, so the cast to the cell's dtypes never cuts values.
    shared = [name for name in new_raw.columns if name in cell.data.raw.columns]
    widen_raw_for(cell, new_raw.select(shared).to_pandas())
    new_raw = align_dtypes(new_raw, cell.data.raw)
    reread = _reread_counter_resets(cell, new_raw)
    find_ir = summaries.summary_has_ir(cell)
    if not cell.data.has_steps:
        # Loaded with auto_summary=False: core joins the new step rows to
        # existing ones, so make those first (#1443).
        cell.make_step_table()
    update_from_raw_rows(cell, new_raw, find_ir=find_ir)
    _restore_counter_resets(cell, reread, reapply_counter_resets, find_ir=find_ir)
    _accept_chunk(cell, chunk, fid)
    logger.info(f"update: appended {chunk.new_raw.height} raw rows (incremental)")
    return True


def _accept_chunk(cell: "CellpyCell", chunk, fid):
    """Record that the cell now holds every row up to ``chunk.marker``.

    Call this only when the rows are in the cell: the next ``update()``
    reads from the marker, so a marker set too early skips raw rows.
    """
    cell._load_marker = chunk.marker
    cell.source_complete = bool(getattr(chunk, "complete", False))
    _refresh_fid(cell, fid)


def _refresh_fid(cell: "CellpyCell", fid):
    """Re-stat the raw source and record the new tail on its `FileID`."""
    if not getattr(fid, "is_db", False) and fid.full_name:
        current = ds.FileID(fid.full_name)
        if current.name is not None:
            fid.size = current.size
            fid.last_modified = current.last_modified
            fid.last_accessed = current.last_accessed
            fid.last_info_changed = current.last_info_changed
    raw = cell.data.raw
    datapoint_column = cell.schema.raw.datapoint_num
    if datapoint_column in raw.columns and len(raw):
        fid.last_data_point = int(raw[datapoint_column].max())
    if cell.data.raw_data_files_length:
        cell.data.raw_data_files_length[-1] = len(raw)


def update_from_raw_rows(cell: "CellpyCell", /, new_raw, find_ir=True, **core_kwargs):
    """Append ``new_raw`` (native schema) through core ``update_core_data``.

    Mirrors the cellpy-side orchestration in ``make_step_table`` /
    ``make_summary`` (by-value nominal capacity, current factor, raw
    limits) and re-applies the summary extras and the scaled (mass/area)
    columns, so the result compares with a full ``cellpy.get``. The
    `add_step_ir` columns are remade if the cell has them. Raises
    ``ValueError`` when core rejects the chunk (full reload territory);
    the cell is then unchanged.
    """
    from cellpy.readers.native_core import _add_summary_extras

    data = cell.data
    has_step_ir = summaries.has_step_ir(cell)
    extras = summary_extras.optional_summary_columns(cell)
    # Core joins its own new step rows to these, so they need core's columns.
    core_data = copy.copy(data)
    core_data.steps = summaries.drop_step_ir(data.steps)
    factor = core_units.calculate_current_conversion_factor(data.raw_units["current"], to_units=cell.cellpy_units)
    nom_cap_abs = summaries.absolute_nominal_capacity(cell, data)
    out = cell.core.update_core_data(
        core_data,
        new_raw,
        nom_cap_abs=nom_cap_abs,
        current_conversion_factor=factor,
        find_ir=find_ir,
        raw_limits=cell.raw_limits,
        **step_tables.cccv_split_kwargs(cell),
        **core_kwargs,
    )
    # ``update_core_data`` returns a bare cellpycore ``Data``; copy the
    # frames back so cellpy's metadata-bearing ``Data`` stays the owner.
    data.raw = _frame_to_pandas(out.raw)
    data.steps = _frame_to_pandas(out.steps)
    data.summary = _add_summary_extras(_frame_to_pandas(out.summary), cell.core.schema)
    summaries.refresh_scaled_summary_columns(cell)
    if has_step_ir:
        cell.add_step_ir()
    summary_extras.remake_optional_summary_columns(cell, extras)
    return cell


def _reread_counter_resets(cell: "CellpyCell", new_raw) -> list:
    """Stored counter resets whose cycle the incremental chunk reads again.

    The chunk starts at the first row of the last cycle, so those cycles
    come back with the tester's values. A chunk that starts inside a cut
    cycle would mix cut and uncut rows; that raises ``ValueError`` so
    ``update()`` takes the full-reload path instead.
    """
    records = list(getattr(cell.data, "counter_resets", None) or [])
    if not records:
        return []
    import polars as pl

    rc = cell.schema.raw
    chunk = new_raw if isinstance(new_raw, pl.DataFrame) else pl.from_pandas(new_raw)
    first_rows = chunk.group_by([rc.test_id, rc.cycle_num]).agg(pl.col(rc.datapoint_num).min())
    first_new = {(int(t), int(c)): int(d) for t, c, d in first_rows.iter_rows()}
    raw = cell.data.raw
    reread = []
    for record in records:
        key = (int(record["test_id"]), int(record["cycle"]))
        if key not in first_new:
            continue
        rows = raw[(raw[rc.test_id] == key[0]) & (raw[rc.cycle_num] == key[1])]
        if len(rows) and int(rows[rc.datapoint_num].min()) < first_new[key]:
            raise ValueError(f"incremental chunk starts inside cut cycle {key}")
        reread.append(record)
    return reread


def _restore_counter_resets(cell: "CellpyCell", reread, reapply, find_ir=True):
    """Re-apply (or drop, with a warning) cuts of cycles that were read again."""
    if not reread:
        return
    from cellpy.utils.counter_resets import CounterCut, reset_counters_frame

    data = cell.data
    data.counter_resets = [r for r in data.counter_resets if r not in reread]
    if not reapply:
        warnings.warn(
            "update(): re-read cycles lost their counter resets (reapply_counter_resets=False); " f"dropped {reread!r}",
            UserWarning,
            stacklevel=5,
        )
        return
    has_step_ir = summaries.has_step_ir(cell)
    extras = summary_extras.optional_summary_columns(cell)
    cuts = [CounterCut.from_record(record) for record in reread]
    data.raw, report = reset_counters_frame(data.raw, cuts)
    data.counter_resets += [cut.to_record() for cut in cuts]
    logger.info(f"update: re-applied {len(cuts)} counter reset(s) to re-read cycles")
    cell.make_step_table()
    cell.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
    summary_extras.remake_optional_summary_columns(cell, extras)


def _update_full_reload(cell: "CellpyCell", /, fids, reapply_counter_resets=True, **loader_kwargs) -> bool:
    sources = [f.name if getattr(f, "is_db", False) else f.full_name for f in fids]
    old = cell.data
    keep_meta = copy.deepcopy(old.meta_common)
    keep_test_meta = {k: v for k, v in vars(old.meta_test_dependent).items() if v is not None}
    keep_links = dict(getattr(old, "external_links", None) or {})
    keep_uuid = (getattr(old, "_provenance", None) or {}).get("uuid")
    keep_cycle_mode = cell.cycle_mode
    keep_cycle_opening = cell.cycle_opening
    keep_cccv_split = old.cccv_split
    # Unrecorded limits are placeholders; the instrument's are better.
    keep_raw_limits = dict(old.raw_limits) if raw_limits_are_recorded(old) else None
    dropped_counter_resets = list(getattr(old, "counter_resets", None) or [])
    keep_name = cell.cell_name  # a reopened cell has its name on the data only
    find_ir = summaries.summary_has_ir(cell)
    has_step_ir = summaries.has_step_ir(cell)
    extras = summary_extras.optional_summary_columns(cell)
    is_a_file = cell.tester not in DB_READER_INSTRUMENTS

    cell.from_raw(file_names=sources, is_a_file=is_a_file)
    cell.data.meta_common = keep_meta
    for name, value in keep_test_meta.items():
        setattr(cell.data.meta_test_dependent, name, value)
    cell.data.external_links = keep_links
    if keep_uuid:
        cell.data._provenance["uuid"] = keep_uuid
    if keep_raw_limits is not None:
        # from_raw recorded the instrument's limits; the user may have set others (#1446)
        raw_loading.record_raw_limits(cell.data, keep_raw_limits)
    if keep_cycle_mode is not None:
        cell.cycle_mode = keep_cycle_mode
    cell.cycle_opening = keep_cycle_opening
    cell.data.cccv_split = keep_cccv_split
    if keep_name is not None:
        cell._cell_name = keep_name
    cell.make_step_table()
    cell.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
    summary_extras.remake_optional_summary_columns(cell, extras)
    _restore_counter_resets(cell, dropped_counter_resets, reapply_counter_resets, find_ir=find_ir)
    cell._load_marker = None
    logger.info("update: full reload")
    return True


def append_raw(cell: "CellpyCell", /, file_names, **loader_kwargs) -> list:
    """See ``CellpyCell.append_raw``."""
    if isinstance(file_names, (str, os.PathLike)):
        file_names = [file_names]
    if not cell.native_schema:
        raise ValueError("append_raw needs a native-schema cell (the cellpy 2 default)")
    if getattr(cell.data, "_raw_source", None) and not cell.data.has_data:
        raise ValueError(
            "this cell was loaded with load_raw=False; use "
            "cellpy.readers.streaming.append_to_cellpy_file to append to its file"
        )
    new_files = [f for f in file_names if not raw_file_recorded(cell, f)]
    if not new_files:
        logger.info("append_raw: every file is already part of this cell")
        return []
    curation.refuse_only_processed(cell.data, "append_raw()")
    if curation.has_original(cell):
        return update_original(cell, lambda: append_raw(cell, new_files, **loader_kwargs))
    if len(new_files) > config.reader.max_raw_files_to_merge:
        raise ValueError(
            f"Too many new raw files to append in memory in one call ({len(new_files)}; max allowed is"
            f" {config.reader.max_raw_files_to_merge}, see config.reader.max_raw_files_to_merge)."
            f" For many files, append to the .cellpy file with"
            f" cellpy.readers.streaming.append_to_cellpy_file instead (bounded memory, no file limit)"
        )

    raw_loading.ensure_loader(cell, **loader_kwargs)
    find_ir = summaries.summary_has_ir(cell)
    appended = []
    for file_name in new_files:
        file_name = internals.OtherPath(file_name)
        append_raw_file(cell, file_name, find_ir=find_ir)
        appended.append(file_name.name)
    if cell.cycle_opening is not None:
        # The appended rows carry the tester's counter: renumber the whole raw.
        has_step_ir = summaries.has_step_ir(cell)
        extras = summary_extras.optional_summary_columns(cell)
        cell.make_step_table()
        cell.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
        summary_extras.remake_optional_summary_columns(cell, extras)
    return appended


def append_raw_file(cell: "CellpyCell", /, file_name, find_ir=True, fold=None, **parse_kwargs) -> dict:
    """`append_raw` for one file (the loader is already set up).

    ``parse_kwargs`` go to the loader (``chunked=`` for a chunked
    ``pec_csv`` read, whose rows ``fold`` takes in place of
    `_fold_continuation_raw`). Returns the offsets applied to the file's
    rows, as ``merger.shift_continuation_raw`` keywords.
    """
    file_name = internals.OtherPath(file_name)
    if not file_name.is_external and not file_name.is_file():
        raise NoDataFound(f"Could not find the file {file_name}")
    new_raw, new_data, shift = _continuation_raw(cell, file_name, **parse_kwargs)
    if fold is None:
        _fold_continuation_raw(cell, new_raw, find_ir=find_ir)
    else:
        fold(new_raw)
    data = cell.data
    if not isinstance(data.loaded_from, (list, tuple)):
        data.loaded_from = [data.loaded_from]
    data.loaded_from.append(new_data.loaded_from)  # type: ignore[union-attr]
    data.raw_data_files.extend(new_data.raw_data_files)
    data.raw_data_files_length.extend(new_data.raw_data_files_length)
    logger.info(f"append_raw: appended {len(new_raw)} raw rows from {file_name.name}")

    provenance = getattr(cell.data, "_provenance", None)
    if provenance is not None:
        provenance["raw_file_names"] = [f.name for f in cell.data.raw_data_files if f is not None]
    cell._load_marker = None
    return shift


def raw_file_recorded(cell: "CellpyCell", file_name) -> bool:
    """True if ``file_name`` is one of this cell's raw files, unchanged on disk.

    Matched by file name; a match whose size or mtime differs raises when it
    has the same full path (the file changed) and is treated as a different
    file otherwise (same name in another folder).
    """
    path = internals.OtherPath(file_name)
    current = ds.FileID(path)
    for fid in cell.data.raw_data_files or []:
        if fid is None or fid.name != path.name:
            continue
        same_stats = (
            current.last_modified is not None
            and fid.last_modified is not None
            and int(current.size) == int(fid.size)
            and float(current.last_modified) == float(fid.last_modified)
        )
        if same_stats:
            return True
        if str(fid.full_name) == str(current.full_name):
            raise ValueError(
                f"{path.name} is already part of this cell but changed on disk "
                f"(size/mtime differ). Rebuild the cell from all raw files, or use "
                f"update() if it is the last file and still growing."
            )
    return False


def _continuation_raw(cell: "CellpyCell", /, file_name, **parse_kwargs):
    """Read one raw file and offset it to continue this cell's raw (native names).

    The file is read like any `from_raw` file (`raw_loading.read_raw_tests`, #1371),
    so appended rows have the same raw dialect as a multi-file
    ``cellpy.get``. Several tests in the file are joined like
    continuation files. With the emergency off-switch
    ``config.reader.use_harmonized_raw = False`` a legacy loader's frame is
    translated to native names instead. ``parse_kwargs`` go to the loader.

    Returns:
        ``(raw, loader_data, shift)``; ``shift`` holds the
        ``merger.shift_continuation_raw`` keywords used for the file's first test.
    """
    from cellpy.readers.cellpy_file import translate
    from cellpy.readers.instruments.binding import ContractLoaderBinding

    data = cell.data
    s = cell.schema.raw
    if not getattr(config.reader, "use_harmonized_raw", True) and not isinstance(
        cell.loader_class, ContractLoaderBinding
    ):
        if cell.loader_class is not None:
            cell.loader_class._harmonized_prefetch_ok = False
        new_data = cell.loader(file_name, **parse_kwargs)
        if new_data is None or not new_data.has_data:
            raise EmptyRawFile(f"Could not read any data from {file_name}. Aborting.")
        tests = [(None, new_data)]
    else:
        tests = raw_loading.read_raw_tests(cell, file_name, **parse_kwargs)

    first_data = tests[0][1]
    last_data_point = merger.max_or(data.raw, s.datapoint_num, None)
    last_cycle = merger.max_or(data.raw, s.cycle_num, None)
    frames = []
    first_shift = None
    for result, new_data in tests:
        raw = translate.raw_to_native(new_data.raw) if result is None else result.raw.to_pandas()
        shift = dict(
            last_data_point=last_data_point,
            last_cycle=last_cycle,
            diff_time=merger.continuation_time_shift(
                data.meta_common.start_datetime, new_data.meta_common.start_datetime, tester=cell.tester
            ),
            data_point_col=s.datapoint_num,
            cycle_col=s.cycle_num,
            test_time_col=s.test_time,
        )
        merger.shift_continuation_raw(raw, **shift)
        if first_shift is None:
            first_shift = shift
        else:
            first_data.raw_data_files_length[-1] += len(raw)
        last_data_point = merger.max_or(raw, s.datapoint_num, last_data_point)
        last_cycle = merger.max_or(raw, s.cycle_num, last_cycle)
        frames.append(raw)
    raw = frames[0] if len(frames) == 1 else externals.pandas.concat(frames, ignore_index=True)
    raw[s.test_id] = data.active_test_id
    return union_raw_columns(cell, raw, file_name.name), first_data, first_shift


def _fold_continuation_raw(cell: "CellpyCell", new_raw, find_ir=True):
    """Append continuation rows and refresh steps / summary from them."""
    import polars as pl

    data = cell.data
    # Widen first, so the cast to the base dtypes below never truncates.
    widen_raw_for(cell, new_raw)
    has_summary = data.has_steps and data.summary is not None and not data.summary.empty
    if not has_summary:
        data.raw = externals.pandas.concat([data.raw, new_raw], ignore_index=True)
        return
    summary_columns = list(data.summary.columns)
    chunk = align_dtypes(pl.from_pandas(new_raw), data.raw)
    update_from_raw_rows(cell, chunk, find_ir=find_ir, partition_col=cell.schema.raw.datapoint_num)
    if set(data.summary.columns) == set(summary_columns):
        data.summary = data.summary[summary_columns]


def union_raw_columns(cell: "CellpyCell", new_raw, source: str):
    """``new_raw`` with the cell's raw columns, in the cell's order (#1319).

    Files of one cell need not have the same columns: a PEC export has a
    column for each variable of its test program (``<name> [VarN] (<unit>)``),
    and the program can change between exports. A column only the cell
    has is added to ``new_raw`` as nulls, and a column only ``new_raw``
    has is added to the cell's raw as nulls (at the end), as
    ``pd.concat`` does for a multi-file ``cellpy.get``.
    """
    raw = cell.data.raw
    added = [column for column in new_raw.columns if column not in raw.columns]
    missing = [column for column in raw.columns if column not in new_raw.columns]
    for column in added:
        raw[column] = _null_column(raw.index, new_raw[column].dtype)
    for column in missing:
        new_raw[column] = _null_column(new_raw.index, raw[column].dtype)
    if added or missing:
        logger.info(f"{source}: new raw columns {added}; raw columns not in this file {missing} (left empty)")
    return new_raw[list(raw.columns)]


def widen_raw_for(cell: "CellpyCell", new_raw):
    """Widen the raw columns that ``new_raw`` needs wider (int -> float, as pd.concat would).

    A column that is empty in the cell reads as float; it gets the type of the
    new values if they are not numbers (text, for example).
    """
    data = cell.data
    for column in new_raw.columns:
        if new_raw[column].dtype != data.raw[column].dtype:
            common = externals.pandas.concat([data.raw[column].head(1), new_raw[column].head(1)]).dtype
            if common == object and data.raw[column].isna().all():
                common = new_raw[column].dtype
            if common != data.raw[column].dtype:
                data.raw[column] = data.raw[column].astype(common)


def _uri_basename(uri) -> str:
    return str(uri).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def uri_is_path(uri, full_name) -> bool:
    """Does a `FileRef.uri` name the same file as a `FileID.full_name`?

    The URI is also tried through `local_path` (``CELLPY_URI_MAP``, #1222),
    since the file was opened under its mapped name.
    """
    from cellpy.readers.metadata_sources import local_path

    uri = str(uri)
    if not full_name:
        return False
    if uri == full_name:
        return True
    try:
        mapped = local_path(uri)
    except ValueError:
        mapped = uri
    for candidate in dict.fromkeys((uri, mapped)):
        if candidate == full_name:
            return True
        try:
            if internals.OtherPath(candidate).full_path == full_name:
                return True
        except Exception:  # noqa: BLE001 - a URI OtherPath rejects is just not a match
            continue
    return False


def _source_hint_matches_loaded(ref, fid) -> bool:
    """True when every stat the source recorded equals what cellpy loaded.

    ``ref`` is a `FileRef` kept on an `ExternalLink` (#1124); ``fid`` the
    `FileID` from the load. A ref without ``size`` and ``mtime``, an
    unparsable mtime, or a fid without stats never matches, so the caller
    falls back to stat-ing the file.
    """
    if ref.size is None and ref.mtime is None:
        return False
    if ref.size is not None:
        if fid.size is None or int(ref.size) != int(fid.size):
            return False
    if ref.mtime is not None:
        recorded = _mtime_epoch(ref.mtime)
        if recorded is None or fid.last_modified is None:
            return False
        if abs(recorded - float(fid.last_modified)) > SOURCE_MTIME_TOLERANCE:
            return False
    return True


def _frame_to_pandas(frame):
    """pandas view of a core (polars) frame; pandas passes through."""
    return frame.to_pandas() if hasattr(frame, "to_pandas") else frame


def _null_column(index, dtype):
    """An all-null column for ``index`` of ``dtype`` (float for integer and bool, which hold no null)."""
    if getattr(dtype, "kind", None) in "iub":  # type: ignore[operator]
        dtype = "float64"
    return externals.pandas.Series(index=index, dtype=dtype)


def align_dtypes(chunk, existing):
    """Cast the shared columns of a polars ``chunk`` to ``existing``'s dtypes.

    A freshly harmonized chunk can carry narrower integer types (Int32 for a
    literal ``test_id``, for example) than the raw frame it is appended to;
    core's vertical concat requires an exact dtype match.
    """
    import polars as pl

    target = existing if isinstance(existing, pl.DataFrame) else pl.from_pandas(existing)
    casts = [
        pl.col(name).cast(dtype)
        for name, dtype in target.schema.items()
        if name in chunk.columns and chunk.schema[name] != dtype
    ]
    return chunk.with_columns(casts) if casts else chunk
