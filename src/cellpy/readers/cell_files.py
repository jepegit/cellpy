"""Load and save cellpy files, and compare them with the raw files they were made from.

Functions take the ``CellpyCell`` as their first argument; the class keeps
thin methods, and those methods hold the documentation. The file formats
themselves are in ``readers/cellpy_file``.
"""

import datetime
import logging
import os
import sys
import warnings
from typing import TYPE_CHECKING

import cellpy.internals.connections as internals
from cellpy import legacy
from cellpy.parameters.internal_settings import PICKLE_PROTOCOL
from cellpy.readers import data_structures as ds
from cellpy.readers import cell_metadata, curation, raw_loading
from cellpy.readers.cellpy_file import fids as cellpy_file_fids
from cellpy.readers.cellpy_file import read as cellpy_file_read
from cellpy.readers.cellpy_file import write as cellpy_file_write

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)


def load(
    cell: "CellpyCell",
    /,
    cellpy_file,
    parent_level=None,
    return_cls=True,
    accept_old=False,
    selector=None,
    load_raw=True,
    **kwargs,
):
    """See ``CellpyCell.load``."""

    # This is what happens:
    # 1) (this is not implemented yet, using only hdf5) chose what file format to load from
    # 2) in reader (currently only _load_hdf5): check version and select sub-reader.
    # 3) in sub-reader: read data
    # 4) in this method: add data to CellpyCell object (i.e. cell)
    for kwarg in kwargs:
        logger.debug(f"received (still) un-supported keyword argument {kwarg=}")

    logger.debug("loading cellpy-file:")
    logger.debug(cellpy_file)
    logger.debug(f"{type(cellpy_file)=}")
    cellpy_file = internals.OtherPath(cellpy_file)
    logger.debug(f"using pickle protocol {PICKLE_PROTOCOL}")
    result = cellpy_file_read.load(
        cellpy_file,
        accept_old=accept_old,
        selector=selector,
        parent_level=parent_level,
        load_raw=load_raw,
    )
    data = result.data
    limits = result
    logger.debug("cellpy-file loaded")
    legacy.warn_v8_format(result.file_version)

    if data:
        cell.data = data
        if cell.native_schema:
            # #511 opt-in: cellpy-file readers emit legacy names; translate
            # once at the I/O boundary.
            from cellpy.readers.cellpy_file import (
                translate as cellpy_file_translate,
            )

            cellpy_file_translate.to_native(cell.data)
        raw_loading.restore_raw_limits(cell)
        cell.limit_loaded_cycles = limits.limit_loaded_cycles
        cell.limit_data_points = limits.limit_data_points
        # cellpy_units lives on the cell. v9 meta.json has the mapping;
        # HDF5 and an empty mapping leave the units already on this cell.
        stored_units = result.cellpy_units
        if stored_units:
            cell.cellpy_units.update(stored_units)

    else:
        # raise LoadError
        logger.warning("Could not load")
        logger.warning(str(cellpy_file))

    cell_metadata.invent_a_cell_name(cell, cellpy_file)
    cell.last_uploaded_from = ds.absolute_path(cellpy_file)
    cell.cellpy_file_name = cellpy_file
    cell.last_uploaded_at = datetime.datetime.now()

    if return_cls:
        return cell


