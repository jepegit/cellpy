"""Native DB-journal engine for batch v3.

Reads a batch selection from a cellpy database (the simple Excel reader or the
JSON readers) into a pandas ``pages`` frame, then hands it to
`db` which converts it to the polars `Journal`.

This is the native replacement for the ``LabJournal.from_db`` path that used
to live in ``cellpy/utils/batch_tools`` (``batch_journals`` + ``engines`` +
``batch_helpers``), removed in 2.1. The database readers themselves
(`dbreader`, `json_dbreader`) are
unchanged and still own the actual db access; only the journal-building glue
moved here.
"""

from __future__ import annotations

import logging
import time
import warnings
from typing import Any, List, Optional

import pandas as pd

import cellpy.config as config
from cellpy import filefinder
from cellpy.exceptions import UnderDefined
from cellpy.parameters.internal_settings import (
    get_headers_journal,
    get_headers_summary,
)
from cellpy.readers import data_structures as core
from cellpy.readers import dbreader, json_dbreader
from cellpy.readers.data_structures import PagesDictBase

logger = logging.getLogger(__name__)

hdr_journal = get_headers_journal()
hdr_summary = get_headers_summary()

PagesDict = PagesDictBase

CELL_TYPE_IDS = ["cc", "ec", "eth"]


# --- reader construction ---------------------------------------------------


def make_db_reader(
    db_reader: Any = "default",
    db_file: str | None = None,
    column_map: Any = None,
):
    """Build a db-reader object from a ``db_reader`` selector.

    Mirrors the reader construction that used to live in
    ``LabJournal.__init__``. Returns ``None`` for ``"off"``/``None`` (no db).
    A reader object passed in directly is returned unchanged.
    """
    if db_reader is None:
        return None

    if not isinstance(db_reader, str):
        # already a reader object
        return db_reader

    if db_reader == "off":
        return None
    if db_reader == "default":
        db_reader = config.db.db_type

    if db_reader in ("simple_excel_reader", "default"):
        return dbreader.Reader()

    if db_reader == "batbase_json_reader":
        if db_file is None:
            raise UnderDefined("db_file is not provided")
        import os

        if not os.path.exists(db_file):
            raise FileNotFoundError(f"The file {db_file} does not exist")
        return json_dbreader.BatBaseJSONReader(json_file=db_file)

    if db_reader == "custom_json_reader":
        if db_file is None:
            raise UnderDefined("db_file is not provided")
        import os

        if not os.path.exists(db_file):
            raise FileNotFoundError(f"The file {db_file} does not exist")
        return json_dbreader.CustomJSONReader(json_file=db_file, column_map=column_map)

    if db_reader == "sql_db_reader":
        raise NotImplementedError("sql_db_reader is not implemented yet")

    raise UnderDefined(f"The db-reader '{db_reader}' is not supported")


# --- helpers (ported from batch_helpers) -----------------------------------


def create_factory():
    """Build an instrument factory (used to resolve raw-file extensions)."""
    instrument_factory = core.InstrumentFactory()
    instruments = core.find_all_instruments()
    for instrument_id, instrument in instruments.items():
        instrument_factory.register_builder(instrument_id, instrument)
    return instrument_factory


def _dump_raw_file_directory(project=None, raw_file_dir=None, project_dir=None):
    """One directory dump for ``auto_use_file_list`` (#900).

    Scoped to ``project_dir`` (or the batch ``project``) by an exact join. A
    missing folder is an error, not an empty journal; the message suggests
    folders with a similar name, but none is picked (#691).
    """
    from cellpy.internals.connections import OtherPath

    if project_dir is None:
        project_dir = project
    if raw_file_dir is None:
        raw_file_dir = config.paths.rawdatadir
    given = raw_file_dir if isinstance(raw_file_dir, (list, tuple)) else [raw_file_dir]

    roots = []
    for d in given:
        root = OtherPath(d)
        if project_dir:
            root = root / project_dir
        if not root.is_dir():
            hint = filefinder.did_you_mean(root) if project_dir else ""
            raise FileNotFoundError(
                f"auto_use_file_list is on, but the raw-file directory "
                f"{root.full_path} does not exist.{hint} Point rawdatadir (and the "
                "batch project) at an existing folder, or set "
                "config.batch.auto_use_file_list = False."
            )
        roots.append(root)

    logger.info(
        "auto_use_file_list: dumping %s once",
        ", ".join(r.full_path for r in roots),
    )
    return filefinder.find_in_raw_file_directory(
        raw_file_dir=roots if len(roots) > 1 else roots[0]  # type: ignore[arg-type]
    )


