"""Set the instrument and load raw files: the code behind ``CellpyCell.set_instrument`` and ``from_raw``.

Functions take the ``CellpyCell`` as their first argument; the class keeps thin
methods with the public signatures and docstrings (see also `cellpy.readers.slicing`).

Only this module writes the cell's ``loader``, ``loader_class``, ``tester`` and
raw limits, apart from the start values in ``CellpyCell.__init__``.

The cell is a positional-only argument, because ``cell=`` is also a loader
option (which cell to read from a PEC export with several cells).

`from_raw` has two ways to read:

- `_from_raw_native` goes through the loader contract. All built-in loaders use it.
- `_from_raw_shell` is the old file loop for loaders built on the deprecated
  ``BaseLoader`` shell. It goes with the shell in 2.6 (P4b).
"""

import datetime
import logging
import uuid
import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cellpy.parameters.cell_schema import default_schema

import cellpy.config as config
import cellpy.internals.connections as internals
from cellpy.exceptions import EmptyRawFile, NoDataFound
from cellpy.parameters.internal_settings import (
    headers_normal,
    merge_raw_limits,
    merge_raw_units,
    raw_limits_are_recorded,
)
from cellpy.readers import cell_metadata, externals, merger, test_meta
from cellpy.readers.cellpy_file import translate

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)

# Instruments that read from a database rather than a file (used for the
# provenance ``source_kind`` and for cellpy.get's db-path detection).
DB_READER_INSTRUMENTS = ("arbin_sql", "arbin_sql_7")


# --- instrument ------------------------------------------------------------------


def set_instrument(
    cell: "CellpyCell",
    /,
    instrument=None,
    model=None,
    instrument_file=None,
    unit_test=False,
    **kwargs,
):
    """Set the instrument. See `cellpy.readers.cellreader.CellpyCell.set_instrument`."""
    custom_instrument_splitter = "::"
    model_id = "model="
    # consume keyword arguments:
    _override_local_instrument_path = kwargs.pop("_override_local_instrument_path", False)

    # parse input (need instrument, instrument_file and model)

    # None, None, [-]
    if instrument is None and instrument_file is None:
        instrument = cell.tester

    # "xxx::yyy", None, [-] -> "xxx", "yyy", [-] or "xxx", None, "yyy"
    if not instrument_file:
        instrument, instrument_file_or_model = _parse_instrument_str(instrument, custom_instrument_splitter)
        if instrument_file_or_model:
            if instrument_file_or_model.startswith(model_id):
                model = instrument_file_or_model[len(model_id) :]
            else:
                instrument_file = instrument_file_or_model

    # "xxx::yyy", "zzz", None -> "xxx", "zzz", "yyy"
    if instrument_file and not model:
        instrument, model = _parse_instrument_str(instrument, custom_instrument_splitter)

    if instrument and instrument.endswith(".yml"):
        instrument_file = instrument
        instrument = "local_instrument"
        config.instruments.custom_instrument_definitions_file = instrument_file
        if _override_local_instrument_path:
            instrument_file = Path(instrument_file)
        else:
            instrument_file = Path(config.paths.instrumentdir) / instrument_file

        if not instrument_file.is_file():
            raise FileNotFoundError(f"Could not locate {instrument_file}")

    if model is not None and model.startswith(model_id):
        model = model[len(model_id) :]

    if unit_test:
        logger.debug(
            "set_instrument(unit_test=True): instrument=%r instrument_file=%r model=%r kwargs=%r",
            instrument,
            instrument_file,
            model,
            kwargs,
        )
        return instrument, instrument_file, model, kwargs

    _create_loader(cell, instrument, instrument_file=instrument_file, model=model, **kwargs)


def _create_loader(cell: "CellpyCell", instrument, /, **kwargs) -> None:
    cell.loader_class = cell.instrument_factory.create(instrument, **kwargs)
    cell._instrument_raw_limits = cell.loader_class.get_raw_limits()
    cell.loader = cell.loader_class.loader_executor


def _parse_instrument_str(instrument, custom_instrument_splitter="::"):
    if not instrument:
        return None, None
    try:
        _instrument = instrument.split(custom_instrument_splitter)
        if len(_instrument) < 2:
            return instrument, None
        else:
            return _instrument
    except AttributeError:
        return str(instrument), None