def save(
    cell: "CellpyCell",
    filename,
    force=False,
    overwrite=None,
    extension="cellpy",
    ensure_step_table=None,
    ensure_summary_table=None,
    cellpy_file_format=None,
    only_processed=False,
):
    """See ``CellpyCell.save``."""
    from cellpy.readers.cellpy_file import v9 as cellpy_file_v9

    curation.check_save(cell, only_processed)

    logger.debug(f"Trying to save cellpy-file to {filename}")
    logger.info(f" -> {filename}")

    # some checks to find out what you want
    if overwrite is None:
        overwrite = cell.overwrite_able

    if ensure_step_table is None:
        ensure_step_table = cell.ensure_step_table

    if ensure_summary_table is None:
        ensure_summary_table = cell.ensure_summary_table

    my_data = cell.data
    summary_made = my_data.has_summary
    if not summary_made and not force and not ensure_summary_table:
        logger.info("File not saved!")
        logger.info("You should not save datasets without making a summary first!")
        logger.info("If you really want to do it, use save with force=True")
        return

    step_table_made = my_data.has_steps
    if not step_table_made and not force and not ensure_step_table:
        logger.info("File not saved!" "You should not save datasets without making a step-table first!")
        logger.info("If you really want to do it, use save with force=True")
        return

    outfile_all = internals.OtherPath(filename)
    if outfile_all.is_external:
        raise ValueError(
            "Saving to a remote path is not supported. " "Provide a local path (or save locally and upload separately)."
        )
    if not outfile_all.suffix:
        logger.debug("No suffix given - adding one")
        outfile_all = outfile_all.with_suffix(f".{extension}")

    fmt = (cellpy_file_format or "").lower().strip()
    suffix = outfile_all.suffix.lower()
    if not fmt:
        if suffix in {".h5", ".hdf5"}:
            fmt = "hdf5"
        else:
            fmt = "v9"
    if fmt in {"h5", "hdf", "hdf5", "v8"}:
        fmt = "hdf5"
    elif fmt in {"v9", "cellpy", "zip"}:
        fmt = "v9"
    else:
        logger.warning(f"Unknown cellpy_file_format={cellpy_file_format!r}; using v9")
        fmt = "v9"

    if outfile_all.is_file() and not overwrite:
        logger.critical("File exists - did not save")
        logger.info(outfile_all)
        return
    curation.check_target(cell, outfile_all, fmt)

    if ensure_step_table:
        logger.debug("ensure_step_table is on")
        if not my_data.has_steps:
            logger.debug("save: creating step table")
            cell.make_step_table()

    if ensure_summary_table:
        logger.debug("ensure_summary_table is on")
        if not my_data.has_summary:
            logger.debug("save: creating summary table")
            cell.make_summary()

    logger.debug(f"trying to save to file: {outfile_all} (format={fmt})")
    # The writers stage into a temp file and replace the destination only on
    # success, so a failure here leaves any existing file untouched (#845).
    if fmt == "hdf5" and getattr(my_data, "_raw_source", None) and not my_data.has_data:
        raise ValueError("a cell loaded with load_raw=False can only be saved as v9 .cellpy")
    try:
        if fmt == "hdf5":
            legacy.warn_v8_format()
            data_to_write = my_data
            if cell.native_schema:
                # the legacy HDF5 (v8) writer expects legacy column names;
                # translate a shallow copy back to legacy (to_legacy replaces
                # frames, so cell.data stays native).
                import copy as _copy

                data_to_write = legacy.to_legacy(_copy.copy(my_data))
            cellpy_file_write.save(data_to_write, outfile_all)
            logger.debug(" all -> hdf5 OK")
        else:
            units = None
            try:
                units = cell.cellpy_units.to_frame()["value"].to_dict()
            except Exception:
                logger.debug("could not serialize cellpy_units for v9 meta", exc_info=True)
            cellpy_file_v9.save(my_data, outfile_all, cellpy_units=units)  # type: ignore[arg-type]
            logger.debug(" all -> v9 .cellpy OK")
    except PermissionError as e:
        logger.critical(f"Could not write to {outfile_all} - old file kept")
        logger.info(e)
        return


def check_file_ids(cell: "CellpyCell", rawfiles, cellpyfile, detailed=False):
    """See ``CellpyCell.check_file_ids``."""

    txt = f"Checking file ids - using '{cell.filestatuschecker}'"
    logger.info(txt)

    ids_cellpy_file = _cellpy_file_ids(cell, cellpyfile)

    logger.debug(f"cellpyfile ids: {ids_cellpy_file}")

    if not ids_cellpy_file:
        # logging.debug("hdf5 file does not exist - needs updating")
        return False

    ids_raw = _raw_file_ids(cell, rawfiles)

    if detailed:
        similar = _compare_each_id(ids_raw, ids_cellpy_file)
        return similar

    else:
        similar = _same_ids(ids_raw, ids_cellpy_file)
        if not similar:
            # logging.debug("hdf5 file needs updating")
            return False
        else:
            # logging.debug("hdf5 file is updated")
            return True


