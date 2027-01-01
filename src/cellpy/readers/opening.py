"""Open a cell from raw files, a cellpy file or a metadata source: the code behind ``cellpy.get``.

``cellpy.get`` and ``cellpy.readers.cellreader.get`` are the function in this
module. ``CellpyCell`` is imported inside it, since the class module imports
this one.
"""

import logging
import numbers
import warnings
from pathlib import Path
from typing import NamedTuple, Optional, Union

import cellpy.config as config
import cellpy.internals.connections as internals
from cellpy.exceptions import EmptyRawFile, LoaderError, MixedCycleModesError, NoDataFound
from cellpy.readers import cell_metadata, step_tables, summaries, summary_extras
from cellpy.readers.raw_loading import DB_READER_INSTRUMENTS

logger = logging.getLogger(__name__)


def _get_chunked(filename, *, chunk_rows, **get_kwargs):
    """Load raw PEC files through ``build_cellpy_file`` and return the cell.

    The CSV is read ``chunk_rows`` rows at a time into a temporary ``.cellpy``
    file, which is then opened in full. ``max_raw_files_to_merge`` does not
    apply. The temporary file is removed; ``loaded_from`` points at the raw
    files again.
    """
    import tempfile
    from pathlib import Path

    from cellpy.readers.streaming import build_cellpy_file

    if get_kwargs.pop("load_raw", None) is False:
        raise ValueError(
            "chunk_rows reads raw pec_csv files and returns the full cell; "
            "load_raw=False applies to an existing .cellpy file"
        )
    get_kwargs.pop("_keep_cell", None)
    testing = bool(get_kwargs.get("testing", False))
    logger.info(f"Loading raw file(s) in chunks of {chunk_rows} rows")
    # v9 does not store loader custom_info; keep the in-memory cell's copy.
    built_cell: list = []
    with tempfile.TemporaryDirectory(prefix="cellpy-chunk-") as work:
        built = build_cellpy_file(
            filename,
            Path(work) / "cell.cellpy",
            chunk_rows=chunk_rows,
            _keep_cell=built_cell,
            **get_kwargs,
        )
        cell = get(built, testing=testing)
    if built_cell and built_cell[0].data.custom_info:
        cell.data.custom_info = built_cell[0].data.custom_info
    names = [
        f.full_name
        for f in (cell.data.raw_data_files or [])
        if getattr(f, "full_name", None)
    ]
    if len(names) == 1:
        cell.data.loaded_from = names[0]
    elif names:
        cell.data.loaded_from = names
    return cell


def _store_requested_cell_name(cell, cell_name):
    """Keep an explicit ``cellpy.get(cell_name=)`` on the cell.

    ``None`` leaves the name invented from the filename. A given name
    replaces that one, including ``data.cell_name``, so a later ``get`` of
    the saved file reports it. An empty cell has no data yet; the session
    name is what ``c.cell_name`` reads.
    """
    if cell is None or cell_name is None:
        return cell
    cell._cell_name = cell_name
    try:
        cell.data.cell_name = cell_name
    except NoDataFound:
        logger.debug("cell_name set on the session; the cell has no data yet")
    else:
        logger.debug(f"stored cell_name={cell_name!r}")
    return cell


#: Suffix -> the loader that usually reads it, for the hint when no
#: ``instrument=`` was given and the default loader failed.
_SUFFIX_LOADER_HINTS = {
    ".res": ("arbin_res",),
    ".mpr": ("biologics_mpr",),
    ".nda": ("neware_nda",),
    ".ndax": ("neware_nda",),
    ".h5": ("arbin_sql_h5",),
    ".csv": ("pec_csv", "neware_txt", "batmo_bdf", "arbin_sql_csv", "custom"),
    ".txt": ("maccor_txt", "neware_txt"),
    ".xlsx": ("neware_xlsx", "arbin_sql_xlsx", "custom"),
}


def _no_instrument_hint(filename, tester) -> str:
    """Text added to a loader error when ``cellpy.get`` got no instrument."""
    first = filename[0] if isinstance(filename, (list, tuple)) and filename else filename
    suffix = Path(str(first)).suffix.lower()
    guesses = [name for name in _SUFFIX_LOADER_HINTS.get(suffix, ()) if name != tester]
    text = f" -- no instrument= was given, so the default loader {tester!r} was used"
    if guesses:
        text += f"; for a {suffix} file try instrument=" + " or ".join(repr(g) for g in guesses)
    return text + " (cellpy.print_instruments() lists them all)."


