"""The one import point for cellpy's legacy (cellpy 1.x schema) machinery.

Stage 6, X1 (#1371). Everything that still speaks the cellpy 1.x column
names goes through this module, so the sunset deletion (X3, after the v1.x
gate on 2027-07-26) is: delete this module, then fix what no longer imports.

Using the legacy *runtime*, ``CellpyCell(native_schema=False)``, raises a
``DeprecationWarning`` (once per process) through `legacy_core`, and so does
opening or saving an HDF5 cellpy-file, through `warn_v8_format`. The other
helpers are plumbing that supported features still need, so they do not
warn.

Inventory (2026-12-28). Sites in ``src`` that use the legacy schema:

| Site | What it needs | Why it is still there |
| --- | --- | --- |
| ``CellpyCell.__init__`` (``native_schema=False``) | `legacy_core` | the legacy runtime itself (v1.x frames) |
| ``readers.raw_loading`` (ported loader, legacy schema) | `to_legacy` | ported loaders give native frames |
| ``readers.cell_files.save`` (HDF5 / v8 format) | `to_legacy`, `warn_v8_format` | the v8 writer is written against legacy names |
| ``readers.merger`` (``native_schema=False``) | ``translate`` | merge works on native names; a legacy cell is translated there and back |
| ``readers.cell_files.load``, ``cellpy_file.read_meta`` (HDF5) | `warn_v8_format` | v8 files can still be opened directly |
| ``cellpy_file.v9.load`` / ``load_meta`` | `to_legacy` | frames are normalised to legacy names before ``to_native`` |
| ``cellpy_file.read.load`` (``accept_old=True``) | `load_legacy` | pre-v8 cellpy files (``cellpy convert``) |

Translation tables live in ``cellpy.readers.cellpy_file.translate`` and in
cellpy-core (``cellpycore.legacy.mapping``); both go in X3 too.
"""

from __future__ import annotations

from typing import Any

from cellpy._deprecation import warn_once
from cellpy.parameters.internal_settings import HDF5_FILE_VERSION

#: The deprecation entry for the legacy runtime (also seeded in DEPRECATIONS.md).
DEPRECATED_NAME = "CellpyCell(native_schema=False)"
REPLACEMENT = "the native schema (the default; use cell.schema for column names)"
#: When the legacy runtime goes away (the release is chosen at the gate).
REMOVAL = "X3, after the 2027-07-26 gate"
INTRODUCED = "2.4"

#: The deprecation entry for opening and saving HDF5 cellpy-files directly
#: (#1439). ``cellpy convert`` keeps reading them and does not warn.
V8_FORMAT_NAME = "the v8 (HDF5, .h5) cellpy-file format"
V8_FORMAT_REPLACEMENT = "the v9 .cellpy format (run 'cellpy convert old.h5 new.cellpy')"
V8_FORMAT_INTRODUCED = "2.5"


def legacy_core(*, debug: bool = False, stacklevel: int = 3) -> Any:
    """A cellpy-core ``OldCellpyCellCore`` for ``CellpyCell(native_schema=False)``.

    Warns once per process: the legacy runtime is deprecated.
    """
    from cellpycore.cell_core import OldCellpyCellCore

    warn_once(DEPRECATED_NAME, REPLACEMENT, removal=REMOVAL, introduced=INTRODUCED, stacklevel=stacklevel)
    return OldCellpyCellCore(initialize=False, debug=debug)


def warn_v8_format(file_version: int = HDF5_FILE_VERSION) -> None:
    """Warn that opening and saving HDF5 cellpy-files directly goes away.

    Does nothing when ``file_version`` is newer than the HDF5 layouts (v9).

    Warns once per process, so a batch of old files gives one warning.
    """
    if file_version > HDF5_FILE_VERSION:
        return
    warn_once(
        V8_FORMAT_NAME,
        V8_FORMAT_REPLACEMENT,
        removal=REMOVAL,
        introduced=V8_FORMAT_INTRODUCED,
        from_outside_cellpy=True,
    )


def to_legacy(data: Any, **kwargs: Any) -> Any:
    """Translate a ``Data`` object's frames to legacy column names (in place).

    See ``cellpy.readers.cellpy_file.translate.to_legacy``.
    """
    from cellpy.readers.cellpy_file import translate

    return translate.to_legacy(data, **kwargs)


def load_legacy(*args: Any, **kwargs: Any) -> Any:
    """Read a pre-v8 cellpy (HDF5) file.

    See ``cellpy.readers.cellpy_file.legacy_read.load_legacy``.
    """
    from cellpy.readers.cellpy_file import legacy_read

    return legacy_read.load_legacy(*args, **kwargs)
