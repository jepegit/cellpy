"""Cellpy-file (HDF5) read path — version gate, v8 reader, shared extractors."""

from __future__ import annotations

import logging
import os
import warnings
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TYPE_CHECKING, Union

from cellpy.exceptions import WrongFileVersion
from cellpy.parameters import prms
from cellpy.parameters.internal_settings import PICKLE_PROTOCOL
from cellpy.readers.cellpy_file.format import (
    FORMAT_V8,
    HDF5_FILE_VERSION,
    MINIMUM_CELLPY_FILE_VERSION,
    CellpyFileFormat,
    get_format,
    require_hdf5_support,
)
from cellpy.parameters.legacy.update_headers import (
    rename_fid_columns,
    rename_raw_columns,
    rename_step_columns,
    rename_summary_columns,
)
from cellpy.readers import data_structures as ds
from cellpy.readers import externals
from cellpy.readers.cellpy_file import fids as cellpy_file_fids
from cellpy.readers.cellpy_file import keys as cellpy_file_keys
from cellpy.readers.cellpy_file import meta as cellpy_file_meta
from cellpy.readers.cellpy_file.selectors import LoadLimits, LoadResult

if TYPE_CHECKING:
    from cellpy.readers.data_structures import Data

_module_logger = logging.getLogger(__name__)


def local_hdf5_path(path) -> AbstractContextManager[Path]:
    """A local path suitable for ``pd.HDFStore`` (use it in a ``with`` statement).

    A remote file is copied once, and the copy is removed afterwards.
    """
    import cellpy.internals.connections as internals

    return internals.OtherPath(path).as_local()


def _is_remote(path) -> bool:
    import cellpy.internals.connections as internals

    return internals.OtherPath(path).is_external


def _resolve_table_dir(table_name: str, fmt: CellpyFileFormat) -> str:
    """Map a v8-style table dir (e.g. ``prms._cellpyfile_step``) to ``fmt``'s layout."""
    mapping = {
        FORMAT_V8.step_dir: fmt.step_dir,
        FORMAT_V8.summary_dir: fmt.summary_dir,
        FORMAT_V8.raw_dir: fmt.raw_dir,
        FORMAT_V8.fid_dir: fmt.fid_dir,
        FORMAT_V8.common_meta_dir: fmt.common_meta_dir,
        FORMAT_V8.test_dependent_meta_dir: fmt.test_dependent_meta_dir,
    }
    return mapping.get(table_name, table_name)


def read_table(path, table_name: str, *, max_cycle: int | None = None):
    """Read a single table from a cellpy-file (batch link mode and similar)."""
    with local_hdf5_path(path) as resolved:
        return _read_local_table(resolved, table_name, max_cycle=max_cycle)


def _read_local_table(resolved: Path, table_name: str, *, max_cycle: int | None = None):
    version = cellpy_file_meta.get_cellpy_file_version(resolved)
    fmt = get_format(version)
    parent_level = fmt.root
    table_dir = _resolve_table_dir(table_name, fmt)
    store_key = parent_level + table_dir

    try:
        with externals.pandas.HDFStore(resolved, mode="r") as store:
            if max_cycle is not None and table_dir == fmt.step_dir:
                data = ds.Data()
                limits = extract_summary_from_cellpy_file(
                    data,
                    parent_level,
                    store,
                    fmt.summary_dir,
                    selector={"max_cycle": max_cycle},
                )
                table = store.select(store_key)
                if limits.limit_data_points:
                    table = table.loc[
                        table["point_last"] <= limits.limit_data_points
                    ]
                return table
            return store.select(store_key)
    except KeyError as e:
        _module_logger.warning("Could not read the table")
        raise WrongFileVersion(e) from e


def _headers_summary():
    from cellpy.parameters.internal_settings import get_headers_summary

    return get_headers_summary()


def hdf5_cycle_filter(table=None, limits: LoadLimits | None = None):
    if limits is None:
        limits = LoadLimits()
    if max_cycle := limits.limit_loaded_cycles:
        if table == "summary":
            _module_logger.debug(f"limited to cycle_number {max_cycle}")
            return f"index <= {int(max_cycle)}"
        if table == "raw":
            _module_logger.debug(f"limited to data_point {limits.limit_data_points}")
            return f"index <= {int(limits.limit_data_points)}"  # type: ignore[arg-type]
        if table == "steps":
            _module_logger.debug(f"limited to data_point {limits.limit_data_points}")
            return f"index <= {int(limits.limit_data_points)}"  # type: ignore[arg-type]
    return None