def get(
    filename=None,
    instrument=None,
    instrument_file=None,
    cellpy_file=None,
    cycle_mode=None,
    mass: Union[str, float, numbers.Number] | None = None,
    nominal_capacity: Union[str, float, numbers.Number] | None = None,
    nom_cap_specifics=None,
    loading=None,
    area: Union[str, float, numbers.Number] | None = None,
    estimate_area=True,
    logging_mode=None,
    custom_log_dir=None,
    custom_log_config_path=None,
    auto_pick_cellpy_format=True,
    auto_summary=True,
    units=None,
    step_kwargs=None,
    summary_kwargs=None,
    selector=None,
    testing=False,
    refuse_copying=False,
    initialize=False,
    debug=False,
    source=None,
    key=None,
    kind="cell_name",
    project=None,
    source_extra=None,
    strict=None,
    cycle_opening=None,
    cccv_split=None,
    chunk_rows: Optional[int] = None,
    cell_name: Optional[str] = None,
    **kwargs,
):
    """Create a CellpyCell object.

    Args:
        filename (str, os.PathLike, OtherPath, or list of raw-file names): path to file(s) or data-set(s) to load.
        instrument (str): instrument to use (defaults to the one in your cellpy config file).
        instrument_file (str or path): yaml file for custom file type.
        cellpy_file (str, os.PathLike, or OtherPath): if both filename (a raw-file) and cellpy_file (a cellpy file)
            is provided, cellpy will try to check if the raw file has been updated since the
            creation of the cellpy-file and select this instead of the raw file if cellpy thinks
            they are similar (use with care!). The step table and summary are then made again only if
            you give other settings than the saved ones (for example another ``mass``).
        logging_mode (str): "INFO" or "DEBUG". Logging is opt-in: cellpy sets up
            its console and file logging only when this, ``custom_log_dir`` or
            ``custom_log_config_path`` is given (or via
            ``cellpy.log.setup_logging()``). It never touches the root logger.
        cycle_mode (str): the cycle mode (e.g. "anode" or "full_cell").
        cycle_opening (str): renumber the cycles so each one opens with this step
            direction, ``"charge"`` or ``"discharge"`` (default ``None``: keep the
            tester's cycle counter). Use ``"charge"`` for a full cell whose test
            starts with a discharge. For a cellpy-file, a new value re-makes the
            step table and summary (needs the raw rows). See
            ``CellpyCell.cycle_opening``. Not with ``chunk_rows`` (``ValueError``).
        cccv_split (bool or list of int): show combined CCCV steps (constant current
            followed by constant voltage, reported as one step) as two rows in the
            step table, and add ``cv_share`` to the summary. ``True`` looks at every
            step, a list only at those step numbers. Default ``None``: off, or what
            a cellpy-file was saved with. For a cellpy-file, a new value re-makes the
            step table and summary (needs the raw rows). See
            ``CellpyCell.make_step_table``. Not with ``chunk_rows`` (``ValueError``).
        chunk_rows (int): read each raw ``pec_csv`` file this many rows at a time
            (default ``None``: read each file whole, unless a local ``pec_csv`` file
            is at least ``config.reader.auto_chunk_mib`` MiB (256): then
            ``config.reader.auto_chunk_rows`` (200 000), falling back to a whole
            read with a ``UserWarning`` if the chunked read refuses the file). The CSV is parsed through
            ``build_cellpy_file``, so the parse stays bounded by ``chunk_rows``
            (however long the cycles are). The returned cell holds the full raw,
            steps, and summary, matching a ``get`` without ``chunk_rows`` for
            one file (step means and standard deviations within floating-point
            rounding). Several files are one continued test, and
            ``max_raw_files_to_merge`` does not apply. Only ``instrument="pec_csv"``.
            A cellpy file, no raw file, ``load_raw=False``, ``step_kwargs``,
            ``summary_kwargs`` other than ``find_ir``, ``cycle_opening`` or
            ``cccv_split`` raises ``ValueError``. Rows with no cycle number, or cycle numbers
            that go back, raise ``LoaderError``.
        cell_name (str): name stored on the cell. Wins over the name taken
            from the filename. Omit it (``None``) to keep that filename-based
            name. A later ``get`` of the saved cellpy file reports this name
            without the keyword. Consumed here: not forwarded to the
            instrument loader or to ``CellpyCell.load``. ``build_cellpy_file``
            forwards it, so the written file opens with this name.
        mass (float or str): mass of active material in cellpy_units (default mg)
            (defaults to mass given in cellpy-file or 1.0). Pass a string with unit
            (e.g. "1.14 mg") to override cellpy_units.
        nominal_capacity (float or str): nominal capacity in cellpy_units (default mAh/g;
            used for finding C-rates). Pass a string with unit (e.g. "155 mAh/g") to
            override cellpy_units. The expected unit depends on nom_cap_specifics
            (gravimetric/areal/volumetric/absolute); without nom_cap_specifics, the unit
            in the string decides it.
        nom_cap_specifics (str): "gravimetric" (per mass), "areal" (per area) or "absolute".
            Defaults to the unit of nominal_capacity, then to the defaults profile.
            ("volumetric" is not fully implemented yet - let us know if you need it).
        loading (float or str): loading in units [mass] / [area] (cellpy_units).
        area (float or str): active electrode area in cellpy_units (default cm**2;
            e.g. used for finding the areal capacity). Pass a string with unit
            (e.g. "2.12 cm**2") to override cellpy_units.
        estimate_area (bool): calculate area from loading if given (defaults to True).
        auto_pick_cellpy_format (bool): decide if it is a cellpy-file based on suffix.
            For ``.h5`` / ``.hdf5``, a set ``instrument=`` wins over suffix auto-pick
            (raw loader path). ``.cellpy`` / ``.cpy`` still auto-pick when enabled.
        auto_summary (bool): (re-) create summary. For a cellpy-file, the saved summary
            is brought in line with ``mass``, ``area``, ``nominal_capacity``,
            ``nom_cap_specifics``, ``cycle_mode`` and ``units`` if they differ from
            the saved ones (the saved step table is kept).
        units (dict): update cellpy units after the file is loaded (and after
            a v9 file's stored ``cellpy_units`` are restored). Only the keys
            you pass are changed. Used when creating the summary.
        step_kwargs (dict): sent to make_steps.
        summary_kwargs (dict): sent to make_summary. ``find_ir`` defaults to
            True so a normal ``get`` (and ``b.plot(ir=True)``) includes
            ``ir_charge`` / ``ir_discharge`` when the raw data has resistance.
            Pass ``summary_kwargs={"find_ir": False}`` to skip.
            ``calculate_ir=True`` adds the opt-in rest-jump estimate
            (``ir_start_*`` / ``ir_end_*``); the default leaves it off.
            ``calculate_energy=True`` adds per-cycle energy, E/Q mean
            voltages and energy efficiency; the default leaves it off.
        selector (dict): passed to load (when loading cellpy-files).
        testing (bool): set to True if testing (will for example prevent making .log files)
        refuse_copying (bool): set to True if you do not want to copy the raw-file before loading.
        initialize (bool): set to True if you want to initialize the CellpyCell object (probably only
            useful if you want to return a cellpy-file with no data in it).
        debug (bool): set to True if you want to debug the loader.
        source (str or MetadataSource): an external metadata source
            (``"batbase"``; see ``cellpy.readers.metadata_sources.names()``).
            The matching record's metadata is applied to the cell (below any
            explicit keyword such as ``mass=``), and when you give no
            ``filename`` / ``cellpy_file`` the record's file pointers are
            opened directly — ``filefinder`` only runs when the record has
            none (#1107).
        key (str): lookup value for ``source``; with ``kind="cell_name"`` it
            defaults to the stem of ``filename``.
        kind (str): what ``key`` is: ``"cell_name"`` (default), ``"tag"``,
            ``"serial"``, ``"external_id"``, ...
        project (str): optional project scope for the source lookup.
        source_extra (dict): source-specific filters.
        strict (bool): raise when the source is unknown or unreachable.
            Defaults to True when the source is the only way to find the data
            (no ``filename`` / ``cellpy_file`` given), else False. An auth
            failure raises either way.
        **kwargs: sent to the loader.

    Transferred Parameters:
        model (str): model to use (only for loaders that supports models).
        bad_steps (list of tuples): (c, s) tuples of steps s (in cycle c) to skip loading ("arbin_res").
        dataset_number (int): the data set number ('Test-ID') to select if you are dealing
            with arbin files with more than one data-set. Defaults to selecting all data-sets
            and merging them ("arbin_res").
        data_points (tuple of ints): load only data from data_point[0] to
            data_point[1] (use None for infinite) ("arbin_res").
        increment_cycle_index (bool): increment the cycle index if merging several datasets (default True)
            ("arbin_res").
        sep (str): separator used in the file ("maccor_txt", "neware_txt", "local_instrument", "custom").
        skip_rows (int): number of rows to skip in the beginning of the file
            ("maccor_txt", "neware_txt", "local_instrument", "custom").
        header (int): row number of the header ("maccor_txt", "neware_txt", "local_instrument", "custom").
        encoding (str): encoding of the file ("maccor_txt", "neware_txt", "local_instrument", "custom").
        decimal (str): decimal separator ("maccor_txt", "neware_txt", "local_instrument", "custom").
        thousand (str): thousand separator ("maccor_txt", "neware_txt", "local_instrument", "custom").
        pre_processor_hook (callable): pre-processors to use ("maccor_txt", "neware_txt", "local_instrument", "custom").
        bad_steps (list of tuples): (c, s) tuples of steps s (in cycle c) to skip loading
            (not implemented yet) ("pec_csv").

    Returns:
        CellpyCell object (if successful, None if not).

    Examples:
        >>> # read an arbin .res file and create a cellpy object with
        >>> # populated summary and step-table:
        >>> c = cellpy.get("my_data.res", instrument="arbin_res", mass=1.14, area=2.12, loading=1.2, nominal_capacity=155.2)
        >>>
        >>> # load a cellpy-file:
        >>> c = cellpy.get("my_cellpy_file.cellpy")
        >>>
        >>> # load a txt-file exported from Maccor:
        >>> c = cellpy.get("my_data.txt", instrument="maccor_txt", model="one")
        >>>
        >>> # load a raw-file if it is newer than the corresponding cellpy-file,
        >>> # if not, load the cellpy-file:
        >>> c = cellpy.get("my_data.res", cellpy_file="my_data.cellpy")
        >>>
        >>> # load a file with a custom file-description:
        >>> c = cellpy.get("my_file.csv", instrument_file="my_instrument.yaml")
        >>>
        >>> # load three subsequent raw-files (of one cell) and merge them:
        >>> c = cellpy.get(["my_data_01.res", "my_data_02.res", "my_data_03.res"])
        >>>
        >>> # load a large PEC csv in row chunks (same frames as a whole read):
        >>> c = cellpy.get("big_export.csv", instrument="pec_csv", chunk_rows=200_000)
        >>>
        >>> # load a data set and get the summary charge and discharge capacities
        >>> # in Ah/g:
        >>> c = cellpy.get("my_data.res", units=dict(capacity="Ah"))
        >>>
        >>> # name the cell (stored; wins over the filename):
        >>> c = cellpy.get("my_data.res", cell_name="SAL_010")
        >>>
        >>> # get an empty CellpyCell instance:
        >>> c = cellpy.get()  # or c = cellpy.get(initialize=True) if you want to initialize it.
        >>>
        >>> # let the lab database say where the files are and what the mass is:
        >>> c = cellpy.get(source="batbase", key="SAL_010", kind="tag")

    """

    # TODO: implement volume as parameter and 'volumetric' as nom_cap_specifics option.

    from cellpy.readers.cellreader import CellpyCell

    step_kwargs = step_kwargs or {}
    summary_kwargs = dict(summary_kwargs or {})
    summary_options_given = bool(summary_kwargs)
    summary_kwargs.setdefault("find_ir", True)
    logging_mode = "DEBUG" if testing else logging_mode
    _setup_logging_if_asked(logging_mode, custom_log_dir, custom_log_config_path, testing)
    logger.debug("-------running-get--------")
    cell = CellpyCell(debug=debug, initialize=initialize)
    logger.debug("created CellpyCell instance")

    logger.debug(f"{cellpy_file=}")
    logger.debug(f"{filename=}")

    source_record = None
    source_files: tuple = ()
    if source is not None:
        filename, cellpy_file, instrument, source_record, source_files = (
            _resolve_from_source(
                source,
                key=key,
                kind=kind,
                project=project,
                extra=source_extra,
                strict=strict,
                filename=filename,
                cellpy_file=cellpy_file,
                instrument=instrument,
            )
        )

    given_meta = dict(
        cycle_mode=cycle_mode,
        cycle_opening=cycle_opening,
        cccv_split=cccv_split,
        mass=mass,
        nominal_capacity=nominal_capacity,
        nom_cap_specifics=nom_cap_specifics,
        area=area,
        loading=loading,
        estimate_area=estimate_area,
        units=units,
    )

    # used if all you want is an empty CellpyCell object
    if filename is None and cellpy_file is None:
        if chunk_rows is not None:
            raise ValueError("chunk_rows needs one or more raw pec_csv files")
        if cccv_split is not None:
            raise ValueError("cccv_split needs a file; give it to make_step_table once the cell has data")
        logger.info("Running cellpy.get without a filename")
        logger.info("Returning an empty CellpyCell object.")
        _update_meta(cell, **given_meta)
        return _store_requested_cell_name(cell, cell_name)

    to_open = _choose_file(cell, filename, cellpy_file, instrument, auto_pick_cellpy_format)
    filename = to_open.filename
    # What the three ways to open a cell have in common.
    how = dict(
        given_meta=given_meta,
        source_record=source_record,
        source_files=source_files,
        auto_summary=auto_summary,
        step_kwargs=step_kwargs,
        summary_kwargs=summary_kwargs,
        loader_kwargs=kwargs,
    )

    if to_open.is_cellpy_file:
        if chunk_rows is not None and not to_open.instead_of_raw:
            raise ValueError(
                "chunk_rows reads raw pec_csv files in row chunks; this call loads a cellpy file"
            )
        _open_cellpy_file(
            cell,
            filename,
            instead_of_raw=to_open.instead_of_raw,
            selector=selector,
            summary_options_given=summary_options_given,
            **how,
        )
        return _store_requested_cell_name(cell, cell_name)

    auto_chunked = False
    if chunk_rows is None and instrument_file is None:
        from cellpy.readers.streaming import auto_chunk_rows

        chunk_rows = auto_chunk_rows(
            filename,
            instrument,
            dict(
                step_kwargs=step_kwargs,
                summary_kwargs=summary_kwargs,
                cycle_opening=cycle_opening,
                cccv_split=cccv_split,
                **kwargs,
            ),
        )
        auto_chunked = chunk_rows is not None

    if chunk_rows is not None:
        chunked_cell = _read_raw_in_chunks(
            filename,
            chunk_rows,
            fall_back=auto_chunked,
            build_options=dict(
                instrument=instrument,
                instrument_file=instrument_file,
                logging_mode=logging_mode,
                custom_log_dir=custom_log_dir,
                custom_log_config_path=custom_log_config_path,
                testing=testing,
                refuse_copying=refuse_copying,
                debug=debug,
            ),
            **how,
        )
        if chunked_cell is not None:
            return _store_requested_cell_name(chunked_cell, cell_name)

    if not _read_raw(
        cell,
        filename,
        instrument=instrument,
        instrument_file=instrument_file,
        refuse_copying=refuse_copying,
        **how,
    ):
        logger.warning("Could not load file %s: returning None", filename)
        return None
    logger.info("Created CellpyCell object")
    return _store_requested_cell_name(cell, cell_name)


