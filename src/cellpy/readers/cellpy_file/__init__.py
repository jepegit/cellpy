"""Cellpy-file I/O package (HDF5 v4–v8 and zip-of-parquet v9)."""

from cellpy.readers.cellpy_file.format import (
    CELLPY_FILE_VERSION,
    HDF5_FILE_VERSION,
    MINIMUM_CELLPY_FILE_VERSION,
    FORMAT_V4,
    FORMAT_V5,
    FORMAT_V6,
    FORMAT_V7,
    FORMAT_V8,
    CellpyFileFormat,
    get_format,
)
from cellpy.readers.cellpy_file.selectors import (
    CellpyManifest,
    LoadLimits,
    LoadResult,
    LoadSelector,
)

__all__ = [
    "CELLPY_FILE_VERSION",
    "HDF5_FILE_VERSION",
    "MINIMUM_CELLPY_FILE_VERSION",
    "CellpyFileFormat",
    "CellpyManifest",
    "FORMAT_V4",
    "FORMAT_V5",
    "FORMAT_V6",
    "FORMAT_V7",
    "FORMAT_V8",
    "LoadLimits",
    "LoadResult",
    "LoadSelector",
    "get_format",
    "load",
    "load_meta_archive",
    "peek",
    "read_fid_table",
    "read_frames",
    "read_meta",
    "read_table",
    "save",
    "save_meta_archive",
]


def __getattr__(name: str):
    if name == "load":
        from cellpy.readers.cellpy_file.read import load

        return load
    if name == "save":
        from cellpy.readers.cellpy_file.write import save

        return save
    if name == "read_table":
        from cellpy.readers.cellpy_file.read import read_table

        return read_table
    if name == "read_fid_table":
        from cellpy.readers.cellpy_file.fids import read_fid_table

        return read_fid_table
    if name == "save_meta_archive":
        from cellpy.readers.cellpy_file.meta_archive import save_meta_archive

        return save_meta_archive
    if name == "load_meta_archive":
        from cellpy.readers.cellpy_file.meta_archive import load_meta_archive

        return load_meta_archive
    if name == "read_meta":
        from cellpy.readers.cellpy_file.meta_archive import read_meta

        return read_meta
    if name == "peek":
        from cellpy.readers.cellpy_file.v9 import peek

        return peek
    if name == "read_frames":
        from cellpy.readers.cellpy_file.read import read_frames

        return read_frames
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