def create_initial_data_set_from_cellpy_file(
    meta_dir, parent_level, store, test_dependent_meta_dir=None
):
    if test_dependent_meta_dir is not None:
        common_meta_table = store.select(parent_level + meta_dir)
        test_dependent_meta = store.select(parent_level + test_dependent_meta_dir)
        data = ds.Data()
        return data, common_meta_table, test_dependent_meta

    data = ds.Data()
    meta_table = None

    try:
        meta_table = store.select(parent_level + meta_dir)
    except KeyError as e:
        _module_logger.info("This file is VERY old - no info given here")
        _module_logger.info("You should convert the files to a newer version!")
        _module_logger.debug(e)
        return data, meta_table

    try:
        meta_table.to_dict(orient="list")
    except Exception as e:
        warnings.warn(f"Unhandled exception raised: {e}", stacklevel=2)
        return data, meta_table

    return data, meta_table


def extract_summary_from_cellpy_file(
    data: "Data",
    parent_level: str,
    store: "externals.pandas.HDFStore",
    summary_dir: str,
    selector: Union[None, dict] = None,
    limits: LoadLimits | None = None,
    upgrade_from_to: tuple | None = None,
):
    if limits is None:
        limits = LoadLimits()
    if selector is not None:
        cycle_filter = []
        if max_cycle := selector.get("max_cycle", None):
            cycle_filter.append(f"index <= {int(max_cycle)}")
            limits.limit_loaded_cycles = max_cycle
    else:
        limits.limit_loaded_cycles = None
        cycle_filter = hdf5_cycle_filter("summary", limits)

    data.summary = store.select(parent_level + summary_dir, where=cycle_filter)
    if upgrade_from_to is not None:
        old, new = upgrade_from_to
        _module_logger.debug(f"upgrading from {old} to {new}")
        data.summary = rename_summary_columns(data.summary, old, new)

    # Polars Phase A (#457): keys live in columns. The frozen v8 storage keeps
    # cycle_index as the stored index (the where-clauses above rely on it);
    # in memory it becomes a plain column.
    hdr_cycle = _headers_summary().cycle_index
    if data.summary.index.name == hdr_cycle:
        data.summary = data.summary.reset_index(
            drop=hdr_cycle in data.summary.columns
        )

    try:
        max_data_point = data.summary[_headers_summary().data_point].max()
    except KeyError as e:
        raise KeyError(
            "You are most likely trying to open a too old cellpy file"
        ) from e

    limits.limit_data_points = int(max_data_point)
    _module_logger.debug(f"data-point max limit: {limits.limit_data_points}")
    return limits


def extract_raw_from_cellpy_file(
    data,
    parent_level,
    raw_dir,
    store,
    limits: LoadLimits | None = None,
    upgrade_from_to: tuple | None = None,
):
    if limits is None:
        limits = LoadLimits()
    cycle_filter = hdf5_cycle_filter(table="raw", limits=limits)
    data.raw = store.select(parent_level + raw_dir, where=cycle_filter)
    if upgrade_from_to is not None:
        old, new = upgrade_from_to
        _module_logger.debug(f"upgrading from {old} to {new}")
        data.raw = rename_raw_columns(data.raw, old, new)

    # Polars Phase A (#457): keys live in columns. The frozen v8 storage keeps
    # data_point as the stored index (saved with drop=False, so the column is
    # also present); in memory the frame carries a plain RangeIndex.
    from cellpy.parameters.internal_settings import get_headers_normal

    hdr_data_point = get_headers_normal().data_point_txt
    if data.raw.index.name == hdr_data_point:
        data.raw = data.raw.reset_index(
            drop=hdr_data_point in data.raw.columns
        )


def extract_steps_from_cellpy_file(
    data,
    parent_level,
    step_dir,
    store,
    limits: LoadLimits | None = None,
    upgrade_from_to: tuple | None = None,
):
    if limits is None:
        limits = LoadLimits()
    try:
        data.steps = store.select(parent_level + step_dir)
        if limits.limit_data_points:
            data.steps = data.steps.loc[
                data.steps["point_last"] <= limits.limit_data_points
            ]
            _module_logger.debug(f"limited to data_point {limits.limit_data_points}")
        if upgrade_from_to is not None:
            old, new = upgrade_from_to
            _module_logger.debug(f"upgrading from {old} to {new}")
            data.steps = rename_step_columns(data.steps, old, new)
    except Exception as e:
        _module_logger.debug("could not get steps from cellpy-file: %s", e)
        data.steps = externals.pandas.DataFrame()
        warnings.warn(f"Unhandled exception raised: {e}", stacklevel=2)