def _setup_logging_if_asked(logging_mode, custom_log_dir, custom_log_config_path, testing):
    """Configure cellpy's own logger (never the root logger), only if the caller asks for it."""
    from cellpy import log

    if logging_mode or custom_log_dir or custom_log_config_path:
        log.setup_logging(
            default_level=logging_mode,
            testing=testing,
            custom_log_dir=custom_log_dir,
            default_json_path=custom_log_config_path,
        )


class _FileToOpen(NamedTuple):
    """What ``get`` opens."""

    filename: Union[internals.OtherPath, list, tuple]
    is_cellpy_file: bool
    instead_of_raw: bool = False  # the caller gave a raw file too, and it has not changed


def _choose_file(cell, filename, cellpy_file, instrument, auto_pick_cellpy_format) -> _FileToOpen:
    """Decide between the raw file(s) and the cellpy file. At least one of them is given."""
    is_cellpy_file = False
    if filename is None:
        is_cellpy_file = True
        filename = internals.OtherPath(cellpy_file)

    if isinstance(filename, (list, tuple)):
        logger.debug("got a list or tuple of names")
        is_cellpy_file = False
    else:
        logger.debug("got a single name")
        logger.debug(f"{filename=}")
        filename = internals.OtherPath(filename)
        # .cellpy/.cpy are unambiguous. .h5/.hdf5 collide with raw loaders
        # (e.g. arbin_sql_h5): a set instrument= wins over suffix auto-pick.
        if auto_pick_cellpy_format:
            suffix = filename.suffix
            if suffix in [".cellpy", ".cpy"]:
                is_cellpy_file = True
            elif suffix in [".h5", ".hdf5"] and not instrument:
                is_cellpy_file = True

    if filename and cellpy_file and not is_cellpy_file:
        try:
            similar = cell.check_file_ids(filename, cellpy_file)
            logger.debug("checked if the files were similar")
            if similar:
                return _FileToOpen(internals.OtherPath(cellpy_file), is_cellpy_file=True, instead_of_raw=True)
        except Exception as e:
            logger.debug(f"Error during checking if similar: {e}")
            logger.debug("Setting load_cellpy_file to False")

    return _FileToOpen(filename, is_cellpy_file)


