# -*- coding: utf-8 -*-

"""cellpy — battery cell cycling data tools."""

from __future__ import annotations

import importlib
import logging
from typing import TYPE_CHECKING, Any

from cellpy._version import __version__ as __version__

if TYPE_CHECKING:
    # What ``__getattr__`` below loads when it is first used, for type checkers.
    from cellpy import parameters as parameters
    from cellpy import readers as readers
    from cellpy.parameters import prmreader as prmreader
    from cellpy.parameters import prms as prms
    from cellpy.readers import cellreader as cellreader
    from cellpy.readers import data_structures as data_structures
    from cellpy.readers import dbreader as dbreader
    from cellpy.readers import do as do
    from cellpy.readers import filefinder as filefinder
    from cellpy.readers.cellreader import get as get
    from cellpy.readers.cellreader import merge_cells as merge_cells
    from cellpy.readers.cellreader import print_instruments as print_instruments
    from cellpy.readers.data_structures import instrument_meta_schema as instrument_meta_schema
    from cellpy.readers.data_structures import list_instruments as list_instruments

__author__ = (
    "Jan Petter Maehlen",
    "Asbjoern Ulvestad",
    "Muhammad Abdelhamid",
    "Julia Wind",
)
__email__ = (
    "jepe@ife.no",
    "Asbjorn.Ulvestad@ife.no",
    "Muhammad.Abdelhamid@ife.no",
    "julia.wind@ife.no",
)

logging.getLogger(__name__).addHandler(logging.NullHandler())

# Config loads lazily on first ``cellpy.config`` / ``config.*`` access, or via
# ``cellpy.parameters.prmreader.initialize()`` (issue #453).
#
# Heavy submodules (readers / cellreader / …) are also lazy so ``import cellpy``
# and the CLI entry point stay light (#837).

# Sanctioned top-level API (v2, issue #509): ``cellpy.get`` is the primary
# entry point; ``cellpy.merge_cells`` and ``cellpy.print_instruments`` are the
# supporting conveniences. ``cellpy.read_meta`` peeks cellpy-file metadata
# without loading frames (issue #799). ``cellpy.peek`` / ``cellpy.read_frames``
# are the cheap v9 partial-read helpers. Everything else is reached via
# explicit module paths (``cellpy.cellreader``, ``cellpy.config`` /
# ``cellpy.config.session``).

__all__ = [
    "cellreader",
    "dbreader",
    "prmreader",
    "prms",
    "filefinder",
    "get",
    "merge_cells",
    "peek",
    "print_instruments",
    "list_instruments",
    "instrument_meta_schema",
    "read_frames",
    "read_meta",
    "do",
]

_LAZY_MODULES = {
    "parameters": "cellpy.parameters",
    "readers": "cellpy.readers",
    "prms": "cellpy.parameters.prms",
    "prmreader": "cellpy.parameters.prmreader",
    "cellreader": "cellpy.readers.cellreader",
    "dbreader": "cellpy.readers.dbreader",
    "filefinder": "cellpy.readers.filefinder",
    "do": "cellpy.readers.do",
    "data_structures": "cellpy.readers.data_structures",
}

_LAZY_ATTRS = {
    "get": ("cellpy.readers.cellreader", "get"),
    "merge_cells": ("cellpy.readers.cellreader", "merge_cells"),
    "print_instruments": ("cellpy.readers.cellreader", "print_instruments"),
    "list_instruments": ("cellpy.readers.data_structures", "list_instruments"),
    "instrument_meta_schema": (
        "cellpy.readers.data_structures",
        "instrument_meta_schema",
    ),
}


def read_meta(path):
    """Read cellpy-file metadata without loading raw/steps/summary frames.

    See ``cellpy.readers.cellpy_file.read_meta`` for details.
    """
    from cellpy.readers.cellpy_file import read_meta as _read_meta

    return _read_meta(path)


def peek(path):
    """Cheap v9 manifest: meta, frame column lists, row counts, member sizes.

    Reads ``meta.json`` and parquet footers only — no table bodies. See
    ``cellpy.readers.cellpy_file.v9.peek``.
    """
    from cellpy.readers.cellpy_file import peek as _peek

    return _peek(path)


def read_frames(path, *, frames=("summary",), columns=None, cycles=None):
    """Load only selected frames from a v9 ``.cellpy`` file into a ``CellpyCell``.

    Default ``frames=("summary",)`` does not open steps or raw. ``columns``
    projects with pyarrow (native names; ``cycle`` / ``cycle_index`` alias
    ``cycle_num``). ``cycles`` keeps matching ``cycle_num`` rows. See
    ``cellpy.readers.cellpy_file.v9.read_frames``.
    """
    from cellpy.readers import cell_metadata, data_structures, raw_loading
    from cellpy.readers.cellpy_file import read_frames as _read_frames
    from cellpy.readers.cellreader import CellpyCell

    result = _read_frames(path, frames=frames, columns=columns, cycles=cycles)
    cell = CellpyCell()
    cell.data = result.data
    if cell.native_schema:
        from cellpy.readers.cellpy_file import translate as cellpy_file_translate

        cellpy_file_translate.to_native(cell.data)
    raw_loading.restore_raw_limits(cell)
    if result.cellpy_units:
        cell.cellpy_units.update(result.cellpy_units)
    cell_metadata.invent_a_cell_name(cell, path)
    cell.last_uploaded_from = data_structures.absolute_path(path)
    cell.cellpy_file_name = path
    return cell


def __getattr__(name: str) -> Any:
    if name in _LAZY_MODULES:
        mod = importlib.import_module(_LAZY_MODULES[name])
        globals()[name] = mod
        return mod
    if name in _LAZY_ATTRS:
        mod_name, attr = _LAZY_ATTRS[name]
        value = getattr(importlib.import_module(mod_name), attr)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(list(globals().keys()) + list(_LAZY_MODULES) + list(_LAZY_ATTRS))