def ensure_loader(cell: "CellpyCell", /, **loader_kwargs) -> None:
    """Recreate the loader from stored provenance when the tester changed.

    A cell loaded from a cellpy-file carries the default instrument, not
    the one that read the raw file; ``_provenance['source_type']``
    remembers it.
    """
    provenance = getattr(cell.data, "_provenance", None) or {}
    source_type = provenance.get("source_type")
    if loader_kwargs or (source_type and source_type != cell.tester):
        instrument = source_type or cell.tester
        logger.debug(f"setting instrument {instrument} ({loader_kwargs})")
        cell.set_instrument(instrument=instrument, **loader_kwargs)
        cell.tester = instrument


# --- raw limits ------------------------------------------------------------------


def record_raw_limits(data, raw_limits) -> None:
    """Store ``raw_limits`` on ``data``, marked as real limits and not the generic defaults."""
    data.raw_limits = merge_raw_limits(raw_limits)
    data.raw_limits_recorded = True


def set_raw_limits(cell: "CellpyCell", raw_limits) -> None:
    """Set the limits of the current instrument, and of the data if there is any."""
    cell._instrument_raw_limits = raw_limits
    if cell.core._data:
        record_raw_limits(cell.core._data, raw_limits)


def restore_raw_limits(cell: "CellpyCell") -> None:
    """Look up the limits of a cellpy-file that was saved without them.

    Files from cellpy up to 2.4.0 hold the generic defaults instead of the
    instrument's limits. The instrument is known from the provenance (v9
    files), so its limits can be set again. The limits stay unrecorded if
    the instrument is unknown (HDF5 files), or if its limits are in a
    definition file that may have changed since.
    """
    data = cell.data
    if raw_limits_are_recorded(data):
        return
    source_type = (getattr(data, "_provenance", None) or {}).get("source_type")
    if not source_type or source_type in ("custom", "local_instrument"):
        return
    try:
        loader = cell.instrument_factory.create(source_type)
        record_raw_limits(data, loader.get_raw_limits())
    except Exception as exc:  # e.g. a plugin or a driver that is not installed here
        logger.debug(f"no raw limits for instrument {source_type!r}: {exc}")


# --- from_raw --------------------------------------------------------------------


def from_raw(
    cell: "CellpyCell",
    /,
    file_names=None,
    pre_processor_hook=None,
    post_processor_hook=None,
    is_a_file=True,
    refuse_copying=False,
    **kwargs,
) -> "CellpyCell":
    """Load raw data-files. See `cellpy.readers.cellreader.CellpyCell.from_raw`."""
    if file_names:
        cell.file_names = file_names

    if not isinstance(cell.file_names, (list, tuple)):
        cell.file_names = [file_names]

    instrument = kwargs.pop("instrument", None)
    instrument_file = kwargs.pop("instrument_file", None)
    if instrument_file:
        logger.info("Setting custom instrument")
        logger.info(f"-> {instrument}")
        logger.info(f"-> instrument file: {instrument_file}")
        cell.set_instrument(instrument="custom", instrument_file=instrument_file)
    elif instrument:
        logger.info("Setting custom instrument")
        logger.info(f"-> {instrument}")
        cell.set_instrument(instrument)

    try:
        cell.tester = cell.loader_class.instrument_name
    except AttributeError:
        logger.debug("could not set instrument name")

    max_raw_files_to_merge = config.reader.max_raw_files_to_merge
    if len(cell.file_names) > max_raw_files_to_merge:
        logger.debug("ERROR? Too many files to merge")
        raise ValueError(
            f"Too many raw files to merge in memory ({len(cell.file_names)}; max allowed is"
            f" {max_raw_files_to_merge}, see config.reader.max_raw_files_to_merge). For many"
            f" files, write a .cellpy file with cellpy.readers.streaming.build_cellpy_file"
            f" instead (bounded memory, no file limit)"
        )

    logger.debug("start iterating through file(s)")
    recalc = kwargs.pop("recalc", True)

    from cellpy.readers.instruments.binding import ContractLoaderBinding

    options = dict(
        pre_processor_hook=pre_processor_hook,
        post_processor_hook=post_processor_hook,
        is_a_file=is_a_file,
        refuse_copying=refuse_copying,
        recalc=recalc,
        **kwargs,
    )
    if isinstance(cell.loader_class, ContractLoaderBinding):
        # A ported loader (Stage 6 P2) has one path; translate its native
        # frames for the legacy schema afterwards.
        _from_raw_native(cell, **options)
        if not cell.native_schema:
            _to_legacy_schema(cell.data)
    elif cell.native_schema and getattr(config.reader, "use_harmonized_raw", True):
        # Stage 6 P1 (#1366): every raw file, single or multi-file, goes
        # through the loader contract and arrives in native names.
        _from_raw_native(cell, **options)
    else:
        _from_raw_shell(cell, **options)
    return cell