def _use_nom_cap_specifics_from_summary_kwargs(given_meta, summary_kwargs):
    """Allow for giving nom_cap_specifics the "old" way, inside ``summary_kwargs``.

    Moves it to ``given_meta``, unless it was given there too.
    """
    if given_meta["nom_cap_specifics"] is None:
        given_meta["nom_cap_specifics"] = summary_kwargs.pop("nom_cap_specifics", None)


def _open_cellpy_file(
    cell,
    filename,
    *,
    instead_of_raw,
    selector,
    summary_options_given,
    given_meta,
    source_record,
    source_files,
    auto_summary,
    step_kwargs,
    summary_kwargs,
    loader_kwargs,
):
    """Load a cellpy file into the cell, and bring the saved summary in line with the given settings.

    Args:
        cell: the empty ``CellpyCell`` to fill.
        filename: the cellpy file.
        instead_of_raw: the caller gave a raw file too, so the cell has to
            be as if that one had been read.
        selector: see ``get``.
        summary_options_given: the caller gave ``summary_kwargs``.
        given_meta: the keywords for ``_update_meta``.
        source_record: the record from the metadata source, if any.
        source_files: the files that the record pointed at.
        auto_summary, step_kwargs, summary_kwargs: see ``get``.
        loader_kwargs: sent to ``CellpyCell.load``.
    """
    logger.info(f"Loading cellpy-file: {filename}")
    if loader_kwargs.pop("post_processor_hook", None) is not None:
        logger.warning(
            "post_processor_hook is not allowed when loading cellpy-files"
        )

    cell.load(filename, selector=selector, **loader_kwargs)
    saved_settings = _summary_settings(cell)
    if instead_of_raw:
        _use_nom_cap_specifics_from_summary_kwargs(given_meta, summary_kwargs)
    if source_record is not None:
        applied = cell_metadata.apply_meta_record(cell, source_record, files=source_files)
        summary = getattr(cell.data, "summary", None)
        if applied and summary is not None and not getattr(summary, "empty", False):
            # a loaded .cellpy already has a summary: keep it consistent
            cell.refresh_after()
    # refresh_after has then used the source's values, which explicit keywords can undo
    source_changed_settings = _summary_settings(cell) != saved_settings

    stored_cycle_opening = cell.cycle_opening
    new_cccv_split = given_meta["cccv_split"] is not None and (
        step_tables.checked_cccv_split(given_meta["cccv_split"]) != cell.data.cccv_split
    )
    _update_meta(cell, **given_meta)
    if cell.cycle_opening != stored_cycle_opening or new_cccv_split:
        if cell.data.raw.empty:
            raise ValueError(
                "a new cycle_opening or cccv_split needs the raw data, but this cell has no raw rows "
                "(load it without load_raw=False)"
            )
        cell.make_step_table(**step_kwargs)
        cell.make_summary(**summary_kwargs)
        return

    if not auto_summary or saved_settings is None:
        return
    data = cell.data
    settings_changed = source_changed_settings or _summary_settings(cell) != saved_settings
    if instead_of_raw:
        if (
            settings_changed
            or step_kwargs
            or summary_options_given
            or data.steps.empty
            or data.summary.empty
        ):
            _remake_steps_and_summary(cell, step_kwargs, summary_kwargs)
    elif settings_changed and not data.summary.empty:
        _refresh_saved_summary(cell, cycle_mode_changed=cell.cycle_mode != saved_settings.cycle_mode)