def find_files(
    info_dict,
    file_list=None,
    pre_path=None,
    sub_folders=None,
    skip_file_search=False,
    project=None,
    **kwargs,
):
    """Find raw/cellpy files for each cell using `filefinder`.

    Populates ``raw_file_names`` and ``cellpy_file_name`` in ``info_dict``.
    When ``skip_file_search`` is True no search runs: file columns the reader
    already filled (e.g. a custom JSON db carrying the paths) are kept, and
    missing or empty ones are padded with ``None`` per cell so the dict still
    frames as one row per cell (#1017).

    When ``config.batch.auto_use_file_list`` is True and the caller did not
    supply ``file_list``, the raw-file directory is dumped **once** (scoped to
    ``project_dir`` / ``project``) and every cell is matched against that list
    instead of searching the tree per cell. The default of that setting is
    False, so nothing changes unless it is switched on.
    """
    if skip_file_search:
        number_of_cells = len(
            info_dict.get(
                hdr_journal["file_name_indicator"],
                info_dict.get(hdr_journal["filename"], []),
            )
        )
        for key in (hdr_journal["raw_file_names"], hdr_journal["cellpy_file_name"]):
            if not info_dict.get(key):
                info_dict[key] = [None] * number_of_cells
        return info_dict

    from cellpy.internals.progress import emit

    emit("search")

    if file_list is None and config.batch.auto_use_file_list:
        file_list = _dump_raw_file_directory(
            project=project,
            raw_file_dir=kwargs.get("raw_file_dir"),
            project_dir=kwargs.get("project_dir"),
        )

    sub_folders = sub_folders or config.file_names.sub_folders
    instrument_factory = create_factory()
    file_name_indicators = info_dict.get(
        hdr_journal["file_name_indicator"], hdr_journal["filename"]
    )

    if hdr_journal["raw_file_names"] not in info_dict:
        info_dict[hdr_journal["raw_file_names"]] = []
    if hdr_journal["cellpy_file_name"] not in info_dict:
        info_dict[hdr_journal["cellpy_file_name"]] = []

    missing_raw: list[str] = []
    for i, run_name in enumerate(file_name_indicators):
        try:
            instrument = info_dict[hdr_journal["instrument"]][i]
            raw_ext = instrument_factory.query(instrument, "raw_ext")
            if raw_ext:
                config.file_names.raw_extension = raw_ext
        except IndexError:
            warnings.warn(f"no instrument given for {run_name}", stacklevel=2)

        logger.debug(f"checking for {run_name}")
        raw_files, cellpyfile = filefinder.search_for_files(
            run_name,
            file_list=file_list,
            with_prefix=True,
            pre_path=pre_path,
            sub_folders=sub_folders,
            **kwargs,
        )
        if not raw_files:
            raw_files = None  # type: ignore[assignment]
            missing_raw.append(str(run_name))
        info_dict[hdr_journal["raw_file_names"]].append(raw_files)
        info_dict[hdr_journal["cellpy_file_name"]].append(cellpyfile)

    if missing_raw:
        warnings.warn(
            f"filefinder found no raw files for {len(missing_raw)} cell(s): "
            f"{', '.join(missing_raw)}. Check paths.rawdatadir (and OtherPath "
            "hosts) plus the filename indicators in the database.",
            UserWarning,
            stacklevel=2,
        )

    return info_dict


def _group_label_from_raw(value):
    """Keep a display label when the db ``group`` cell is text, not a number.

    ``fix_groups`` renumbers every distinct value to 1..N, so a name such as
    ``"Si-rich"`` would otherwise vanish. Numeric cells (``1``, ``1.0``,
    ``"2"``) stay unlabeled so plots keep showing the group id.
    """
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if not text or text.lower() in ("none", "nan"):
        return None
    try:
        float(text)
    except ValueError:
        return text
    return None


def group_labels_from_raw(groups):
    """Map a raw db ``group`` column to journal ``group_label`` values."""
    return [_group_label_from_raw(g) for g in groups]


def fix_groups(groups):
    """Renumber arbitrary group labels to consecutive ints starting at 1."""
    _groups = []
    unique_groups = list(set(groups))
    lookup = {}
    for i, g in enumerate(unique_groups):
        lookup[g] = i + 1
    for g in groups:
        _groups.append(lookup[g])
    return _groups