def _to_legacy_schema(data) -> None:
    """Give native ``data`` from a ported loader the frames a legacy loader would have given."""
    from cellpy import legacy

    legacy.to_legacy(data)
    # Native-only raw columns have no legacy name; the legacy loaders
    # never produced them, so drop them for the legacy schema.
    cols = default_schema().raw
    data.raw = data.raw.drop(columns=[cols.epoch_time_utc, cols.mask], errors="ignore")


def _existing_file(file_name):
    """``file_name`` as an ``OtherPath``; raises if it is a local file that does not exist.

    A remote raw file is about to be copied (or opened) by the loader, and that
    step raises if it is missing, so skip the extra STAT, which pays an SSH
    handshake per cell (#901).
    """
    file_name = internals.OtherPath(file_name)
    if not file_name.is_external and not file_name.is_file():
        raise NoDataFound(f"Could not find the file {file_name}")
    return file_name


def _add_source_files(data, new_data) -> None:
    """Record the raw files of ``new_data`` on ``data``."""
    if not isinstance(data.loaded_from, (list, tuple)):
        data.loaded_from = [data.loaded_from]
    data.loaded_from.append(new_data.loaded_from)  # type: ignore[union-attr]
    data.raw_data_files.extend(new_data.raw_data_files)
    data.raw_data_files_length.extend(new_data.raw_data_files_length)


def _record_source(cell: "CellpyCell", data) -> None:
    """Record units, limits, metadata and provenance from the loader on ``data``."""
    data.raw_units = merge_raw_units(cell.loader_class.get_raw_units())
    record_raw_limits(data, cell._instrument_raw_limits)
    # Loader-parsed attributes belong in the meta boxes (#508).
    test_meta.route_loader_meta_to_boxes(data)
    data._provenance = {
        "uuid": str(uuid.uuid4()),
        "source_kind": "db" if cell.tester in DB_READER_INSTRUMENTS else "file",
        "source_type": cell.tester,
        "source_uri": str(data.loaded_from),
        "raw_file_names": [f.name for f in data.raw_data_files],
        "loaded_datetime": datetime.datetime.now().isoformat(),
    }


def _take_loaded_data(cell: "CellpyCell", data) -> None:
    cell.data = data
    cell_metadata.invent_a_cell_name(cell, cell.file_names)  # TODO (v1.0.0): fix me
    cell.last_uploaded_from = "raw"
    cell.last_uploaded_at = datetime.datetime.now()