def _read_raw_in_chunks(
    filename,
    chunk_rows,
    *,
    fall_back,
    build_options,
    given_meta,
    source_record,
    source_files,
    auto_summary,
    step_kwargs,
    summary_kwargs,
    loader_kwargs,
):
    """Read raw file(s) ``chunk_rows`` rows at a time and return the cell.

    Args:
        filename: the raw file(s).
        chunk_rows: see ``get``.
        fall_back: return None, with a warning, if the chunked read refuses
            the file (the caller did not ask for chunks).
        build_options: more keywords for ``_get_chunked``.
        given_meta: the keywords for ``_update_meta``.
        source_record: the record from the metadata source, if any.
        source_files: the files that the record pointed at.
        auto_summary, step_kwargs, summary_kwargs: see ``get``.
        loader_kwargs: sent to the loader.
    """
    # Before the streaming checks, which only allow find_ir in summary_kwargs.
    _use_nom_cap_specifics_from_summary_kwargs(given_meta, summary_kwargs)
    try:
        cell = _get_chunked(
            filename,
            chunk_rows=chunk_rows,
            auto_summary=auto_summary,
            step_kwargs=step_kwargs or None,
            summary_kwargs=summary_kwargs,
            **build_options,
            **given_meta,
            **loader_kwargs,
        )
    except EmptyRawFile:
        raise  # no rows to find by reading the file whole either
    except (LoaderError, ValueError) as exc:
        if not fall_back:
            raise
        warnings.warn(
            f"{filename}: a chunked read (switched on for a big file) refused it ({exc}); "
            "reading it whole instead. Set config.reader.auto_chunk_mib = None to always read whole files.",
            UserWarning,
            stacklevel=3,
        )
        return None

    if source_record is not None:
        # Same order as a raw get: source, then explicit keywords, then summary.
        applied = cell_metadata.apply_meta_record(cell, source_record, files=source_files)
        _update_meta(cell, **given_meta)
        if applied and auto_summary:
            cell.make_step_table(**step_kwargs)
            cell.make_summary(**summary_kwargs)
    return cell


