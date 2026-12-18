"""Cellpy-file (HDF5) write path — infotable building and store persistence."""

from __future__ import annotations

import logging
import warnings
from dataclasses import asdict

from cellpy.parameters.internal_settings import PICKLE_PROTOCOL
from cellpy.readers.cellpy_file.format import FORMAT_V8, CellpyFileFormat, require_hdf5_support
from cellpy.readers import data_structures as ds
from cellpy.readers import externals
from cellpy.readers.cellpy_file import dtype as cellpy_file_dtype
from cellpy.readers.cellpy_file import fids as cellpy_file_fids
from cellpy.readers.cellpy_file.atomic import atomic_write

_module_logger = logging.getLogger(__name__)


def _headers_normal():
    from cellpy.parameters.internal_settings import get_headers_normal

    return get_headers_normal()


def create_infotable(data, fmt: CellpyFileFormat = FORMAT_V8):
    """Build common meta, test-dependent meta, and fid tables for saving."""
    new_info_table = asdict(data.meta_common)
    new_info_table_test_dependent = asdict(data.meta_test_dependent)
    new_info_table["cellpy_file_version"] = fmt.version

    limits = data.raw_limits
    for key in limits:
        h5_key = f"{fmt.raw_limit_prefix}{key}"
        new_info_table[key] = limits[h5_key]

    units = data.raw_units
    for key in units:
        h5_key = f"{fmt.raw_unit_prefix}{key}"
        value = units[key]
        if not isinstance(value, str):
            raise IOError(
                f"raw unit for {key} ({value}) must be of type string, not {type(value)}"
            )
        new_info_table[h5_key] = value

    new_info_table = externals.pandas.DataFrame.from_records([new_info_table])
    new_info_table_test_dependent = externals.pandas.DataFrame.from_records(
        [new_info_table_test_dependent]
    )

    fidtable = cellpy_file_fids.convert2fid_table(data)
    fidtable = externals.pandas.DataFrame(fidtable)
    return new_info_table, new_info_table_test_dependent, fidtable


def save(data, path, *, format_spec: CellpyFileFormat = FORMAT_V8) -> None:
    """Write ``Data`` to a cellpy-file (HDF5) with a single owned store lifecycle."""
    require_hdf5_support(f"writing the HDF5 cellpy-file {path}")
    fmt = format_spec
    if getattr(data, "_extra_tests", None):
        _module_logger.warning(
            f"this object holds TestMeta records for non-active test_ids "
            f"{sorted(data._extra_tests)}; cellpy-file format v8 only persists "
            "the active test's metadata (full collection persistence: #510)"
        )
    common_meta_table, test_dependent_meta_table, fid_table = create_infotable(
        data, fmt=fmt
    )

    warnings.simplefilter("ignore", externals.pandas.errors.PerformanceWarning)
    try:
        with ds.pickle_protocol(PICKLE_PROTOCOL), atomic_write(path) as staged:
            with externals.pandas.HDFStore(
                staged,
                mode="w",
                complib=fmt.complib,
                complevel=fmt.complevel,
            ) as store:
                root = fmt.root
                _module_logger.debug("trying to put raw data")
                _module_logger.debug(" - lets set Data_Point as index")
                hdr_data_point = _headers_normal().data_point_txt
                if data.raw.index.name != hdr_data_point:
                    data.raw = data.raw.set_index(hdr_data_point, drop=False)
                store.put(root + fmt.raw_dir, data.raw, format=fmt.raw_format)
                _module_logger.debug(" raw -> hdf5 OK")

                _module_logger.debug("trying to put summary")
                store.put(
                    root + fmt.summary_dir,
                    data.summary,
                    format=fmt.summary_format,
                )
                _module_logger.debug(" summary -> hdf5 OK")

                _module_logger.debug("trying to put meta data")
                store.put(
                    root + fmt.common_meta_dir,
                    common_meta_table,
                    format=fmt.infotable_format,
                )
                _module_logger.debug(" common meta -> hdf5 OK")
                store.put(
                    root + fmt.test_dependent_meta_dir,
                    test_dependent_meta_table,
                    format=fmt.infotable_format,
                )
                _module_logger.debug(" test dependent meta -> hdf5 OK")

                _module_logger.debug("trying to put fidtable")
                store.put(
                    root + fmt.fid_dir, fid_table, format=fmt.fidtable_format
                )
                _module_logger.debug(" fid -> hdf5 OK")

                _module_logger.debug("trying to put step")
                try:
                    store.put(
                        root + fmt.step_dir,
                        data.steps,
                        format=fmt.stepdata_format,
                    )
                    _module_logger.debug(" step -> hdf5 OK")
                except TypeError:
                    cellpy_file_dtype.fix_dtype_step_table(data)
                    store.put(
                        root + fmt.step_dir,
                        data.steps,
                        format=fmt.stepdata_format,
                    )
                    _module_logger.debug(" fixed step -> hdf5 OK")
    finally:
        warnings.simplefilter("default", externals.pandas.errors.PerformanceWarning)