def _raw_file_ids(cell: "CellpyCell", file_names, abort_on_missing=False):
    """Get the file-ids (size or modification time) of the raw files."""

    strip_file_names = True
    check_on = cell.filestatuschecker
    if not isinstance(file_names, (list, tuple)):
        file_names = [file_names]

    ids = dict()
    for f in file_names:
        logger.debug(f"checking raw file {f}")
        fid = ds.FileID(f)
        # logging.debug(fid)
        if fid.name is None:
            warnings.warn(f"file does not exist: {f}", stacklevel=1)
            if abort_on_missing:
                sys.exit(-1)
        else:
            if strip_file_names:
                name = internals.OtherPath(f).name
            else:
                name = f
            if check_on == "size":
                ids[name] = int(fid.size)
            elif check_on == "modified":
                ids[name] = int(fid.last_modified)
            else:
                ids[name] = int(fid.last_modified)
    return ids


def _cellpy_file_ids(cell: "CellpyCell", filename: "internals.OtherPath"):
    """Get the file-ids for the cellpy_file."""

    if not isinstance(filename, internals.OtherPath):
        logger.debug("filename must be an OtherPath object")
        filename = internals.OtherPath(filename)

    use_full_filename_path = False
    check_on = cell.filestatuschecker
    logger.debug("checking cellpy-file")
    logger.debug(filename)
    if not filename.is_file():
        logger.debug("cellpy-file does not exist")
        return None

    fid_result = cellpy_file_fids.read_fid_table(filename)
    if fid_result is None:
        return None

    raw_data_files, _raw_data_files_length = fid_result
    txt = "contains %i raw files" % (len(raw_data_files))
    logger.debug(txt)
    ids = dict()
    for fid in raw_data_files:
        full_name = fid.full_name
        name = fid.name
        size = fid.size
        mod = fid.last_modified
        logger.debug(f"fileID information for: {full_name}")
        logger.debug(f"   modified: {mod}")
        logger.debug(f"   size: {size}")

        if use_full_filename_path:
            name = full_name

        if check_on == "size":
            ids[name] = int(fid.size)
        elif check_on == "modified":
            ids[name] = int(fid.last_modified)
        else:
            ids[name] = int(fid.last_modified)
    return ids


def _same_ids(ids_raw, ids_cellpy_file):
    """Check if the raw files are the ones in the cellpy file, and unchanged."""
    similar = True
    l_res = len(ids_raw)
    l_cellpy = len(ids_cellpy_file)
    if l_res == l_cellpy and l_cellpy > 0:
        for name, value in list(ids_raw.items()):
            try:
                c_value = ids_cellpy_file[name]
            except KeyError:
                logger.debug("KeyError when comparing raw and cellpy file.")
                logger.debug("Could be due to upper case vs. lower case confusion.")
                similar = False
            else:
                if c_value != value:
                    similar = False
    else:
        similar = False

    return similar


def _compare_each_id(ids_raw, ids_cellpy_file):
    """Check each raw file: is it in the cellpy file, and unchanged."""
    similar = dict()
    for name in ids_raw:
        v_cellpy = ids_cellpy_file.get(name, None)
        v_raw = ids_raw[name]
        similar[name] = False
        if v_raw is not None:
            if v_raw == v_cellpy:
                similar[name] = True
    return similar


def set_raw_datadir(cell: "CellpyCell", directory=None):
    """See ``CellpyCell.set_raw_datadir``."""

    if directory is None:
        logger.info("No directory name given")
        return
    if not os.path.isdir(directory):
        logger.info(directory)
        logger.info("Directory does not exist")
        return
    cell.raw_datadir = directory


def set_cellpy_datadir(cell: "CellpyCell", directory=None):
    """See ``CellpyCell.set_cellpy_datadir``."""

    if directory is None:
        logger.info("No directory name given")
        return
    if not os.path.isdir(directory):
        logger.info("Directory does not exist")
        return
    cell.cellpy_datadir = directory