def _read_raw(
    cell,
    filename,
    *,
    instrument,
    instrument_file,
    refuse_copying,
    given_meta,
    source_record,
    source_files,
    auto_summary,
    step_kwargs,
    summary_kwargs,
    loader_kwargs,
) -> bool:
    """Read raw file(s) into the cell, and make the step table and the summary.

    Args:
        cell: the empty ``CellpyCell`` to fill.
        filename: the raw file(s).
        instrument, instrument_file, refuse_copying: see ``get``.
        given_meta: the keywords for ``_update_meta``.
        source_record: the record from the metadata source, if any.
        source_files: the files that the record pointed at.
        auto_summary, step_kwargs, summary_kwargs: see ``get``.
        loader_kwargs: sent to the loader.

    Returns:
        False if nothing was loaded.
    """
    logger.debug("Prepare for loading raw-file(s)")
    logger.debug("checking instrument and instrument_file")

    if instrument_file is not None:
        logger.debug(f"got instrument file {instrument_file=}")
        cell.set_instrument(instrument="custom", instrument_file=instrument_file)
    elif instrument is not None:
        logger.debug(f"got instrument in stead of instrument file, {instrument=}")
        model = loader_kwargs.pop("model", None)
        cell.set_instrument(instrument=instrument, model=model, **loader_kwargs)

    logger.info(f"Loading raw-file: {filename}")
    try:
        cell.from_raw(
            filename,
            is_a_file=cell.tester not in DB_READER_INSTRUMENTS,
            refuse_copying=refuse_copying,
            **loader_kwargs,
        )
    except LoaderError as exc:
        if instrument is not None or instrument_file is not None:
            raise
        error_type = EmptyRawFile if isinstance(exc, EmptyRawFile) else LoaderError
        raise error_type(f"{exc}{_no_instrument_hint(filename, cell.tester)}") from exc

    if not cell:
        return False

    # Later ones win: the defaults profile of this instrument (#1248), the
    # metadata source, the explicit keywords.
    _use_nom_cap_specifics_from_summary_kwargs(given_meta, summary_kwargs)
    _apply_defaults_profile(cell)
    if source_record is not None:
        cell_metadata.apply_meta_record(cell, source_record, files=source_files)
    _update_meta(cell, **given_meta)
    _warn_placeholder_metadata(
        cell, mass=given_meta["mass"], nominal_capacity=given_meta["nominal_capacity"], area=given_meta["area"]
    )

    if auto_summary:
        logger.info("Creating step table")
        cell.make_step_table(**step_kwargs)
        logger.info("Creating summary data")
        cell.make_summary(**summary_kwargs)
    return True


class _SummarySettings(NamedTuple):
    """The settings that the numbers in the summary depend on."""

    mass: float
    area: float
    nom_cap: float
    nom_cap_specifics: str
    cycle_mode: str
    units: dict


def _summary_settings(cell):
    """The current settings, or None if nothing was loaded."""
    try:
        data = cell.data
    except NoDataFound:
        return None
    return _SummarySettings(
        mass=data.mass,
        area=data.active_electrode_area,
        nom_cap=data.nom_cap,
        nom_cap_specifics=cell.nom_cap_specifics,
        cycle_mode=cell.cycle_mode,
        units=cell.cellpy_units.to_frame()["value"].to_dict(),
    )


def _can_make_summary(cell):
    """False, with a warning, if the summary has to stay as it was saved."""
    unit = cell.cellpy_units.nominal_capacity
    try:
        cell_metadata.guard_mixed_cycle_modes(cell)
    except MixedCycleModesError as error:
        reason = str(error)
    else:
        if cell_metadata.nom_cap_specifics_from_unit(unit) == cell.nom_cap_specifics:
            return True
        # An HDF5 cellpy file does not store the units.
        reason = (
            f"the unit of the nominal capacity ({unit}) does not fit a cell with "
            f"nom_cap_specifics={cell.nom_cap_specifics!r}. Read the raw file alone (without cellpy_file=) "
            "to get a new summary, and save the cell as a .cellpy file."
        )
    warnings.warn(
        f"The summary is the saved one, made with the old settings: {reason}", UserWarning, stacklevel=5
    )
    return False