def extract_fids_from_cellpy_file(
    fid_dir, parent_level, store, upgrade_from_to: tuple | None = None
):
    _module_logger.debug(f"Extracting fid table from {fid_dir} in hdf5 store")
    try:
        fid_table = store.select(parent_level + fid_dir)
        fid_table_selected = True
        if upgrade_from_to is not None:
            old, new = upgrade_from_to
            _module_logger.debug(f"upgrading from {old} to {new}")
            fid_table = rename_fid_columns(fid_table, old, new)
    except Exception as e:
        _module_logger.debug(e)
        _module_logger.debug("could not get fid from cellpy-file")
        fid_table = []
        warnings.warn("no fid_table - you should update your cellpy-file", stacklevel=2)
        fid_table_selected = False
    return fid_table, fid_table_selected


def extract_meta_from_cellpy_file(
    data: "Data",
    meta_table: "externals.pandas.DataFrame",
    test_dependent_meta_table: "externals.pandas.DataFrame",
    filename: Union[Path, str],
    upgrade_from_to: tuple | None = None,
) -> None:
    if upgrade_from_to is not None:
        old, new = upgrade_from_to
        _module_logger.debug(f"upgrading meta from {old} to {new}")

    data.loaded_from = str(filename)
    meta_dict = meta_table.to_dict(orient="list")

    for key in data.raw_limits:
        h5_key = f"{prms._cellpyfile_raw_limit_pre_id}{key}"
        try:
            v = meta_dict.pop(h5_key)
            data.raw_limits[key] = v[0]
        except KeyError:
            _module_logger.debug(f"missing key in meta_table: {h5_key}")

    for key in data.raw_units:
        h5_key = f"{prms._cellpyfile_raw_unit_pre_id}{key}"
        try:
            v = meta_dict.pop(h5_key)
            data.raw_units[key] = v[0]
        except KeyError:
            _module_logger.critical(f"missing key in meta_table: {h5_key}")

    data.meta_common.update(as_list=False, **meta_dict)
    test_dependent_meta_dict = test_dependent_meta_table.to_dict(orient="list")
    data.meta_test_dependent.update(as_list=True, **test_dependent_meta_dict)

    # Older files can carry a double-nested cycle_mode (e.g. [['anode']] when
    # a list-valued box was saved and re-wrapped by the as_list load above);
    # the engine needs a scalar (issue #509). Recursively unwrap.
    from cellpy.readers import test_meta

    data.meta_test_dependent.cycle_mode = test_meta._unwrap(
        data.meta_test_dependent.cycle_mode
    )


def _assign_fids_from_table(data: "Data", fid_table, fid_table_selected: bool) -> None:
    if fid_table_selected:
        data.raw_data_files, data.raw_data_files_length = cellpy_file_fids.convert2fid_list(
            fid_table
        )
    else:
        data.raw_data_files = []
        data.raw_data_files_length = []


def load_current_version(
    filename,
    selector=None,
    parent_level: str | None = None,
    fmt: CellpyFileFormat = FORMAT_V8,
) -> tuple["Data", LoadLimits]:
    if parent_level is None:
        parent_level = fmt.root

    _module_logger.debug(f"filename: {filename}")
    _module_logger.debug(f"selector: {selector}")
    limits = LoadLimits()
    with externals.pandas.HDFStore(filename, mode="r") as store:
        (
            data,
            meta_table,
            test_dependent_meta_table,
        ) = create_initial_data_set_from_cellpy_file(
            fmt.common_meta_dir,
            parent_level,
            store,
            test_dependent_meta_dir=fmt.test_dependent_meta_dir,
        )
        cellpy_file_keys.check_keys_in_cellpy_file(
            fmt.common_meta_dir,
            parent_level,
            fmt.raw_dir,
            store,
            fmt.summary_dir,
        )
        limits = extract_summary_from_cellpy_file(
            data,
            parent_level,
            store,
            fmt.summary_dir,
            selector=selector,
            limits=limits,
        )
        extract_raw_from_cellpy_file(
            data, parent_level, fmt.raw_dir, store, limits=limits
        )
        extract_steps_from_cellpy_file(
            data, parent_level, fmt.step_dir, store, limits=limits
        )
        fid_table, fid_table_selected = extract_fids_from_cellpy_file(
            fmt.fid_dir, parent_level, store
        )

    extract_meta_from_cellpy_file(
        data, meta_table, test_dependent_meta_table, filename
    )
    _assign_fids_from_table(data, fid_table, fid_table_selected)
    return data, limits