def _from_raw_native(
    cell: "CellpyCell",
    /,
    *,
    pre_processor_hook=None,
    post_processor_hook=None,
    is_a_file=True,
    refuse_copying=False,
    recalc=True,
    **kwargs,
) -> None:
    """`from_raw` through the loader contract (Stage 6 P1, #1366).

    Each file is read by `legacy_adapter.read_legacy` with the loader that
    `set_instrument` configured: the raw frame is ``harmonize(parse())`` in
    native names, and the legacy ``loader()`` shell supplies the
    ``FileID``, the vendor summary and the metadata boxes. Continuation
    files are offset on native names and concatenated (columns a file
    lacks become nulls), so one file and several files give the same raw
    dialect.
    """
    # Native names, whatever core is injected: harmonize always emits them.
    s = default_schema().raw
    data: Any = None
    raw_frames = []
    last_data_point = last_cycle = None
    for file_name in cell.file_names:
        logger.debug(f"loading raw file: {file_name}")
        if is_a_file:
            file_name = _existing_file(file_name)

        tests = read_raw_tests(
            cell,
            file_name,
            refuse_copying=refuse_copying,
            pre_processor_hook=pre_processor_hook,
            **kwargs,
        )

        # Several tests in one file are joined like continuation files
        # (#1367): data points, cycles and test time continue.
        for position, (result, new_data) in enumerate(tests):
            if post_processor_hook is not None:
                new_data = post_processor_hook(new_data)

            raw = result.raw.to_pandas()
            if data is None:
                data = new_data
            else:
                if recalc:
                    merger.shift_continuation_raw(
                        raw,
                        last_data_point=last_data_point,
                        last_cycle=last_cycle,
                        diff_time=merger.continuation_time_shift(
                            data.meta_common.start_datetime,
                            new_data.meta_common.start_datetime,
                            tester=cell.tester,
                        ),
                        data_point_col=s.datapoint_num,
                        cycle_col=s.cycle_num,
                        test_time_col=s.test_time,
                    )
                if position == 0:  # a new file, not another test in the same one
                    _add_source_files(data, new_data)
                else:
                    data.raw_data_files_length[-1] += len(raw)
            raw_frames.append(raw)
            last_data_point = merger.max_or(raw, s.datapoint_num, last_data_point)
            last_cycle = merger.max_or(raw, s.cycle_num, last_cycle)

    if len(raw_frames) > 1:
        raw = externals.pandas.concat(raw_frames, ignore_index=True)
    else:
        raw = raw_frames[0]
    del raw_frames
    if not config.reader.sorted_data and s.datapoint_num in raw.columns:
        raw = raw.sort_values(s.datapoint_num).reset_index(drop=True)

    _record_source(cell, data)
    # The compact test_id grouping key (0 for a single, unmerged test).
    raw[s.test_id] = data.active_test_id
    data.raw = raw
    # The vendor summary / steps tables from the shell are still in
    # legacy names.
    if getattr(data, "steps", None) is not None and len(data.steps.columns):
        steps = translate.steps_to_native(data.steps)
        if s.test_id not in steps.columns:
            steps = steps.assign(**{s.test_id: 0})
        data.steps = steps
    if getattr(data, "summary", None) is not None and len(data.summary.columns):
        summary = translate.summary_to_native(data.summary)
        if s.test_id not in summary.columns:
            summary = summary.assign(**{s.test_id: 0})
        data.summary = summary

    _take_loaded_data(cell, data)
    logger.debug(f"raw read through the loader contract ({len(raw.columns)} columns)")


def read_raw_tests(
    cell: "CellpyCell", file_name, /, *, refuse_copying=False, pre_processor_hook=None, **kwargs
) -> list:
    """Read one raw file through the loader contract (Stage 6, #1366/#1371).

    The one place `from_raw` and `append_raw` read a raw file, so both
    give the same raw dialect. A ported loader (`ContractLoaderBinding`)
    gives one result per test in the file; a legacy loader goes through
    `legacy_adapter.read_legacy` (one test).

    Returns:
        list of ``(LoaderResult, Data)`` pairs, in the loader's order.
    """
    from cellpy.readers.instruments.binding import ContractLoaderBinding
    from cellpy.readers.instruments.harmonize import OverlappingTestsWarning, ResetGranularityWarning
    from cellpy.readers.instruments.legacy_adapter import read_legacy
    from cellpy.readers.thread_warnings import capture

    # Vendor parse warnings stay silent, as before, but a rebase or a
    # suspicious reset declaration must reach the user (#989, #1290).
    with capture(record=True) as caught:
        if isinstance(cell.loader_class, ContractLoaderBinding):
            results, shells = cell.loader_class.read(
                file_name,
                refuse_copying=refuse_copying,
                pre_processor_hook=pre_processor_hook,
                **kwargs,
            )
            tests = list(zip(results, shells, strict=False))
        else:
            tests = [
                read_legacy(
                    cell.loader_class,
                    file_name,
                    refuse_copying=refuse_copying,
                    pre_processor_hook=pre_processor_hook,
                    wrap_errors=False,
                    **kwargs,
                )
            ]
    for item in caught:
        if issubclass(item.category, (ResetGranularityWarning, OverlappingTestsWarning)):
            warnings.warn(item.message, stacklevel=3)
    if not tests:
        raise EmptyRawFile(f"Could not read any data from {file_name}. Aborting.")
    # Several tests of one file are joined as one cell; several *cells*
    # (a multi-cell export, #827) must not be.
    cell_names = [getattr(result.test_meta, "cell_name", None) for result, _ in tests]
    if len(set(name for name in cell_names if name is not None)) > 1:
        raise ValueError(
            f"{file_name} holds {len(tests)} cells ({', '.join(map(str, cell_names))}); "
            "load one of them with cell=<name or position from 0>, or all of them with "
            "cellpy.readers.instruments.pec_csv.load_pec_csv_cells for PEC exports"
        )
    return tests