def make_unique_groups(info_df):
    """Clean up group numbering and assign per-group sub-group numbers."""
    unique_g = info_df[hdr_journal.group].unique()
    unique_g = sorted(unique_g)
    new_unique_g = list(range(len(unique_g)))
    info_df[hdr_journal.sub_group] = info_df[hdr_journal.group] * 0
    for i, j in zip(unique_g, new_unique_g, strict=False):
        counter = 1
        for indx, _row in info_df.loc[info_df[hdr_journal.group] == i].iterrows():
            info_df.at[indx, hdr_journal.sub_group] = counter
            counter += 1
        info_df.loc[info_df[hdr_journal.group] == i, hdr_journal.group] = j + 1
    return info_df


def _remove_date_and_celltype(label):
    parts = label.split("_")
    parts.pop(0)
    try:
        if parts[-1] in CELL_TYPE_IDS:
            parts.pop(-1)
    except IndexError:
        logger.debug("could not remove date and cell type; using label as is")
        return label
    return "_".join(parts)


def create_labels(label, *args):
    """Re-format a run-name into a display label (drops the leading date)."""
    return _remove_date_and_celltype(label)


# --- pages-dict builders (ported from engines) -----------------------------


def _query(reader_method, cell_ids, column_name=None):
    if not any(cell_ids):
        logger.debug("Received empty cell_ids")
        return []

    try:
        if column_name is None:
            result = [reader_method(cell_id) for cell_id in cell_ids]
        else:
            result = [reader_method(column_name, cell_id) for cell_id in cell_ids]
    except Exception as e:
        logger.debug("Error in querying db.")
        logger.debug(e)
        result = [None for _ in range(len(cell_ids))]
    return result


def _create_pages_dict(
    reader,
    cell_ids: Optional[List[Any]] = None,
    batch_name: Optional[str] = None,
    include_key: bool = False,
    include_individual_arguments: bool = True,
    additional_column_names: Optional[List[str]] = None,
) -> PagesDict:
    """Build the raw ``pages`` dict from a reader and a set of cell IDs."""
    if cell_ids is None:
        logger.debug("cell_ids is None")
        pages_dict = reader.from_batch(
            batch_name=batch_name,
            include_key=include_key,
            include_individual_arguments=include_individual_arguments,
        )
        return pages_dict

    logger.debug("cell_ids is not None")
    pages_dict = dict()
    pages_dict[hdr_journal["filename"]] = _query(reader.get_cell_name, cell_ids)
    number_of_cells = len(pages_dict[hdr_journal["filename"]])
    logger.debug(f"number of cells in the batch: {number_of_cells}")
    if include_key:
        pages_dict[hdr_journal["id_key"]] = cell_ids
    if include_individual_arguments:
        pages_dict[hdr_journal["argument"]] = _query(reader.get_args, cell_ids)
    pages_dict[hdr_journal["mass"]] = _query(reader.get_mass, cell_ids)
    pages_dict[hdr_journal["total_mass"]] = _query(reader.get_total_mass, cell_ids)
    try:
        pages_dict[hdr_journal["nom_cap_specifics"]] = _query(
            reader.get_nom_cap_specifics, cell_ids
        )
    except Exception as e:
        logger.debug(f"Error in getting nom_cap_specifics: {e}")
        pages_dict[hdr_journal["nom_cap_specifics"]] = "gravimetric"
    try:
        _file_name_indicator = _query(reader.get_file_name_indicator, cell_ids)
        if _file_name_indicator is None:
            _file_name_indicator = _query(reader.get_cell_name, cell_ids)
        pages_dict[hdr_journal["file_name_indicator"]] = _file_name_indicator
    except Exception as e:
        logger.debug(f"Error in getting file_name_indicator: {e}")
        pages_dict[hdr_journal["file_name_indicator"]] = pages_dict[
            hdr_journal["filename"]
        ]

    journal_fields = [
        ("loading", reader.get_loading),
        ("nom_cap", reader.get_nom_cap),
        ("area", reader.get_area),
        ("experiment", reader.get_experiment_type),
        ("fixed", reader.inspect_hd5f_fixed),
        ("label", reader.get_label),
        ("cell_type", reader.get_cell_type),
        ("instrument", reader.get_instrument),
        ("comment", reader.get_comment),
        ("group", reader.get_group),
    ]

    for field_name, reader_method in journal_fields:
        try:
            pages_dict[hdr_journal[field_name]] = _query(reader_method, cell_ids)
        except Exception as e:
            logger.debug(f"Error in getting {field_name}: {e}")

    if additional_column_names is not None:
        for k in additional_column_names:
            try:
                pages_dict[k] = _query(reader.get_by_column_label, cell_ids, k)
            except Exception as e:
                logger.info(f"Could not retrieve from column {k} ({e})")

    pages_dict[hdr_journal["raw_file_names"]] = []
    pages_dict[hdr_journal["cellpy_file_name"]] = []

    return pages_dict