def load(
    filename,
    *,
    accept_old: bool = False,
    selector=None,
    parent_level: str | None = None,
    load_raw: bool = True,
) -> LoadResult:
    """Load a cellpy-file and return populated ``Data`` with explicit limits.

    Dispatches by container sniff: zip (v9 ``.cellpy``) vs HDF5 (v4–v8).
    Default ``accept_old=False`` freezes pre-v8: raises ``WrongFileVersion``
    naming ``cellpy convert`` on 1.x. Pass ``accept_old=True`` to load
    legacy vintages (escape hatch used by ``cli_api.convert``).
    ``load_raw=False`` (v9 only) skips the raw frame; see ``v9.load``.
    A remote file is read from a temporary local copy, so it cannot be combined
    with ``load_raw=False``: a later save needs the raw frame of that file.
    """
    remote = _is_remote(filename)
    if remote and not load_raw:
        raise ValueError(f"load_raw=False needs a local file; copy {filename} first")
    with local_hdf5_path(filename) as local_file:
        result = _load_local(
            local_file,
            accept_old=accept_old,
            selector=selector,
            parent_level=parent_level,
            load_raw=load_raw,
        )
    if remote:
        result.data.loaded_from = str(filename)
    return result


def _load_local(
    filename: Path,
    *,
    accept_old: bool,
    selector,
    parent_level: str | None,
    load_raw: bool,
) -> LoadResult:
    from cellpy import legacy
    from cellpy.readers.cellpy_file import v9 as cellpy_file_v9

    if parent_level is None:
        parent_level = prms._cellpyfile_root

    if parent_level != prms._cellpyfile_root:
        _module_logger.debug(
            f"Using non-default parent label for the hdf-store: {parent_level}"
        )

    if not os.path.isfile(filename):
        _module_logger.info(f"File does not exist: {filename}")
        raise IOError(f"File does not exist: {filename}")

    # v9 zip-of-parquet (sniff magic; extension is only a hint)
    if cellpy_file_v9.is_zip_cellpy(filename):
        _module_logger.debug(f"Loading v9 zip cellpy-file: {filename}")
        return cellpy_file_v9.load(filename, selector=selector, load_raw=load_raw)
    if not load_raw:
        raise ValueError(f"load_raw=False needs a v9 .cellpy file; {filename} is HDF5")

    # From here on the file is HDF5 (v4-v8), which needs PyTables (#570).
    require_hdf5_support(f"loading the HDF5 cellpy-file {filename}")

    with ds.pickle_protocol(PICKLE_PROTOCOL):
        cellpy_file_version = cellpy_file_meta.get_cellpy_file_version(filename)
        _module_logger.debug(
            f"Cellpy file version {cellpy_file_version}; selector={selector}"
        )

        if cellpy_file_version > HDF5_FILE_VERSION:
            raise WrongFileVersion(
                f"File format too new for HDF5 reader: {filename} :: "
                f"version: {cellpy_file_version}. Reload from raw or upgrade cellpy."
            )

        if cellpy_file_version < MINIMUM_CELLPY_FILE_VERSION:
            raise WrongFileVersion(
                f"File format too old: {filename} :: version: {cellpy_file_version}"
                f"Reload from raw or downgrade your cellpy!"
            )

        if cellpy_file_version < HDF5_FILE_VERSION:
            if accept_old:
                _module_logger.debug(f"old cellpy file version {cellpy_file_version}")
                _module_logger.debug(f"filename: {filename}")
                _module_logger.warning(
                    "Loading old file-type. It is recommended that you remake the step table and the "
                    "summary table."
                )
                data, limits = legacy.load_legacy(
                    filename, cellpy_file_version, selector=selector
                )
                _module_logger.debug("loaded old file")
                _module_logger.debug(data)
            else:
                raise WrongFileVersion(
                    f"File format too old (v{cellpy_file_version}): {filename}. "
                    f"Use cellpy 1.x `cellpy convert` to rewrite to v8+, then open in 2.x."
                )
        else:
            _module_logger.debug(f"Loading {filename} :: v{cellpy_file_version}")
            data, limits = load_current_version(filename, selector=selector)

    return LoadResult.from_limits(data, cellpy_file_version, limits)


def read_frames(
    filename,
    *,
    frames=("summary",),
    columns=None,
    cycles=None,
) -> LoadResult:
    """Partial v9 load: only the requested parquet frames.

    See ``cellpy.readers.cellpy_file.v9.read_frames``. HDF5 files raise
    ``ValueError`` — use ``load`` for those.
    A remote file is read from a temporary local copy.
    """
    from cellpy.readers.cellpy_file import v9 as cellpy_file_v9

    with local_hdf5_path(filename) as local_file:
        if not os.path.isfile(local_file):
            raise IOError(f"File does not exist: {filename}")
        if not cellpy_file_v9.is_zip_cellpy(local_file):
            raise ValueError(
                f"read_frames needs a v9 .cellpy zip; {filename} is not a zip cellpy file"
            )
        result = cellpy_file_v9.read_frames(
            local_file, frames=frames, columns=columns, cycles=cycles
        )
    if _is_remote(filename):
        result.data.loaded_from = str(filename)
    return result