# --- the old file loop (goes with the BaseLoader shell in 2.6, P4b) ----------------


def _from_raw_shell(
    cell: "CellpyCell",
    /,
    *,
    pre_processor_hook=None,
    post_processor_hook=None,
    is_a_file=True,
    refuse_copying=False,
    recalc=True,
    **kwargs,
) -> None:
    """`from_raw` for a loader built on the deprecated ``BaseLoader`` shell. To be removed in 2.6 (P4b).

    Runs with ``native_schema=False`` or with the emergency off-switch
    ``config.reader.use_harmonized_raw = False``; no built-in loader uses it.
    The loaders return cellpy 1 names, so the frames are legacy until the end.
    """
    if cell.loader_class is not None:
        cell.loader_class._harmonized_prefetch_ok = False
    # Collect the (offset) raw frames and concat once after the loop: a
    # concat per file re-copies the growing frame (O(N^2) for N files).
    data: Any = None
    raw_frames = []
    last_data_point = last_cycle = None
    for file_name in cell.file_names:
        logger.debug("loading raw file:")
        logger.debug(f"{file_name}")
        if is_a_file:
            file_name = _existing_file(file_name)

        new_data = cell.loader(
            file_name,
            pre_processor_hook=pre_processor_hook,
            refuse_copying=refuse_copying,
            **kwargs,
        )  # list of tests

        if new_data is None:
            raise EmptyRawFile(f"Could not read {file_name}. Loader returned None. Aborting.")
        if not new_data.has_data:
            raise EmptyRawFile(f"Could not read any data from {file_name}. Aborting.")

        if post_processor_hook is not None:
            # REMARK! this needs to be changed if we stop returning the datasets in a list
            # (i.e. if we chose to remove option for having more than one test pr instance)
            new_data = post_processor_hook(new_data)

        if data is None:
            logger.debug("getting data from first file")
            data = new_data
        else:
            logger.debug("continuing reading files...")
            if recalc:
                merger.shift_continuation_raw(
                    new_data.raw,
                    last_data_point=last_data_point,
                    last_cycle=last_cycle,
                    diff_time=merger.continuation_time_shift(
                        data.meta_common.start_datetime,
                        new_data.meta_common.start_datetime,
                        tester=cell.tester,
                    ),
                    data_point_col=headers_normal.data_point_txt,
                    cycle_col=headers_normal.cycle_index_txt,
                    test_time_col=headers_normal.test_time_txt,
                )
            _add_source_files(data, new_data)
        raw_frames.append(new_data.raw)
        last_data_point = merger.max_or(new_data.raw, headers_normal.data_point_txt, last_data_point)
        last_cycle = merger.max_or(new_data.raw, headers_normal.cycle_index_txt, last_cycle)

    if len(raw_frames) > 1:
        data.raw = externals.pandas.concat(raw_frames, ignore_index=True)
    del raw_frames
    logger.debug("finished loading the raw-files")

    if not config.reader.sorted_data:
        logger.debug("sorting data")
        data = _sort_shell_data(data)

    _record_source(cell, data)
    # The compact test_id grouping key (0 for a single, unmerged test). Must run
    # after the loader's own intra-file merging; tester-assigned ids remain in
    # meta_test_dependent.test_ID.
    data.raw[headers_normal.test_id_txt] = data.active_test_id
    if cell.native_schema:
        translate.to_native(data)
    _take_loaded_data(cell, data)


def _sort_shell_data(dataset):
    # TODO: [# index]
    if headers_normal.data_point_txt in dataset.raw.columns:
        dataset.raw = dataset.raw.sort_values(headers_normal.data_point_txt).reset_index()
        return dataset

    logger.debug("no datapoint header to sort by")