def _remake_steps_and_summary(cell, step_kwargs, summary_kwargs):
    """Make the tables of an opened cellpy file again, as if its raw file had been read.

    Both are made, because the C-rates in the summary come from the step table.
    """
    if cell.data.raw.empty:
        logger.warning("no raw rows were loaded: only the columns that need none are updated in the summary")
        cell.refresh_after()
        return
    if _can_make_summary(cell):
        cell.make_step_table(**step_kwargs)
        cell.make_summary(**summary_kwargs)


def _refresh_saved_summary(cell, cycle_mode_changed):
    """Bring the summary of an opened cellpy file in line with new settings.

    The steps (which may be corrected by hand) and the optional summary
    columns are kept.
    """
    if not _can_make_summary(cell):
        return
    cell.refresh_after()
    if not cycle_mode_changed:
        return
    if cell.data.raw.empty:
        warnings.warn(
            "The coulombic efficiency and difference in the summary are for the saved cycle_mode: "
            "no raw rows were loaded to make them again.",
            UserWarning,
            stacklevel=4,
        )
        return
    extras = summary_extras.optional_summary_columns(cell)
    cell.make_summary(find_ir=summaries.summary_has_ir(cell), calculate_ir=summaries.has_step_ir(cell))
    summary_extras.remake_optional_summary_columns(cell, extras)


def _resolve_from_source(
    source,
    *,
    key=None,
    kind="cell_name",
    project=None,
    extra=None,
    strict=None,
    filename=None,
    cellpy_file=None,
    instrument=None,
):
    """Ask an external metadata source for the record — and the files (#1107).

    Returns ``(filename, cellpy_file, instrument, record, used_uris)``. The
    first three are the caller's values, filled in from the record's
    `FileRef`s only where the caller gave nothing. When the record has no
    pointers, ``filefinder`` is asked for the cell name as usual.

    Raises:
        NoDataFound: no record matched and no file was given, or the record
            gave no file and ``filefinder`` found none.
    """
    from cellpy import filefinder
    from cellpy.readers.metadata_sources import MetaQuery, fetch_meta, local_path

    has_file = filename is not None or cellpy_file is not None
    if strict is None:
        strict = not has_file

    if key is None and kind == "cell_name" and filename is not None:
        first = filename[0] if isinstance(filename, (list, tuple)) else filename
        key = internals.OtherPath(first).stem
    query = MetaQuery(key=key, kind=kind, project=project, extra=extra or {})
    records = fetch_meta(source, query, strict=strict)
    label = source if isinstance(source, str) else getattr(source, "name", source)

    if not records:
        if has_file:
            logger.warning(
                f"cellpy.get: {label!r} had no record for {query.describe()}; "
                "loading the file without it"
            )
            return filename, cellpy_file, instrument, None, ()
        raise NoDataFound(
            f"metadata source {label!r} has no record for {query.describe()} "
            "and no filename was given"
        )
    if len(records) > 1:
        logger.warning(
            f"cellpy.get: {label!r} returned {len(records)} records for "
            f"{query.describe()}; using the first (external_id={records[0].external_id!r})"
        )
    record = records[0]

    if has_file:
        return filename, cellpy_file, instrument, record, ()

    # ``used`` keeps the stored URIs (provenance); the opened names go through
    # the machine's CELLPY_URI_MAP (#1222)
    used: list[str] = []
    cellpy_ref = record.cellpy_file()
    raw_refs = record.raw_files()
    if cellpy_ref is not None:
        cellpy_file = local_path(cellpy_ref.uri)
        used.append(cellpy_ref.uri)
    if raw_refs:
        uris = [ref.uri for ref in raw_refs]
        local = [local_path(uri) for uri in uris]
        filename = local[0] if len(local) == 1 else local
        used.extend(uris)
        if instrument is None:
            instrument = next((ref.loader for ref in raw_refs if ref.loader), None)
    if cellpy_file is not None or filename is not None:
        logger.info(
            f"cellpy.get: opening {len(used)} file(s) pointed at by {label!r} "
            "(filefinder skipped)"
        )
        return filename, cellpy_file, instrument, record, tuple(used)

    cell_name = record.test.get("cell_name") or (key if kind == "cell_name" else None)
    if not cell_name:
        raise NoDataFound(
            f"metadata source {label!r} record for {query.describe()} has no "
            "file pointers and no cell_name to search for"
        )
    logger.info(f"cellpy.get: {label!r} gave no file pointers; searching for {cell_name!r}")
    raw_files, cellpy_found = filefinder.search_for_files(cell_name)
    if not raw_files and not cellpy_found:
        raise NoDataFound(
            f"filefinder found no raw or cellpy file for {cell_name!r} "
            f"(record from {label!r}, {query.describe()})"
        )
    filename = raw_files or None
    if isinstance(filename, list) and len(filename) == 1:
        filename = filename[0]
    return filename, cellpy_found or None, instrument, record, ()


class PlaceholderMetadataWarning(UserWarning):
    """A raw load has no mass / nominal capacity / area and uses the config's placeholder (#1248)."""