def _report_suspected_duplicate_id(e, what="do it", on=None):
    logger.warning(f"could not {what}")
    logger.warning(f"{on}")
    logger.warning("maybe you have a corrupted db?")
    logger.warning(
        "typically happens if the cell_id is not unique (several rows or records in "
        "your db has the same cell_id or key) or if you have non-unique cell names"
    )
    logger.warning(e)


def _check_pages_frame(pages):
    duplicates = pages.index.duplicated()
    if duplicates.any():
        logger.critical(
            f"Oh no! Found {duplicates.sum()} duplicate cell names in your db - "
            "this is not allowed!"
        )
        logger.critical(f"Duplicate cell names: {pages.index[duplicates].tolist()}")
    logger.debug(f"pages.shape: {pages.shape}")


def simple_db_engine(
    reader=None,
    cell_ids=None,
    file_list=None,
    pre_path=None,
    include_key=False,
    include_individual_arguments=True,
    additional_column_names=None,
    batch_name=None,
    clean_journal=False,
    **kwargs,
) -> pd.DataFrame:
    """Look up cell metadata from the db and find the matching files.

    Returns a pandas ``pages`` frame indexed by cell name. ``reader`` is a
    `Reader` (or a JSON reader exposing a
    ``pages_dict``); ``cell_ids`` are pre-selected db keys, or ``batch_name``
    is used to select. ``**kwargs`` are forwarded to the file finder.
    """
    logger.debug("simple_db_engine")
    if reader is None:
        reader = dbreader.Reader()
        logger.debug("No reader provided. Creating one myself.")

    if isinstance(reader, str):
        match reader:
            case "simple_excel_reader":
                reader = dbreader.Reader()
            case "batbase_json_reader":
                reader = json_dbreader.BatBaseJSONReader()
            case _:
                raise ValueError(f"Invalid reader: {reader}")

    if isinstance(reader, dbreader.Reader):
        pages_dict = _create_pages_dict(
            reader=reader,
            cell_ids=cell_ids,
            batch_name=batch_name,
            include_key=include_key,
            include_individual_arguments=include_individual_arguments,
            additional_column_names=additional_column_names,
        )
    elif hasattr(reader, "pages_dict"):
        pages_dict = reader.pages_dict
        logger.debug(
            "pages_dict from reader (number of cells): "
            f"{len(pages_dict.get(hdr_journal['filename'], []))}"
        )
    else:
        raise UnderDefined(
            "Unsupported reader (must be dbreader.Reader or provide "
            f"pages_dict): {type(reader)}"
        )

    del reader

    _groups = pages_dict[hdr_journal["group"]]
    pages_dict[hdr_journal["group_label"]] = group_labels_from_raw(_groups)
    groups = fix_groups(_groups)
    pages_dict[hdr_journal["group"]] = groups

    my_timer_start = time.time()
    logger.debug("finding files")
    pages_dict = find_files(
        pages_dict, file_list=file_list, pre_path=pre_path, **kwargs
    )
    logger.debug("files found")
    my_timer_end = time.time()
    if (my_timer_end - my_timer_start) > 5.0:
        logger.debug(
            "The function find_files was very slow. "
            "Save your journal so you don't have to run it again!"
        )

    pages = pd.DataFrame(pages_dict)
    if clean_journal:
        if hdr_journal["file_name_indicator"] in pages.columns:
            pages = pages.drop(columns=[hdr_journal["file_name_indicator"]])

    try:
        pages = pages.sort_values([hdr_journal.group, hdr_journal.filename])
    except TypeError as e:
        _report_suspected_duplicate_id(
            e, "sort the values", pages[[hdr_journal.group, hdr_journal.filename]]
        )

    pages = make_unique_groups(pages)

    try:
        pages[hdr_journal.label] = pages[hdr_journal.filename].apply(create_labels)
    except AttributeError as e:
        _report_suspected_duplicate_id(
            e, "make labels", pages[[hdr_journal.label, hdr_journal.filename]]
        )
    except IndexError as e:
        logger.debug(f"Could not make labels: {e}")
    else:
        pages = pages.set_index(hdr_journal["filename"])

    _check_pages_frame(pages)
    return pages