def _apply_defaults_profile(cellpy_instance):
    """Set ``cycle_mode`` and ``nom_cap_specifics`` from the defaults profile (#1248).

    Called right after a raw load, before metadata sources and explicit
    keywords, so both of those win. See `cellpy.config.profiles`.
    """
    from cellpy.config import profiles

    instrument = getattr(cellpy_instance, "tester", None)
    try:
        cellpy_instance.cycle_mode = profiles.default_cycle_mode(instrument)
        cellpy_instance.nom_cap_specifics = profiles.default_nom_cap_specifics(instrument)
    except NoDataFound:  # nothing was loaded
        return
    logger.debug(
        f"defaults profile {profiles.profile_name_for(instrument)!r} for {instrument!r}: "
        f"cycle_mode={cellpy_instance.cycle_mode!r}, nom_cap_specifics={cellpy_instance.nom_cap_specifics!r}"
    )


def _warn_placeholder_metadata(cellpy_instance, mass=None, nominal_capacity=None, area=None):
    """Warn when the summary of a raw load would rest on placeholder metadata (#1248).

    Without a mass, nominal capacity or area, the cell holds the placeholders
    from ``config.defaults`` (1.0). The specific capacity columns and C-rates
    computed from them look like real numbers, so say so once. Only the
    metadata the cell's ``nom_cap_specifics`` needs is checked.
    """
    materials = config.defaults.materials
    try:
        data = cellpy_instance.data
    except NoDataFound:
        return
    missing = []
    if nominal_capacity is None and data.nom_cap == materials.default_nom_cap:
        missing.append("nominal_capacity")
    specifics = cellpy_instance.nom_cap_specifics
    if specifics == "gravimetric" and mass is None and data.mass == materials.default_mass:
        missing.append("mass")
    if (
        specifics == "areal"
        and area is None
        and data.active_electrode_area == config.defaults.cell_info.active_electrode_area
    ):
        missing.append("area")
    if not missing:
        return
    affected = "C-rates" if specifics == "absolute" else f"C-rates and {specifics} capacities"
    warnings.warn(
        f"No {' / '.join(missing)} given for this cell; its {affected} use the placeholder value 1.0 "
        f"from config.defaults. Pass {', '.join(f'{m}=' for m in missing)} to cellpy.get "
        "(or set them in the journal) for meaningful numbers.",
        PlaceholderMetadataWarning,
        stacklevel=4,
    )


def _update_meta(
    cellpy_instance,
    cycle_mode=None,
    mass=None,
    nominal_capacity=None,
    nom_cap_specifics=None,
    area=None,
    loading=None,
    estimate_area=None,
    units=None,
    volume=None,  # not implemented yet
    cycle_opening=None,
    cccv_split=None,
):
    """Used by get to update metadata in the CellpyCell object."""
    # Note: this is a bit messy, but it is a quick fix for now.
    #       I will clean it up later.
    # Note: if you want to add more metadata or similar for use by the get function,
    #       please also add a property to the CellpyCell class (e.g. don't update
    #       the data object directly, especially if handling units).

    if cycle_mode is not None:
        logger.debug("Setting cycle mode")
        cellpy_instance.cycle_mode = cycle_mode

    if cycle_opening is not None:
        logger.debug(f"Setting cycle opening: {cycle_opening}")
        cellpy_instance.cycle_opening = cycle_opening

    if cccv_split is not None:
        logger.debug(f"Setting CCCV split: {cccv_split}")
        cellpy_instance.data.cccv_split = step_tables.checked_cccv_split(cccv_split)

    if nom_cap_specifics is not None:
        logger.info(f"Setting nom_cap_specifics as given {nom_cap_specifics=}")
        cellpy_instance.nom_cap_specifics = nom_cap_specifics
    elif nominal_capacity is not None and units is not None:
        # units={"nominal_capacity": "mAh/g"} with a plain number
        specifics = cell_metadata.nom_cap_specifics_from_unit(units.get("nominal_capacity"))
        if specifics is not None:
            cellpy_instance.nom_cap_specifics = specifics

    if units is not None:
        logger.debug(f"Updating units: {units}")
        cellpy_instance.cellpy_units.update(units)

    if mass is not None:
        logger.info(f"Setting mass: {mass}")
        cellpy_instance.mass = mass

    if nominal_capacity is not None:
        logger.info(f"Setting nominal capacity: {nominal_capacity}")
        if nom_cap_specifics is None:
            cellpy_instance.nom_cap = nominal_capacity
        else:
            # an explicit nom_cap_specifics is kept, whatever the unit says
            cellpy_instance.data.nom_cap = cell_metadata.parse_cellpy_unit(
                cellpy_instance, nominal_capacity, "nominal_capacity"
            )

    if area is not None:
        logger.debug(f"got area: {area}")
        cellpy_instance.active_electrode_area = area

    elif loading and estimate_area:
        logger.debug("-------------AREA-CALC----------------")
        logger.debug(f"got loading: {logging}")
        area = cellpy_instance.data.mass / loading
        logger.debug(
            f"calculating area from loading ({loading}) and mass ({cellpy_instance.data.mass}): {area}"
        )
        cellpy_instance.active_electrode_area = area

    else:
        logger.debug("using default area")

    if volume is not None:
        logger.debug(f"got volume: {volume}")
        logger.critical("Volume not implemented yet")

    return cellpy_instance
