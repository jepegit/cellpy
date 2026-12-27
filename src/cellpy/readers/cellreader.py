    # -*- coding: utf-8 -*-
"""Datareader for cell testers and potentiostats.

This module is used for loading data and databases created by different cell
testers and exporting them in a common ``.cellpy`` format. Any registered
instrument loader can provide the raw files (``cellpy.print_instruments()``).

Examples:
    >>> c = cellpy.get(["super_battery_run_01.res", "super_battery_run_02.res"]) # loads and merges the runs
    >>> voltage_curves = c.get_cap()
    >>> c.save("super_battery_run.cellpy")
"""

import cellpy.config as config

import collections
import copy
import logging
import numbers
import os
import sys
import time
import datetime
import uuid
import warnings
from pathlib import Path
from typing import Union, List, Optional, Iterable, Any

import numpy as np
from pint import UndefinedUnitError

from . import externals as externals
from cellpy.readers import data_structures as ds
from cellpy.exporters import tabular as exporters_tabular
from cellpy.readers import capacity_curves
from cellpy.readers import slicing
from cellpy.readers import summary_extras
from cellpy.readers import test_meta
import cellpy.internals.connections as internals

from cellpy.exceptions import (
    DeprecatedFeature,
    EmptyRawFile,
    LoaderError,
    MixedCycleModesError,
    NoDataFound,
)
from cellpy.parameters import prms
from cellpy.parameters.cell_schema import CellSchema
from cellpy.parameters.internal_settings import (
    get_cellpy_units,
    headers_normal,
    headers_step_table,
    headers_summary,
    merge_raw_limits,
    merge_raw_units,
    raw_limits_are_recorded,
    get_default_output_units,
    PICKLE_PROTOCOL,
    CellpyUnits,
)

# cellpy-core seam: CellpyCell delegates Data ownership and the per-cycle summary
# pipeline to cellpy-core. The legacy bridge (OldCellpyCellCore, cellpy 1.x
# headers) comes from cellpy.legacy, the one import point for the legacy schema.
# cellpy-core's __init__ is intentionally empty, so import submodules.
from cellpycore import units as core_units
from cellpycore.config import STEP_TYPES, StepDirection

from cellpy.readers.cellpy_file import dtype as cellpy_file_dtype
from cellpy.readers.cellpy_file import fids as cellpy_file_fids
from cellpy.readers.cellpy_file import read as cellpy_file_read
from cellpy.readers.cellpy_file import write as cellpy_file_write

DIGITS_C_RATE = 5

# Meta fields that drive scaled / equivalent-cycle summary columns (not the
# base cycle-end summary from ``make_core_summary``). Used by apps after
# post-load edits (mass / area / nom-cap / cycle mode) — see ``refresh_after``.
# C-rates are current / absolute nominal capacity, so mass, area, and
# nominal_capacity refreshes recompute them from the step table.
_C_RATE_REFRESH_FIELDS = frozenset(
    {"mass", "active_electrode_area", "nominal_capacity"}
)
SUMMARY_META_DEPENDENCIES = {
    "mass": {
        "affects": ("*_gravimetric", "charge_c_rate", "discharge_c_rate"),
        "notes": (
            "Gravimetric specific columns are absolute × (mass conversion factor). "
            "When nominal capacity is gravimetric, mass also rescales C-rates. "
            "Call refresh_after(('mass',)) after changing mass."
        ),
    },
    "active_electrode_area": {
        "affects": ("*_areal", "charge_c_rate", "discharge_c_rate"),
        "notes": (
            "Areal specific columns are absolute × (area conversion factor). "
            "When nominal capacity is areal, area also rescales C-rates. "
            "Call refresh_after(('active_electrode_area',)) after changing area."
        ),
    },
    "nominal_capacity": {
        "affects": (
            "normalized_cycle_index",
            "equivalent_full_cycles",
            "test_cumulated_capacity_throughput",
            "charge_c_rate",
            "discharge_c_rate",
            "soc_start",
            "soc_end",
            "ah_balance_start",
            "ah_balance_end",
            "ah_balance_max",
            "ah_balance_min",
            "ah_balance_reanchor_offset",
        ),
        "notes": (
            "Absolute nominal capacity rescales equivalent-cycle / EFC columns "
            "and recomputes charge_c_rate / discharge_c_rate from step current. "
            "Opt-in SOC / Ah-balance columns (from add_soc) are rebuilt when "
            "already present. "
            "Call refresh_after(('nominal_capacity',)) after changing it."
        ),
    },
    "cycle_mode": {
        "affects": (
            "normalized_cycle_index",
            "equivalent_full_cycles",
        ),
        "notes": (
            "Inverted (anode) cycle_mode selects discharge vs charge capacity "
            "when deriving equivalent-cycle columns. Plot charge/discharge "
            "interpretation also depends on cycle_mode."
        ),
    },
}

_SUMMARY_META_FIELD_ALIASES = {
    "mass": "mass",
    "active_mass": "mass",
    "active_electrode_area": "active_electrode_area",
    "area": "active_electrode_area",
    "nominal_capacity": "nominal_capacity",
    "nom_cap": "nominal_capacity",
    "cycle_mode": "cycle_mode",
}


def _frame_to_pandas(frame):
    """pandas view of a core (polars) frame; pandas passes through."""
    return frame.to_pandas() if hasattr(frame, "to_pandas") else frame


def _max_or(frame, column, previous):
    """Running max of ``column`` over the frames seen so far (``None`` = none yet)."""
    if column not in frame.columns or not len(frame):
        return previous
    current = frame[column].max()
    return current if previous is None else max(previous, current)


def _null_column(index, dtype):
    """An all-null column for ``index`` of ``dtype`` (float for integer and bool, which hold no null)."""
    if getattr(dtype, "kind", None) in "iub":
        dtype = "float64"
    return externals.pandas.Series(index=index, dtype=dtype)


def _shift_continuation_raw(
    raw, *, last_data_point, last_cycle, diff_time, data_point_col, cycle_col, test_time_col
):
    """Offset a continuation file's raw (in place) to follow the frames before it.

    Data points and cycles continue from the last ones seen; test time is
    shifted by the difference between the two files' start times. Same
    arithmetic as a multi-file ``from_raw`` / ``merge(mode="continuation")``.
    """
    raw[data_point_col] = raw[data_point_col] + (last_data_point or 0)
    raw[cycle_col] = raw[cycle_col] + (last_cycle or 0)
    raw[test_time_col] = raw[test_time_col] + diff_time


def _drop_step_ir(steps):
    """``steps`` without the opt-in `CellpyCell.add_step_ir` columns (None stays None)."""
    from cellpy.utils.step_ir import STEP_IR_COLUMNS

    if steps is None:
        return None
    return steps.drop(columns=list(STEP_IR_COLUMNS), errors="ignore")


def _align_dtypes(chunk, existing):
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


def _uri_basename(uri) -> str:
    return str(uri).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _uri_is_path(uri, full_name) -> bool:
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


def normalize_summary_meta_fields(fields=None):
    """Normalize meta field names for ``SUMMARY_META_DEPENDENCIES`` / ``refresh_after``.

    Args:
        fields: One field name, an iterable of names, or ``None`` (all keys).

    Returns:
        tuple: Canonical field names in stable order.

    Raises:
        ValueError: If a name is not a known meta field / alias.
    """
    if fields is None:
        return tuple(SUMMARY_META_DEPENDENCIES.keys())
    if isinstance(fields, str):
        fields = (fields,)
    seen = []
    for raw in fields:
        key = _SUMMARY_META_FIELD_ALIASES.get(str(raw).strip().lower())
        if key is None:
            known = ", ".join(sorted(_SUMMARY_META_FIELD_ALIASES))
            raise ValueError(
                f"Unknown summary meta field {raw!r}. Expected one of: {known}"
            )
        if key not in seen:
            seen.append(key)
    return tuple(seen)


# TODO: @jepe - new feature - method for assigning new cycle numbers and step numbers
#   - Sometimes the user forgets to increment the cycle number and it would be good
#   to have a method so that its possible to set new cycle numbers manually
#   - Some testers merges different steps into one (e.g CC-CV), it would be nice to have
#   a method for "splitting that up"

# TODO: @jepe - performance warnings - mixed types within cols (pytables)

# warnings.filterwarnings("ignore", category=wq.pandas.io.pytables.PerformanceWarning)
# externals.pandas.set_option("mode.chained_assignment", None)  # "raise", "warn", None

_module_logger = logging.getLogger(__name__)


# def ds.Q(value, *args, **kwargs):
#     """Convert value to pint quantity."""
#     ureg, Q = ds.get_pint_unit_registry()
#     return Q(value, *args, **kwargs)


# Instruments that read from a database rather than a file (used for the
# provenance ``source_kind`` and for cellpy.get's db-path detection).
DB_READER_INSTRUMENTS = ("arbin_sql", "arbin_sql_7")


# The cell attribute each specific mode scales on (#1223).
_SCALE_ATTRIBUTES = {
    "gravimetric": "mass",
    "areal": "active_electrode_area",
    "volumetric": "volume",
}


def _has_non_positive_scale(dataset, value, mode) -> bool:
    """Check if the value a specific mode scales on is zero or negative.

    A metadata source can give a mass (or area, volume) of 0 when the value
    is not stored. It cannot be used for scaling, so it is treated as missing
    and a warning is logged (#1223).
    """
    attribute = _SCALE_ATTRIBUTES.get(mode)
    if attribute is None:
        return False
    if value is not None:
        scale, source = value, "given as value"
    else:
        scale, source = getattr(dataset, attribute, None), "from the cell metadata"
    if isinstance(scale, str):
        try:
            scale = core_units.Q(scale).magnitude
        except Exception:
            # cellpycore reports strings it cannot parse
            return False
    if not isinstance(scale, numbers.Real) or scale > 0:
        return False
    _module_logger.warning(
        f"{attribute} is {scale} ({source}): {mode} values will be NaN"
    )
    return True


class CellpyCell:
    """Main class for working and storing data.

    This class is the main work-horse for cellpy where methods for
    reading, selecting, and tweaking your data is located. It also contains the
    header definitions, both for the cellpy hdf5 format, and for the various
    cell-tester file-formats that can be read.

    Attributes:
        data: ``cellpy.Data`` object containing the data
        cellpy_units: cellpy.units object
        cellpy_datadir: path to cellpy data directory
        raw_datadir: path to raw data directory
        filestatuschecker: filestatuschecker object
        force_step_table_creation: force step table creation
        ensure_step_table: ensure step table
        limit_loaded_cycles: limit loaded cycles
        profile: profile
        select_minimal: select minimal
        empty: empty
        forced_errors: forced errors
        capacity_modifiers: capacity modifiers
        sep: delimiter to use when reading (when applicable) and exporting files
        cycle_mode: cycle mode
        tester: tester
        cell_name: cell name (session name, defaults to concatenated names of the subtests)
    """

    # TODO: CellpyCell contains many thousand lines of code. It needs to be simplified. Use dependency injection to
    #   separate concerns better!
    def __repr__(self):
        txt = f"<CellpyCell> (id={hex(id(self))})"
        if self.cell_name:
            txt += f" [name={self.cell_name}]"
        return txt

    def _repr_html_(self):
        header = f"""
            <h2>CellpyCell-object</h2>
            <b>id</b>: {hex(id(self))} <br>
            <b>name</b>: {self.cell_name} <br>
            <b>tester</b>: {self.tester} <br>
            <b>cycle_mode</b>: {self.cycle_mode} <br>
            <b>sep</b>: {self.sep} <br>
            <b>cellpy_datadir</b>: {self.cellpy_datadir} <br>
            <b>raw_datadir</b>: {self.raw_datadir} <br>
        """
        all_vars = "<p>"
        all_vars += f"""
            <b>capacity_modifiers</b>: {self.capacity_modifiers} <br>
            <b>empty</b>: {self.empty} <br>
            <b>ensure_step_table</b>: {self.ensure_step_table} <br>
            <b>filestatuschecker</b>: {self.filestatuschecker} <br>
            <b>force_step_table_creation</b>: {self.force_step_table_creation} <br>
            <b>forced_errors</b>: {self.forced_errors} <br>
            <b>limit_loaded_cycles</b>: {self.limit_loaded_cycles} <br>
            <b>profile</b>: {self.profile} <br>
            <b>cellpy_units</b>: {self.cellpy_units} <br>
            <b>select_minimal</b>: {self.select_minimal} <br>
            <b>selected_scans</b>: {self.selected_scans} <br>
        """
        all_vars += "</p>"

        cell_txt = ""

        try:
            data_txt = self.data._repr_html_()
        except NoDataFound:
            cell_txt += "<h3>No data</h3>"
        else:
            cell_txt += "<h3>data</h3>"
            cell_txt += f"<blockquote>{data_txt}</blockquote>"
        return header + all_vars + cell_txt

    def __str__(self):
        txt = "CellpyCell\n"
        txt += "----------\n"
        if self.cell_name:
            txt += f"session name: {self.cell_name}\n"
        if self.tester:
            txt += f"tester: {self.tester}\n"
            try:
                if self.data:
                    txt += "data:\n"
                    for t in str(self.data).split("\n"):
                        txt += "     "
                        txt += t
                        txt += "\n"
                    txt += "\n"
            except NoDataFound:
                txt += "datasets: EMPTY\n"
        else:
            txt += "datasets: EMPTY"
        txt += "\n"
        return txt

    def __bool__(self):
        if self.data:
            return True
        else:
            return False

    def __len__(self):
        if self.data:
            return 1
        else:
            return 0

    def __init__(
        self,
        filenames=None,
        selected_scans=None,
        profile=False,
        filestatuschecker=None,  # "modified"
        tester=None,
        initialize=False,
        cellpy_units=None,
        output_units=None,
        debug=False,
        native_schema=True,
        core=None,
        instrument_factory=None,
    ):
        """
        Args:
            filenames: list of files to load.
            selected_scans:
            profile: experimental feature.
            filestatuschecker: property to compare cellpy and raw-files;
               default read from prms-file.
            tester: instrument used (e.g. "arbin_res") (checks prms-file as
               default).
            initialize: create a dummy (empty) dataset; defaults to False.
            cellpy_units (dict): sent to cellpy.parameters.internal_settings.get_cellpy_units
            output_units (dict): sent to cellpy.parameters.internal_settings.get_default_output_units
            debug (bool): set to True if you want to see debug messages.
            core (CellpyCellCore): injected core seam (DI). When
                given it is used as-is (it owns the ``Data`` object and runs
                the step/summary engine); when None the default is built from
                the ``native_schema`` flag.
            instrument_factory (InstrumentFactory): injected loader registry
                (DI). When None,
                ``register_instrument_readers()`` builds the default factory.
            native_schema (bool): the runtime column schema (native-headers
                flip, Stage 5a). Defaults to True in cellpy 2: frames are kept
                in native cellpy-core column names and the polars engine runs
                directly (no legacy rename sandwich); use ``self.schema`` for
                column names. Set False for the legacy bridge
                (``OldCellpyCellCore``, legacy column names; deprecated in
                2.4 with a ``DeprecationWarning``, deleted in X3, see
                `cellpy.legacy`) — the path for v8
                byte round-trips and ``merge`` until native merge lands (5b).
                ``get_cap`` / exporters / plotting work on a native cell via the
                shim; ``merge`` still requires the legacy path.
        """
        # TODO v 1.1: move to data (allow for multiple testers for same cell)
        if tester is None:
            self.tester = config.instruments.tester
            _module_logger.debug(f"reading instrument from prms: {config.instruments}")
        else:
            self.tester = tester

        self.loader = None  # this will be set in the function set_instrument
        #: Incremental-load position for ``update()`` (#164); derived from
        #: the raw frame when None, so it is never persisted.
        self._load_marker = None
        #: Set by ``update()`` from the loader's ``IncrementalChunk.complete``
        #: flag; ``live.poll(stop_when_complete=True)`` reads it.
        self.source_complete = False
        self.debug = debug
        _module_logger.debug("created CellpyCell instance")

        # cellpy-core seam: the core owns the Data object and runs the per-cycle
        # summary pipeline. Construct it without initializing so that cellpy's own
        # initialize() creates the cellpy ``ds.Data`` it expects (the data
        # property reads/writes ``self.core._data``). Under the ``native_schema``
        # opt-in (#511) the legacy bridge is replaced by the rename-free
        # pandas<->polars adapter. An injected ``core`` (DI) wins over
        # both defaults.
        self.native_schema = bool(native_schema)
        if core is not None:
            self.core = core
        elif self.native_schema:
            from cellpy.readers.native_core import NativeCellpyCellCore

            self.core = NativeCellpyCellCore(initialize=False, debug=debug)
        else:
            from cellpy import legacy

            self.core = legacy.legacy_core(debug=debug)

        self._cell_name = None
        self._schema = None  # lazily wrapped core schema (#558)
        self._initial_cells = None
        self.group = None
        self.last_uploaded_from = None
        self.last_uploaded_at = None
        self.cellpy_file_name = None
        self.cellpy_object_created_at = datetime.datetime.now()

        self.profile = profile

        self.minimum_selection = {}
        self.filestatuschecker = filestatuschecker or config.reader.filestatuschecker
        self.forced_errors = 0

        self.file_names = filenames or []
        if not self._is_listtype(self.file_names):
            self.file_names = [self.file_names]

        self.selected_scans = selected_scans or []
        if not self._is_listtype(self.selected_scans):
            self.selected_scans = [self.selected_scans]

        self.overwrite_able = True  # attribute that prevents saving to the same filename as loaded from if False

        self.capacity_modifiers = ["reset"]

        # single source of the step-type vocabulary (cellpycore #543);
        # was a hand-maintained duplicate of config.STEP_TYPES.
        self.list_of_step_types = list(STEP_TYPES)
        # - options
        self.force_step_table_creation = config.reader.force_step_table_creation
        self.force_all = config.reader.force_all
        self.sep = config.reader.sep
        self._cycle_mode = None
        self._cycle_opening = None
        self.select_minimal = config.reader.select_minimal
        self.limit_loaded_cycles = config.reader.limit_loaded_cycles
        self.limit_data_points = None
        self.ensure_step_table = config.reader.ensure_step_table
        self.ensure_summary_table = config.reader.ensure_summary_table
        self.raw_datadir = internals.OtherPath(config.paths.rawdatadir)
        self.cellpy_datadir = internals.OtherPath(config.paths.cellpydatadir)
        self.auto_dirs = config.reader.auto_dirs  # v2.0

        # - instruments
        # The per-instance ``headers_normal`` / ``headers_summary`` /
        # ``headers_step_table`` attributes were a 2.0 deprecation shim mapping
        # legacy attribute access (``headers_normal.voltage_txt``, ...) to native
        # cellpycore column names. Removed in 2.1 — use ``self.schema`` (the
        # ``CellSchema`` view over ``core.schema``) for column names instead.
        self.instrument_factory = instrument_factory  # injected (#520) or None
        self.register_instrument_readers()
        self.set_instrument()
        # - units used by cellpy
        self.cellpy_units = get_cellpy_units(cellpy_units)
        self.output_units = get_default_output_units(output_units)  # v2.0

        if initialize:
            self.initialize()

    def initialize(self):
        """Initialize the CellpyCell object with empty Data instance."""

        _module_logger.debug("Initializing...")
        self.core._data = ds.Data()

    # the batch utility might be using session name
    @property
    def schema(self):
        """The column names of this cell's frames (the public header API).

        Use this instead of ``headers_normal`` / ``headers_step_table`` /
        ``headers_summary``, which are a deprecation shim as of 2.0 (removed
        in 2.1)::

            c.data.raw[c.schema.raw.potential]
            c.data.steps[c.schema.steps.cycle_num]
            c.data.summary[c.schema.summary.charge_capacity]

        The frames are named as they are on ``c.data``: ``raw``, ``steps``,
        ``summary``. You always spell the column the native way; the value
        tracks the runtime, so on the legacy runtime
        (``native_schema=False``) ``schema.raw.potential`` returns
        ``"voltage"`` — the name that actually indexes that frame. Whatever
        this returns is a valid column key for the matching frame. See
        `cell_schema`.
        """
        if self._schema is None:
            self._schema = CellSchema(self.core.schema, native=self.native_schema)
        return self._schema

    # the cycle and ica collector are using session name
    # improvement suggestion: use data.cell_name instead
    @property
    def cell_name(self):
        """Returns the session name"""

        if not self._cell_name:
            try:
                return self.data.cell_name
            except NoDataFound:
                return None
        else:
            return self._cell_name

    @cell_name.setter
    def cell_name(self, n):
        """sets the session name"""

        self._cell_name = n
        if not self.data.cell_name:
            self.data.cell_name = n

    def _invent_a_cell_name(self, filename=None, override=False):
        if filename is None:
            self.cell_name = "nameless"
            return
        if self.cell_name and not override:
            return
        if isinstance(filename, (list, tuple)):
            names = [internals.OtherPath(n).stem for n in filename]
            names = [
                n.replace(" ", "_").replace("-", "_").replace(".", "_") for n in names
            ]
            names = list(dict.fromkeys(names))  # unique, in file order
            if len(names) == 1:
                self.cell_name = names[0]
            else:
                self.cell_name = "-".join(names)
        else:
            self.cell_name = internals.OtherPath(filename).stem

    @property
    def mass(self):
        """Active-material mass.

        After changing this on a cell that already has a summary, call
        ``refresh_after(("mass",))`` (or full ``make_summary()``) so
        gravimetric summary columns update. See ``SUMMARY_META_DEPENDENCIES``.
        """
        return self.data.mass

    @mass.setter
    def mass(self, m):
        self.data.mass = self._dump_cellpy_unit(m, "mass")

    @property
    def active_mass(self):
        """Active mass (same as ``mass``)."""
        return self.data.mass

    @active_mass.setter
    def active_mass(self, m):
        self.data.mass = self._dump_cellpy_unit(m, "mass")

    @property
    def tot_mass(self):
        """Returns the total mass"""
        return self.data.tot_mass

    @tot_mass.setter
    def tot_mass(self, m):
        self.data.tot_mass = self._dump_cellpy_unit(m, "mass")

    @property
    def active_electrode_area(self):
        """Active electrode area.

        After changing this on a cell that already has a summary, call
        ``refresh_after(("active_electrode_area",))`` so areal summary
        columns update. See ``SUMMARY_META_DEPENDENCIES``.
        """
        return self.data.active_electrode_area

    @active_electrode_area.setter
    def active_electrode_area(self, a):
        self.data.active_electrode_area = self._dump_cellpy_unit(a, "area")

    @property
    def nom_cap(self):
        """Nominal capacity (alias of ``nominal_capacity``)."""
        return self.data.nom_cap

    @nom_cap.setter
    def nom_cap(self, c):
        # "350 mAh/g" says that the capacity is gravimetric; a number says nothing
        specifics = _nom_cap_specifics_from_unit(c)
        if specifics is not None:
            self.nom_cap_specifics = specifics
        self.data.nom_cap = self._dump_cellpy_unit(c, "nominal_capacity")

    @property
    def nominal_capacity(self):
        """Nominal capacity.

        After changing this on a cell that already has a summary, call
        ``refresh_after(("nominal_capacity",))`` so equivalent-cycle / EFC
        columns update. C-rates are not derived from nom_cap — see
        ``SUMMARY_META_DEPENDENCIES``.

        Setting it with a unit (``"350 mAh/g"``, ``"2.5 Ah"``) also sets
        ``nom_cap_specifics`` to match the unit; a plain number keeps it.
        """
        return self.data.nom_cap

    @nominal_capacity.setter
    def nominal_capacity(self, c):
        self.nom_cap = c

    # TODO: move this outside of the class
    def _dump_cellpy_unit(self, value, parameter):
        """Parse for unit, update cellpy_units class, and return magnitude."""
        if isinstance(value, numbers.Number):
            return value
        _module_logger.critical(f"Parsing {parameter} ({value})")

        try:
            c = ds.Q(value)
            c_unit = c.units
            self.cellpy_units[parameter] = f"{c_unit}"
            _module_logger.critical(f"Updated your cellpy_units['{parameter}'] to '{c_unit}'")
            c = c.magnitude
        except ValueError:
            _module_logger.debug(f"Could not parse {value}")
            return
        return c

    @property
    def nom_cap_specifics(self):
        """Returns the nominal capacity specific"""
        return self.data.meta_common.nom_cap_specifics

    @nom_cap_specifics.setter
    def nom_cap_specifics(self, c):
        if c.lower() == "areal":
            self.cellpy_units.nominal_capacity = (
                f"{self.cellpy_units.charge}/{self.cellpy_units.specific_areal}"
            )
        elif c.lower() == "gravimetric":
            self.cellpy_units.nominal_capacity = (
                f"{self.cellpy_units.charge}/{self.cellpy_units.specific_gravimetric}"
            )
        elif c.lower() == "volumetric":
            self.cellpy_units.nominal_capacity = (
                f"{self.cellpy_units.charge}/{self.cellpy_units.specific_volumetric}"
            )
        elif c.lower() == "absolute":
            self.cellpy_units.nominal_capacity = f"{self.cellpy_units.charge}"
        else:
            _module_logger.warning(f"Unknown nominal capacity specific: {c}")
            return
        self.data.meta_common.nom_cap_specifics = c.lower()

    @property
    def raw_units(self):
        """Returns the raw_units dictionary"""

        return self.data.raw_units

    @property
    def raw_limits(self):
        """The resolution limits used for finding step types.

        These are the limits recorded on the data (``data.raw_limits``). If
        there is no data, or its limits were never recorded, they are the
        limits of the instrument that is currently set.
        """
        data = self.core._data
        if data and raw_limits_are_recorded(data):
            return data.raw_limits
        return self._instrument_raw_limits

    @raw_limits.setter
    def raw_limits(self, raw_limits):
        self._instrument_raw_limits = raw_limits
        if self.core._data:
            self._record_raw_limits(self.core._data, raw_limits)

    @property
    def data(self):
        """Returns the DataSet instance"""

        # Data ownership lives in the cellpy-core seam (self.core._data).
        if not self.core._data:
            _module_logger.debug(
                "NoDataFound - might consider defaulting to create one in the future"
            )
            raise NoDataFound
        else:
            return self.core._data

    @data.setter
    def data(self, new_cell):
        """sets the DataSet instance"""

        self.core._data = new_cell

    @property
    def empty(self):
        """Gives True if the CellpyCell object is empty (or non-functional)"""

        return not self._validate_cell()

    @classmethod
    def from_source(cls, source, key=None, *, kind="cell_name", project=None, **kwargs):
        """Load a cell the way an external metadata source describes it (#1107).

        Thin alias for ``cellpy.get(source=source, key=key, kind=kind,
        project=project, **kwargs)``: the record's file pointers are opened
        (``filefinder`` only when it has none) and its metadata applied.

        Examples:
            >>> c = CellpyCell.from_source("batbase", "SAL_010", kind="tag")
        """
        return get(source=source, key=key, kind=kind, project=project, **kwargs)

    # TODO: consider moving splitting etc outside of CellpyCell
    # ------------------- SPLITTING AND DROPPING -------------------
    @classmethod
    def vacant(cls, cell=None):
        """Create a CellpyCell instance.

        Args:
            cell (CellpyCell instance): the attributes from the data will be
                copied to the new CellpyCell instance.

        Returns:
            CellpyCell instance.

        """

        new_cell = cls(initialize=True)
        if cell is not None:
            new_cell.data.meta_common = cell.data.meta_common
            new_cell.data.meta_test_dependent = cell.data.meta_test_dependent
            new_cell.data._extra_tests = dict(cell.data._extra_tests)
            new_cell.data._active_test_id = cell.data._active_test_id
            new_cell.data._provenance = dict(cell.data._provenance)
            new_cell.data.external_links = dict(
                getattr(cell.data, "external_links", None) or {}
            )
            new_cell.data.cycle_opening = getattr(cell.data, "cycle_opening", None)
            new_cell.data.counter_resets = list(getattr(cell.data, "counter_resets", None) or [])

            new_cell.data.raw_data_files = cell.data.raw_data_files
            new_cell.data.raw_data_files_length = cell.data.raw_data_files_length
            new_cell.data.raw_units = cell.data.raw_units
            new_cell.data.raw_limits = cell.data.raw_limits
            new_cell.data.raw_limits_recorded = getattr(cell.data, "raw_limits_recorded", False)

            new_cell.data.loaded_from = cell.data.loaded_from
            new_cell.data._raw_id = cell.data.raw_id
        return new_cell

    # The split/drop-cycle helpers live in cellpy.readers.slicing (issue
    # #519); thin delegates below keep the public API and subclass dispatch.
    def mod_raw_split_cycle(self, data_points: List) -> None:
        """Split cycle(s) into several cycles. See `cellpy.readers.slicing.mod_raw_split_cycle`."""
        return slicing.mod_raw_split_cycle(self, data_points)

    def _mod_raw_split_cycle(self, data_point: int) -> None:
        """See `cellpy.readers.slicing._mod_raw_split_cycle`."""
        return slicing._mod_raw_split_cycle(self, data_point)

    def split(self, cycle=None):
        """Split experiment into two sub-experiments. See `cellpy.readers.slicing.split`."""
        return slicing.split(self, cycle=cycle)

    def drop_from(self, cycle=None):
        """Select first part of experiment up to cycle. See `cellpy.readers.slicing.drop_from`."""
        return slicing.drop_from(self, cycle=cycle)

    def drop_to(self, cycle=None):
        """Select last part of experiment from cycle. See `cellpy.readers.slicing.drop_to`."""
        return slicing.drop_to(self, cycle=cycle)

    def from_cycle(self, cycle: int) -> "CellpyCell":
        """Select experiment from cycle number. See `cellpy.readers.slicing.from_cycle`."""
        return slicing.from_cycle(self, cycle)

    def to_cycle(self, cycle: int) -> "CellpyCell":
        """Select experiment to cycle number. See `cellpy.readers.slicing.to_cycle`."""
        return slicing.to_cycle(self, cycle)

    def drop_edges(self, start: int, end: int) -> "CellpyCell":
        """Select middle part of experiment. See `cellpy.readers.slicing.drop_edges`."""
        return slicing.drop_edges(self, start, end)

    def split_many(self, base_cycles: Optional[Union[int, List[int]]] = None) -> List["CellpyCell"]:
        """Split experiment into several sub-experiments. See `cellpy.readers.slicing.split_many`."""
        return slicing.split_many(self, base_cycles=base_cycles)

    def with_cycles(self, cycles: Union[int, List[int]]) -> "CellpyCell":
        """Select a subset of cycles. See `cellpy.readers.slicing.with_cycles`."""
        return slicing.with_cycles(self, cycles)

    # ------------------- SPLITTING AND DROPPING FINISHED -----------

    # TODO: consider moving splitting etc outside of CellpyCell
    # ----------------- Instrument handling -------------------------
    def __register_external_readers(self):
        _module_logger.debug(
            "Not implemented yet. Should allow registering readers "
            "for example installed as plug-ins."
        )
        self.__external_readers = dict()
        return

    def register_instrument_readers(self):
        """Register instrument readers.

        Wraps the implementation. See `cellpy.readers.slicing.with_cycles`.

        Builds the default factory only when none is set — an injected
        ``instrument_factory`` (DI) is kept as-is. Set
        ``self.instrument_factory = None`` first to force a rebuild.
        """
        if self.instrument_factory is None:
            self.instrument_factory = ds.generate_default_factory()
        # instruments = find_all_instruments()
        # for instrument_id, instrument in instruments.items():
        #     self.instrument_factory.register_builder(instrument_id, instrument)

    def _set_raw_units(self):
        return merge_raw_units(self.loader_class.get_raw_units())

    @staticmethod
    def _record_raw_limits(data, raw_limits):
        data.raw_limits = merge_raw_limits(raw_limits)
        data.raw_limits_recorded = True

    def _restore_raw_limits(self):
        """Look up the limits of a cellpy-file that was saved without them.

        Files from cellpy up to 2.4.0 hold the generic defaults instead of the
        instrument's limits. The instrument is known from the provenance (v9
        files), so its limits can be set again. The limits stay unrecorded if
        the instrument is unknown (HDF5 files), or if its limits are in a
        definition file that may have changed since.
        """
        data = self.data
        if raw_limits_are_recorded(data):
            return
        source_type = (getattr(data, "_provenance", None) or {}).get("source_type")
        if not source_type or source_type in ("custom", "local_instrument"):
            return
        try:
            loader = self.instrument_factory.create(source_type)
            self._record_raw_limits(data, loader.get_raw_limits())
        except Exception as exc:  # e.g. a plugin or a driver that is not installed here
            _module_logger.debug(f"no raw limits for instrument {source_type!r}: {exc}")

    @staticmethod
    def _route_loader_meta_to_boxes(data):
        """Route loader-set orphan attributes into the meta boxes.

        See `cellpy.readers.test_meta.route_loader_meta_to_boxes`.
        """
        test_meta.route_loader_meta_to_boxes(data)

    def _set_instrument(self, instrument, **kwargs):
        self.loader_class = self.instrument_factory.create(instrument, **kwargs)
        self._instrument_raw_limits = self.loader_class.get_raw_limits()
        # ----- create the loader ------------------------
        self.loader = self.loader_class.loader_executor

    def set_instrument(
        self,
        instrument=None,
        model=None,
        instrument_file=None,
        unit_test=False,
        **kwargs,
    ):
        """Set the instrument (i.e. tell cellpy the file-type you use).

        Three different modes of setting instruments are currently supported. You can
        provide the already supported instrument names (see the documentation, e.g. "arbin_res").
        You can use the "custom" loader by providing the path to a yaml-file
        describing the file format. This can be done either by setting instrument to
        "instrument_name::instrument_definition_file_name", or by setting instrument to "custom" and
        provide the definition file name through the instrument_file keyword argument. A last option
        exists where you provide the yaml-file name directly to the instrument parameter. Cellpy
        will then look into your local instrument folder and search for the yaml-file. Some
        instrument types also supports a model key-word.

        Args:
            instrument: (str) in ["arbin_res", "maccor_txt",...]. If
                instrument ends with ".yml" a local instrument file will be used. For example,
                if instrument is "my_instrument.yml", cellpy will look into the local
                instruments folders for a file called "my_instrument.yml" and then
                use LocalTxtLoader to load after registering the instrument. If the instrument
                name contains a '::' separator, the part after the separator will be interpreted
                as 'instrument_file'.
            model: (str) optionally specify if the instrument loader supports handling several models
                (some instruments allow for exporting data in slightly different formats depending on
                the choices made during the export or the model of the instrument, e.g. different number of
                header lines, different encoding).
            instrument_file: (path) instrument definition file,
            unit_test: (bool) set to True if you want to print the settings instead of setting them.
            kwargs (dict): key-word arguments sent to the initializer of the
                loader class

        Note:
            If you are using a local instrument loader, you will have to register it first to the loader factory.

            >>> c = CellpyCell()  # this will automatically register the already implemented loaders
            >>> c.instrument_factory.register_builder(instrument_id, (module_name, path_to_instrument_loader_file))

            It is highly recommended using the module_name as the instrument_id.

        """

        # constants:
        custom_instrument_splitter = "::"
        model_id = "model="
        # consume keyword arguments:
        _override_local_instrument_path = kwargs.pop(
            "_override_local_instrument_path", False
        )

        # parse input (need instrument, instrument_file and model)

        # None, None, [-]
        if instrument is None and instrument_file is None:
            instrument = self.tester

        # "xxx::yyy", None, [-] -> "xxx", "yyy", [-] or "xxx", None, "yyy"
        if not instrument_file:
            instrument, instrument_file_or_model = self._parse_instrument_str(
                instrument, custom_instrument_splitter
            )
            if instrument_file_or_model:
                if instrument_file_or_model.startswith(model_id):
                    model = instrument_file_or_model[len(model_id) :]
                else:
                    instrument_file = instrument_file_or_model

        # "xxx::yyy", "zzz", None -> "xxx", "zzz", "yyy"
        if instrument_file and not model:
            instrument, model = self._parse_instrument_str(
                instrument, custom_instrument_splitter
            )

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
            _module_logger.debug(
                "set_instrument(unit_test=True): instrument=%r instrument_file=%r model=%r kwargs=%r",
                instrument,
                instrument_file,
                model,
                kwargs,
            )
            return instrument, instrument_file, model, kwargs

        self._set_instrument(
            instrument, instrument_file=instrument_file, model=model, **kwargs
        )

    @staticmethod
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

    # ----------------- Instrument handling finished -----------------

    @property
    def cycle_mode(self):
        """The active test's ``cycle_mode`` (scalar).

        After changing this on a cell that already has a summary, call
        ``refresh_after(("cycle_mode",))`` so equivalent-cycle columns that
        pick charge vs discharge capacity stay consistent. See
        ``SUMMARY_META_DEPENDENCIES``.

        For per-test access on multi-test objects, use
        ``self.data.get_cycle_mode(test_id)`` / ``set_cycle_mode`` and the
        ``self.data.tests`` collection.
        """
        try:
            data = self.data
            m = data.meta_test_dependent.cycle_mode
            # cellpy saves this as a list (ready for v2.0),
            # but we want to return a scalar for the moment
            # Temporary fix to make sure that cycle_mode is a scalar:
            if isinstance(m, (tuple, list)):
                return m[0]
            return m
        except NoDataFound:
            return self._cycle_mode

    @cycle_mode.setter
    def cycle_mode(self, cycle_mode):
        # TODO: v2.0 edit this from scalar to list
        from cellpy.config.profiles import normalize_cycle_mode

        # one spelling per mode: "fullcell", "full", "normal", ... -> "full_cell" (#1248)
        cycle_mode = normalize_cycle_mode(cycle_mode)
        _module_logger.debug(f"-> cycle_mode: {cycle_mode}")
        try:
            data = self.data
            data.meta_test_dependent.cycle_mode = cycle_mode
            self._cycle_mode = cycle_mode
        except NoDataFound:
            self._cycle_mode = cycle_mode

    @property
    def cycle_opening(self) -> Optional[str]:
        """The step direction that opens a cycle: ``None``, ``"charge"`` or ``"discharge"``.

        ``None`` (the default) keeps the tester's cycle counter. ``"charge"`` /
        ``"discharge"`` makes `make_step_table` renumber the cycles (cellpy-core
        ``renumber_cycles``) so that every cycle opens with that direction, for
        example ``"charge"`` for a full cell whose test starts with a discharge
        (#359). A leading run of the other direction stays cycle 1 on its own.
        Independent of `cycle_mode`, which only sets the coulombic-efficiency
        convention.

        Takes effect on the next ``make_step_table`` + ``make_summary``
        (``cellpy.get(..., cycle_opening=...)`` does both). Renumbering rewrites
        the cycle numbers and cycle-cumulative capacities in ``raw``; going back
        to ``None`` needs a reload from the raw file. Stored in v9 cellpy-files.
        One value per cell: on a merged multi-test cell it applies to every test.
        """
        try:
            return getattr(self.data, "cycle_opening", None)
        except NoDataFound:
            return self._cycle_opening

    @cycle_opening.setter
    def cycle_opening(self, opening):
        if opening is not None:
            try:
                opening = StepDirection(str(opening).strip().lower()).value
            except ValueError:
                raise ValueError(
                    f"cycle_opening must be None, 'charge' or 'discharge' (got {opening!r})"
                ) from None
        try:
            self.data.cycle_opening = opening
        except NoDataFound:
            pass
        self._cycle_opening = opening

    def _guard_mixed_cycle_modes(self):
        """Refuse engine compute when tests present carry different cycle_modes.

        The engine applies one global charge/discharge convention; running it
        on a merged object mixing e.g. anode and cathode tests would silently
        apply the wrong convention to some tests (per-test engine
        polarity is future work).
        """
        try:
            modes = test_meta.cycle_modes_in_data(self.data)
        except NoDataFound:
            return
        if len(modes) > 1:
            raise MixedCycleModesError(
                f"tests in this object carry different cycle_modes {sorted(modes)} "
                f"(test_ids: {self.data.tests.test_ids}); the engine applies one "
                "global convention, so computing steps/summary would be wrong for "
                "some tests. Per-test engine polarity is tracked in #507/#510."
            )

    # TODO: this probably does not need to be here
    def set_raw_datadir(self, directory=None):
        """Set the directory containing the raw data files.

        Used for setting directory for looking for raw files from the tester.
        A valid directory name is required.

        Args:
            directory (str): path to the raw-data directory

        Examples:
            >>> d = CellpyCell()
            >>> directory = "MyData/cycler-data"
            >>> d.set_raw_datadir(directory)

        """

        if directory is None:
            _module_logger.info("No directory name given")
            return
        if not os.path.isdir(directory):
            _module_logger.info(directory)
            _module_logger.info("Directory does not exist")
            return
        self.raw_datadir = directory

    # TODO: this probably does not need to be here
    def set_cellpy_datadir(self, directory=None):
        """Set the directory containing the cellpy files.

        Used for setting directory for looking for ``.cellpy`` files.
        A valid directory name is required.

        Args:
            directory (str): path to the cellpy-file directory

        Examples:
            >>> d = CellpyCell()
            >>> directory = "MyData/cellpy-files"
            >>> d.set_cellpy_datadir(directory)

        """

        if directory is None:
            _module_logger.info("No directory name given")
            return
        if not os.path.isdir(directory):
            _module_logger.info("Directory does not exist")
            return
        self.cellpy_datadir = directory

    # TODO: this could be moved outside to either utility functions or to a new class:
    # ----------------- File checking -------------------------
    def check_file_ids(self, rawfiles, cellpyfile, detailed=False):
        """Check the stats for the files (raw-data and cellpy file).

        This method checks if the cellpy file and the raw files have the same
        timestamps etc. to find out if we need to bother to load the raw files.

        if detailed is set to True, the method returns dict
        containing True or False for each individual raw-file. If not, it returns
        False if the raw files are newer than the cellpy file (i.e. update is needed), else True.

        Args:
            cellpyfile (str): filename of the cellpy file.
            rawfiles (list of str): name(s) of raw-data file(s).
            detailed (bool): return a dict containing True or False for each individual raw-file.

        Returns:
            Bool or dict

        """

        txt = f"Checking file ids - using '{self.filestatuschecker}'"
        _module_logger.info(txt)

        ids_cellpy_file = self._check_cellpy_file(cellpyfile)

        _module_logger.debug(f"cellpyfile ids: {ids_cellpy_file}")

        if not ids_cellpy_file:
            # logging.debug("hdf5 file does not exist - needs updating")
            return False

        ids_raw = self._check_raw(rawfiles)

        if detailed:
            similar = self._parse_ids(ids_raw, ids_cellpy_file)
            return similar

        else:
            similar = self._compare_ids(ids_raw, ids_cellpy_file)
            if not similar:
                # logging.debug("hdf5 file needs updating")
                return False
            else:
                # logging.debug("hdf5 file is updated")
                return True

    def _check_raw(self, file_names, abort_on_missing=False):
        """Select a subset of cycles from the experiment (CellpyCell object).

        This method should only be used for quick selection of cycles (e.g. for plotting).

        Args:
            cycles (int or iterable of ints): cycle number(s) to keep.

        Returns:
            A new CellpyCell object containing only the selected cycles.

        Examples:
            ```python
            first_three = c.with_cycles([1, 2, 3])
            ```
        """

        strip_file_names = True
        check_on = self.filestatuschecker
        if not self._is_listtype(file_names):
            file_names = [file_names]

        ids = dict()
        for f in file_names:
            _module_logger.debug(f"checking raw file {f}")
            fid = ds.FileID(f)
            # logging.debug(fid)
            if fid.name is None:
                warnings.warn(f"file does not exist: {f}")
                if abort_on_missing:
                    sys.exit(-1)
            else:
                if strip_file_names:
                    name = f.name
                else:
                    name = f
                if check_on == "size":
                    ids[name] = int(fid.size)
                elif check_on == "modified":
                    ids[name] = int(fid.last_modified)
                else:
                    ids[name] = int(fid.last_modified)
        return ids

    def _check_HDFStore_available(self):
        try:
            _ = externals.pandas.HDFStore
        except Exception as e:
            _module_logger.warning("Could not use HDFStore (%s)", e)
            return False
        return True

    def _check_cellpy_file(self, filename: "OtherPath"):  # noqa: F821  # pyright: ignore[reportUndefinedVariable]
        """Get the file-ids for the cellpy_file."""

        if not isinstance(filename, internals.OtherPath):
            _module_logger.debug("filename must be an OtherPath object")
            filename = internals.OtherPath(filename)

        use_full_filename_path = False
        check_on = self.filestatuschecker
        _module_logger.debug("checking cellpy-file")
        _module_logger.debug(filename)
        if not filename.is_file():
            _module_logger.debug("cellpy-file does not exist")
            return None

        fid_result = cellpy_file_fids.read_fid_table(filename)
        if fid_result is None:
            return None

        raw_data_files, _raw_data_files_length = fid_result
        txt = "contains %i raw files" % (len(raw_data_files))
        _module_logger.debug(txt)
        ids = dict()
        for fid in raw_data_files:
            full_name = fid.full_name
            name = fid.name
            size = fid.size
            mod = fid.last_modified
            _module_logger.debug(f"fileID information for: {full_name}")
            _module_logger.debug(f"   modified: {mod}")
            _module_logger.debug(f"   size: {size}")

            if use_full_filename_path:
                name = full_name

            if check_on == "size":
                ids[name] = int(fid.size)
            elif check_on == "modified":
                ids[name] = int(fid.last_modified)
            else:
                ids[name] = int(fid.last_modified)
        return ids

    @staticmethod
    def _compare_ids(ids_raw, ids_cellpy_file):
        similar = True
        l_res = len(ids_raw)
        l_cellpy = len(ids_cellpy_file)
        if l_res == l_cellpy and l_cellpy > 0:
            for name, value in list(ids_raw.items()):
                try:
                    c_value = ids_cellpy_file[name]
                except KeyError:
                    _module_logger.debug("KeyError when comparing raw and cellpy file.")
                    _module_logger.debug(
                        "Could be due to upper case vs. lower case confusion."
                    )
                    similar = False
                else:
                    if c_value != value:
                        similar = False
        else:
            similar = False

        return similar

    @staticmethod
    def _parse_ids(ids_raw, ids_cellpy_file):
        similar = dict()
        for name in ids_raw:
            v_cellpy = ids_cellpy_file.get(name, None)
            v_raw = ids_raw[name]
            similar[name] = False
            if v_raw is not None:
                if v_raw == v_cellpy:
                    similar[name] = True
        return similar

    # ----------------- File checking end --------------------

    # TODO: this could be moved outside to either utility functions or to a new class:
    def from_raw(
        self,
        file_names=None,
        pre_processor_hook=None,
        post_processor_hook=None,
        is_a_file=True,
        refuse_copying=False,
        **kwargs,
    ):
        """Load a raw data-file.

        Args:
            file_names (list of raw-file names): uses CellpyCell.file_names if
                None. If the list contains more than one file name, then the
                runs will be merged together. Remark! the order of the files in
                the list is important.
            pre_processor_hook (callable): function that will be applied to the data within the loader.
            post_processor_hook (callable): function that will be applied to the
                cellpy.Dataset object after initial loading.
            is_a_file (bool): set this to False if it is a not a file-like object.
            refuse_copying (bool): if set to True, the raw-file will not be copied before loading.

        Transferred Parameters:
            recalc (bool): used by merging. Set to false if you don't want cellpy to automatically shift cycle number
                and time (e.g. add last cycle number from previous file to the cycle numbers
                in the next file).
            bad_steps (list of tuples): used by ``ArbinLoader``. (c, s) tuples of steps s (in cycle c)
                to skip loading.
            data_points (tuple of ints): used by ``ArbinLoader``. Load only data from data_point[0] to
                data_point[1] (use None for infinite). NOT IMPLEMENTED YET.

        """
        if file_names:
            self.file_names = file_names

        if not isinstance(self.file_names, (list, tuple)):
            self.file_names = [file_names]

        # file_type = self.tester
        instrument = kwargs.pop("instrument", None)
        instrument_file = kwargs.pop("instrument_file", None)
        if instrument_file:
            _module_logger.info("Setting custom instrument")
            _module_logger.info(f"-> {instrument}")
            _module_logger.info(f"-> instrument file: {instrument_file}")
            self.set_instrument(instrument="custom", instrument_file=instrument_file)
        elif instrument:
            _module_logger.info("Setting custom instrument")
            _module_logger.info(f"-> {instrument}")
            self.set_instrument(instrument)

        raw_file_loader = self.loader
        try:
            self.tester = self.loader_class.instrument_name
        except AttributeError:
            _module_logger.debug("could not set instrument name")

        max_raw_files_to_merge = config.reader.max_raw_files_to_merge
        if len(self.file_names) > max_raw_files_to_merge:
            _module_logger.debug("ERROR? Too many files to merge")
            raise ValueError(
                f"Too many raw files to merge in memory ({len(self.file_names)}; max allowed is"
                f" {max_raw_files_to_merge}, see config.reader.max_raw_files_to_merge). For many"
                f" files, write a .cellpy file with cellpy.readers.streaming.build_cellpy_file"
                f" instead (bounded memory, no file limit)"
            )

        _module_logger.debug("start iterating through file(s)")
        recalc = kwargs.pop("recalc", True)

        from cellpy.readers.instruments.binding import ContractLoaderBinding

        ported = isinstance(self.loader_class, ContractLoaderBinding)
        if ported and not self.native_schema:
            # A ported loader (Stage 6 P2) has one path; translate its native
            # frames for the legacy schema afterwards.
            from cellpycore.config import default_schema

            from cellpy import legacy

            self._from_raw_native(
                pre_processor_hook=pre_processor_hook,
                post_processor_hook=post_processor_hook,
                is_a_file=is_a_file,
                refuse_copying=refuse_copying,
                recalc=recalc,
                **kwargs,
            )
            legacy.to_legacy(self.data)
            # Native-only raw columns have no legacy name; the legacy loaders
            # never produced them, so drop them for the legacy schema.
            native_only = [
                c
                for c in (default_schema().raw.epoch_time_utc, default_schema().raw.mask)
                if c in self.data.raw.columns
            ]
            if native_only:
                self.data.raw = self.data.raw.drop(columns=native_only)
            return self
        if ported or (self.native_schema and getattr(config.reader, "use_harmonized_raw", True)):
            # Stage 6 P1 (#1366): every raw file, single or multi-file, goes
            # through the loader contract and arrives in native names.
            return self._from_raw_native(
                pre_processor_hook=pre_processor_hook,
                post_processor_hook=post_processor_hook,
                is_a_file=is_a_file,
                refuse_copying=refuse_copying,
                recalc=recalc,
                **kwargs,
            )

        # Legacy path: native_schema=False (v1.x frames, until the sunset) or
        # the emergency off-switch config.reader.use_harmonized_raw = False.
        if self.loader_class is not None:
            self.loader_class._harmonized_prefetch_ok = False
        # Collect the (offset) raw frames and concat once after the loop: a
        # concat per file re-copies the growing frame (O(N^2) for N files).
        data = None
        raw_frames = []
        last_data_point = last_cycle = None
        for file_name in self.file_names:
            _module_logger.debug("loading raw file:")
            _module_logger.debug(f"{file_name}")
            if is_a_file:
                file_name = internals.OtherPath(file_name)
                # A remote raw file is about to be copied (or opened) by the
                # loader, and that step raises if it is missing - so skip the
                # extra pre-copy STAT, which pays an SSH handshake per cell
                # (#901). Local paths are cheap to check and give a clearer
                # error than the loader would.
                if not file_name.is_external and not file_name.is_file():
                    raise NoDataFound(f"Could not find the file {file_name}")

            new_data = raw_file_loader(
                file_name,
                pre_processor_hook=pre_processor_hook,
                refuse_copying=refuse_copying,
                **kwargs,
            )  # list of tests

            if new_data is None:
                raise EmptyRawFile(
                    f"Could not read {file_name}. Loader returned None. Aborting."
                )
            if not new_data.has_data:
                raise EmptyRawFile(f"Could not read any data from {file_name}. Aborting.")

            if post_processor_hook is not None:
                # REMARK! this needs to be changed if we stop returning the datasets in a list
                # (i.e. if we chose to remove option for having more than one test pr instance)
                new_data = post_processor_hook(new_data)

            # pre-boundary: frames still carry legacy names here.
            if data is None:
                _module_logger.debug("getting data from first file")
                data = new_data
            else:
                _module_logger.debug("continuing reading files...")
                if recalc:
                    _shift_continuation_raw(
                        new_data.raw,
                        last_data_point=last_data_point,
                        last_cycle=last_cycle,
                        diff_time=self._continuation_time_shift(
                            data.meta_common.start_datetime,
                            new_data.meta_common.start_datetime,
                        ),
                        data_point_col=headers_normal.data_point_txt,
                        cycle_col=headers_normal.cycle_index_txt,
                        test_time_col=headers_normal.test_time_txt,
                    )
                if not isinstance(data.loaded_from, (list, tuple)):
                    data.loaded_from = [data.loaded_from]
                data.loaded_from.append(new_data.loaded_from)
                data.raw_data_files.extend(new_data.raw_data_files)
                data.raw_data_files_length.extend(new_data.raw_data_files_length)
            raw_frames.append(new_data.raw)
            last_data_point = _max_or(new_data.raw, headers_normal.data_point_txt, last_data_point)
            last_cycle = _max_or(new_data.raw, headers_normal.cycle_index_txt, last_cycle)

        if len(raw_frames) > 1:
            data.raw = externals.pandas.concat(raw_frames, ignore_index=True)
        del raw_frames
        _module_logger.debug("finished loading the raw-files")

        if not config.reader.sorted_data:
            _module_logger.debug("sorting data")
            data = self._sort_data(data)

        data.raw_units = self._set_raw_units()
        self._record_raw_limits(data, self._instrument_raw_limits)

        # issue #508 (V2-05/06): finalize per-test metadata on the loaded object.
        # - route loader-parsed orphan attributes into the meta boxes
        # - stamp the compact test_id grouping key onto raw (0 for a single,
        #   unmerged test; tester-assigned ids remain as provenance in
        #   meta_test_dependent.test_ID) - must run after the loader's own
        #   intra-file merging (e.g. arbin_res) and the continuation folds
        # - record load provenance for the derived TestMeta record
        self._route_loader_meta_to_boxes(data)
        # pre-boundary (frames still legacy until to_native below); use the
        # legacy header singleton.
        data.raw[headers_normal.test_id_txt] = data.active_test_id
        data._provenance = {
            "uuid": str(uuid.uuid4()),
            "source_kind": "db" if self.tester in DB_READER_INSTRUMENTS else "file",
            "source_type": self.tester,
            "source_uri": str(data.loaded_from),
            "raw_file_names": [f.name for f in data.raw_data_files],
            "loaded_datetime": datetime.datetime.now().isoformat(),
        }

        self.data = data
        if self.native_schema:
            from cellpy.readers.cellpy_file import translate as cellpy_file_translate

            cellpy_file_translate.to_native(self.data)
        self._invent_a_cell_name(self.file_names)  # TODO (v1.0.0): fix me
        self.last_uploaded_from = "raw"
        self.last_uploaded_at = datetime.datetime.now()
        return self

    def _from_raw_native(
        self,
        *,
        pre_processor_hook=None,
        post_processor_hook=None,
        is_a_file=True,
        refuse_copying=False,
        recalc=True,
        **kwargs,
    ):
        """`from_raw` through the loader contract (Stage 6 P1, #1366).

        Each file is read by `legacy_adapter.read_legacy` with the loader that
        `set_instrument` configured: the raw frame is ``harmonize(parse())`` in
        native names, and the legacy ``loader()`` shell supplies the
        ``FileID``, the vendor summary and the metadata boxes. Continuation
        files are offset on native names and concatenated (columns a file
        lacks become nulls), so one file and several files give the same raw
        dialect.
        """
        from cellpy.readers.cellpy_file import translate as cellpy_file_translate
        from cellpycore.config import default_schema

        # Native names, whatever core is injected: harmonize always emits them.
        s = default_schema().raw
        data = None
        raw_frames = []
        last_data_point = last_cycle = None
        for file_name in self.file_names:
            _module_logger.debug(f"loading raw file: {file_name}")
            if is_a_file:
                file_name = internals.OtherPath(file_name)
                # Remote files: skip the pre-copy STAT (an SSH handshake per
                # cell, #901); the loader raises if the file is missing.
                if not file_name.is_external and not file_name.is_file():
                    raise NoDataFound(f"Could not find the file {file_name}")

            tests = self._read_raw_tests(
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
                        _shift_continuation_raw(
                            raw,
                            last_data_point=last_data_point,
                            last_cycle=last_cycle,
                            diff_time=self._continuation_time_shift(
                                data.meta_common.start_datetime,
                                new_data.meta_common.start_datetime,
                            ),
                            data_point_col=s.datapoint_num,
                            cycle_col=s.cycle_num,
                            test_time_col=s.test_time,
                        )
                    if position == 0:  # a new file, not another test in the same one
                        if not isinstance(data.loaded_from, (list, tuple)):
                            data.loaded_from = [data.loaded_from]
                        data.loaded_from.append(new_data.loaded_from)
                        data.raw_data_files.extend(new_data.raw_data_files)
                        data.raw_data_files_length.extend(new_data.raw_data_files_length)
                    else:
                        data.raw_data_files_length[-1] += len(raw)
                raw_frames.append(raw)
                last_data_point = _max_or(raw, s.datapoint_num, last_data_point)
                last_cycle = _max_or(raw, s.cycle_num, last_cycle)

        if len(raw_frames) > 1:
            raw = externals.pandas.concat(raw_frames, ignore_index=True)
        else:
            raw = raw_frames[0]
        del raw_frames
        if not config.reader.sorted_data and s.datapoint_num in raw.columns:
            raw = raw.sort_values(s.datapoint_num).reset_index(drop=True)

        data.raw_units = self._set_raw_units()
        self._record_raw_limits(data, self._instrument_raw_limits)
        # Route loader-parsed attributes into the meta boxes and stamp the
        # compact test_id grouping key (0 for a single, unmerged test).
        self._route_loader_meta_to_boxes(data)
        raw[cellpy_file_translate._TEST_ID] = data.active_test_id
        data.raw = raw
        data._provenance = {
            "uuid": str(uuid.uuid4()),
            "source_kind": "db" if self.tester in DB_READER_INSTRUMENTS else "file",
            "source_type": self.tester,
            "source_uri": str(data.loaded_from),
            "raw_file_names": [f.name for f in data.raw_data_files],
            "loaded_datetime": datetime.datetime.now().isoformat(),
        }
        # The vendor summary / steps tables from the shell are still in
        # legacy names.
        if getattr(data, "steps", None) is not None and len(data.steps.columns):
            steps = cellpy_file_translate.steps_to_native(data.steps)
            if cellpy_file_translate._TEST_ID not in steps.columns:
                steps = steps.assign(**{cellpy_file_translate._TEST_ID: 0})
            data.steps = steps
        if getattr(data, "summary", None) is not None and len(data.summary.columns):
            summary = cellpy_file_translate.summary_to_native(data.summary)
            if cellpy_file_translate._TEST_ID not in summary.columns:
                summary = summary.assign(**{cellpy_file_translate._TEST_ID: 0})
            data.summary = summary

        self.data = data
        _module_logger.debug(f"raw read through the loader contract ({len(raw.columns)} columns)")
        self._invent_a_cell_name(self.file_names)  # TODO (v1.0.0): fix me
        self.last_uploaded_from = "raw"
        self.last_uploaded_at = datetime.datetime.now()
        return self

    def _read_raw_tests(self, file_name, *, refuse_copying=False, pre_processor_hook=None, **kwargs) -> list:
        """Read one raw file through the loader contract (Stage 6, #1366/#1371).

        The one place `from_raw` and `append_raw` read a raw file, so both
        give the same raw dialect. A ported loader (`ContractLoaderBinding`)
        gives one result per test in the file; a legacy loader goes through
        `legacy_adapter.read_legacy` (one test).

        Returns:
            list of ``(LoaderResult, Data)`` pairs, in the loader's order.
        """
        from cellpy.readers.instruments.binding import ContractLoaderBinding
        from cellpy.readers.instruments.harmonize import ResetGranularityWarning
        from cellpy.readers.instruments.legacy_adapter import read_legacy
        from cellpy.readers.thread_warnings import capture

        # Vendor parse warnings stay silent, as before, but a rebase or a
        # suspicious reset declaration must reach the user (#989, #1290).
        with capture(record=True) as caught:
            if isinstance(self.loader_class, ContractLoaderBinding):
                results, shells = self.loader_class.read(
                    file_name,
                    refuse_copying=refuse_copying,
                    pre_processor_hook=pre_processor_hook,
                    **kwargs,
                )
                tests = list(zip(results, shells))
            else:
                tests = [
                    read_legacy(
                        self.loader_class,
                        file_name,
                        refuse_copying=refuse_copying,
                        pre_processor_hook=pre_processor_hook,
                        wrap_errors=False,
                        **kwargs,
                    )
                ]
        for item in caught:
            if issubclass(item.category, ResetGranularityWarning):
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

    def _try_harmonized_raw_frame(self, *, refuse_copying=False, source=None, **parse_kwargs):
        """Phase C: try ``harmonize(parse())`` for single-file raw.

        Returns a native pandas raw frame on success, or ``None`` to signal
        the caller should keep the ``loader()+to_native`` path. Skips when the
        flip is off, the load is multi-file, or parse/declarations/harmonize
        fail. Emergency off-switch: ``config.reader.use_harmonized_raw = False``.

        Intended to run **before** ``loader()`` so instruments that cache their
        parse result can reuse it when building the Data shell (one vendor read).
        The caller stamps ``test_id`` after the loader assigns ``active_test_id``.

        ``parse_kwargs`` are forwarded to ``loader.parse`` (e.g. ``bad_steps``,
        ``data_points``) so the harmonized frame matches the filtered load.
        ``refuse_copying`` is set on the loader instance (not passed as a parse
        kwarg, which not every loader accepts) so ``parse`` does not copy a
        local file the caller asked to read in place (#902).

        ``source`` reads that one file instead of ``self.file_names``.
        """
        if not getattr(config.reader, "use_harmonized_raw", True):
            return None
        if source is None:
            if not self.file_names or len(self.file_names) != 1:
                return None
            source = self.file_names[0]
        loader = self.loader_class
        if loader is None or not hasattr(loader, "parse"):
            return None

        try:
            from cellpy.readers.instruments.harmonize import ResetGranularityWarning, harmonize

            from cellpy.readers.thread_warnings import capture

            with capture(record=True) as caught:
                if refuse_copying:
                    loader.refuse_copying = True
                vendor = loader.parse(source, **parse_kwargs)
                declarations = loader.declarations()
                native = harmonize(vendor, declarations, strict=False)
                del vendor
        except Exception as exc:  # noqa: BLE001 — any failure -> legacy fallback
            _module_logger.info(
                f"harmonized raw unavailable for {source} ({exc}); "
                f"keeping the legacy loader()+to_native frame"
            )
            return None

        # Other warnings from the vendor parse stay silent, but a rebase or a
        # suspicious reset declaration must reach the user (#989, #1290).
        for item in caught:
            if issubclass(item.category, ResetGranularityWarning):
                warnings.warn(item.message, stacklevel=2)
        return native.to_pandas()

    def _maybe_use_harmonized_raw(self, **parse_kwargs):
        """Backward-compatible alias for `_try_harmonized_raw_frame`.

        Kept so older call sites / tests that monkeypatch this name still work.
        Prefer ``_try_harmonized_raw_frame`` for new code.
        """
        frame = self._try_harmonized_raw_frame(**parse_kwargs)
        if frame is not None:
            from cellpy.readers.cellpy_file.translate import _TEST_ID

            frame = frame.copy()
            frame[_TEST_ID] = self.data.active_test_id
            self.data.raw = frame

    def _validate_cell(self, level=0):
        _module_logger.debug("validating test")
        # simple validation for finding empty datasets - should be expanded to
        # find not-complete datasets, datasets with missing parameters etc
        v = True
        if level == 0:
            try:
                _ = self.data
                return True
            except NoDataFound:
                return False
        return v

    def _partial_load(self, **kwargs):
        """Load only a selected part of the cellpy file."""
        raise NotImplementedError

    def _link(self, **kwargs):
        """Create a link to a cellpy file.

        If the file is very big, it is sometimes better to work with the data
        out of memory (i.e. on disk). A CellpyCell object with a linked file
        will in most cases work as a normal object. However, some methods
        might be disabled. And it will be slower.

        Note:
            2020.02.08 - maybe this functionality is not needed and can be replaced
                by using dask or similar?
        """
        raise NotImplementedError

    # TODO: this could be moved outside to either utility functions or to a new class:
    # -------------------- cellpy file handling -------------------------
    def load(
        self,
        cellpy_file,
        parent_level=None,
        return_cls=True,
        accept_old=False,
        selector=None,
        load_raw=True,
        **kwargs,
    ):
        """Loads a cellpy file.

        A v9 file restores ``self.cellpy_units`` from the ``cellpy_units``
        object in ``meta.json``. HDF5 files do not store that object, so the
        units already on the cell stay as they are.

        Args:
            cellpy_file (OtherPath, str): Full path to the cellpy file.
            parent_level (str, optional): Parent level. Warning! Deprecating this soon!
            return_cls (bool): Return the class.
            accept_old (bool): Accept loading pre-v8 cellpy-file versions.
                Default is ``False`` (2.0 freeze): pre-v8 raises
                ``WrongFileVersion`` naming ``cellpy convert`` on 1.x. Pass
                ``True`` only as an escape (tests / advanced use). Prefer
                rewriting with ``cellpy convert`` instead.
            selector (dict): Experimental feature - select specific ranges of data.
            load_raw (bool): ``False`` reads only steps, summary and metadata
                from a v9 file (``data.raw`` has the columns but no rows), so a
                large cell opens in bounded memory. Methods that need raw rows
                will not work; ``save`` copies the raw member from this file.

        Returns:
            cellpy.CellpyCell class if return_cls is True
        """

        # This is what happens:
        # 1) (this is not implemented yet, using only hdf5) chose what file format to load from
        # 2) in reader (currently only _load_hdf5): check version and select sub-reader.
        # 3) in sub-reader: read data
        # 4) in this method: add data to CellpyCell object (i.e. self)
        for kwarg in kwargs:
            _module_logger.debug(f"received (still) un-supported keyword argument {kwarg=}")

        _module_logger.debug("loading cellpy-file:")
        _module_logger.debug(cellpy_file)
        _module_logger.debug(f"{type(cellpy_file)=}")
        cellpy_file = internals.OtherPath(cellpy_file)
        _module_logger.debug(f"using pickle protocol {PICKLE_PROTOCOL}")
        result = cellpy_file_read.load(
            cellpy_file,
            accept_old=accept_old,
            selector=selector,
            parent_level=parent_level,
            load_raw=load_raw,
        )
        data = result.data
        limits = result
        _module_logger.debug("cellpy-file loaded")

        if data:
            self.data = data
            if self.native_schema:
                # #511 opt-in: cellpy-file readers emit legacy names; translate
                # once at the I/O boundary.
                from cellpy.readers.cellpy_file import (
                    translate as cellpy_file_translate,
                )

                cellpy_file_translate.to_native(self.data)
            self._restore_raw_limits()
            self.limit_loaded_cycles = limits.limit_loaded_cycles
            self.limit_data_points = limits.limit_data_points
            # cellpy_units lives on the cell. v9 meta.json has the mapping;
            # HDF5 and an empty mapping leave the units already on this cell.
            stored_units = result.cellpy_units
            if stored_units:
                self.cellpy_units.update(stored_units)

        else:
            # raise LoadError
            _module_logger.warning("Could not load")
            _module_logger.warning(str(cellpy_file))

        self._invent_a_cell_name(cellpy_file)
        self.last_uploaded_from = cellpy_file
        self.cellpy_file_name = cellpy_file
        self.last_uploaded_at = datetime.datetime.now()

        if return_cls:
            return self

    def save(
        self,
        filename,
        force=False,
        overwrite=None,
        extension="cellpy",
        ensure_step_table=None,
        ensure_summary_table=None,
        cellpy_file_format=None,
    ):
        """Save the data structure to cellpy-format.

        Default on-disk format is **v9** (zip-of-parquet + ``meta.json``,
        ``.cellpy``). Pass ``cellpy_file_format="hdf5"`` / ``"v8"`` or a
        ``.h5`` / ``.hdf5`` path to write the legacy HDF5 layout.

        The write is atomic: a staged file next to the destination replaces it
        only once complete, so an interrupted save leaves an existing file
        intact instead of truncating it (#845).

        Args:
            filename: (str or pathlib.Path) the name you want to give the file
            force: (bool) save a file even if the summary is not made yet
                (not recommended)
            overwrite: (bool) save the new version of the file even if old one
                exists.
            extension: (str) filename extension when ``filename`` has no suffix
                (default ``cellpy``).
            ensure_step_table: (bool) make step-table if missing.
            ensure_summary_table: (bool) make summary-table if missing.
            cellpy_file_format: (str | None) ``"v9"`` / ``"cellpy"`` (default),
                or ``"hdf5"`` / ``"v8"`` for the legacy HDF5 writer. When
                omitted, inferred from the path suffix (``.h5``/``.hdf5`` →
                hdf5, otherwise v9).

        Returns:
            None

        Examples:
            ```python
            c.save("my_cell.cellpy")
            c = cellpy.get("my_cell.cellpy")   # load it again
            ```
        """
        from cellpy.readers.cellpy_file import v9 as cellpy_file_v9

        _module_logger.debug(f"Trying to save cellpy-file to {filename}")
        _module_logger.info(f" -> {filename}")

        # some checks to find out what you want
        if overwrite is None:
            overwrite = self.overwrite_able

        if ensure_step_table is None:
            ensure_step_table = self.ensure_step_table

        if ensure_summary_table is None:
            ensure_summary_table = self.ensure_summary_table

        my_data = self.data
        summary_made = my_data.has_summary
        if not summary_made and not force and not ensure_summary_table:
            _module_logger.info("File not saved!")
            _module_logger.info("You should not save datasets without making a summary first!")
            _module_logger.info("If you really want to do it, use save with force=True")
            return

        step_table_made = my_data.has_steps
        if not step_table_made and not force and not ensure_step_table:
            _module_logger.info(
                "File not saved!"
                "You should not save datasets without making a step-table first!"
            )
            _module_logger.info("If you really want to do it, use save with force=True")
            return

        outfile_all = internals.OtherPath(filename)
        if outfile_all.is_external:
            raise ValueError(
                "Saving to a remote path is not supported. "
                "Provide a local path (or save locally and upload separately)."
            )
        if not outfile_all.suffix:
            _module_logger.debug("No suffix given - adding one")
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
            _module_logger.warning(
                f"Unknown cellpy_file_format={cellpy_file_format!r}; using v9"
            )
            fmt = "v9"

        if outfile_all.is_file() and not overwrite:
            _module_logger.critical("File exists - did not save")
            _module_logger.info(outfile_all)
            return

        if ensure_step_table:
            _module_logger.debug("ensure_step_table is on")
            if not my_data.has_steps:
                _module_logger.debug("save: creating step table")
                self.make_step_table()

        if ensure_summary_table:
            _module_logger.debug("ensure_summary_table is on")
            if not my_data.has_summary:
                _module_logger.debug("save: creating summary table")
                self.make_summary()

        _module_logger.debug(f"trying to save to file: {outfile_all} (format={fmt})")
        # The writers stage into a temp file and replace the destination only on
        # success, so a failure here leaves any existing file untouched (#845).
        if fmt == "hdf5" and getattr(my_data, "_raw_source", None) and not my_data.has_data:
            raise ValueError("a cell loaded with load_raw=False can only be saved as v9 .cellpy")
        try:
            if fmt == "hdf5":
                data_to_write = my_data
                if self.native_schema:
                    # the legacy HDF5 (v8) writer expects legacy column names;
                    # translate a shallow copy back to legacy (to_legacy replaces
                    # frames, so self.data stays native).
                    import copy as _copy

                    from cellpy import legacy

                    data_to_write = legacy.to_legacy(_copy.copy(my_data))
                cellpy_file_write.save(data_to_write, outfile_all)
                _module_logger.debug(" all -> hdf5 OK")
            else:
                units = None
                try:
                    units = self.cellpy_units.to_frame()["value"].to_dict()
                except Exception:
                    _module_logger.debug(
                        "could not serialize cellpy_units for v9 meta", exc_info=True
                    )
                cellpy_file_v9.save(my_data, outfile_all, cellpy_units=units)
                _module_logger.debug(" all -> v9 .cellpy OK")
        except PermissionError as e:
            _module_logger.critical(f"Could not write to {outfile_all} - old file kept")
            _module_logger.info(e)
            return

    # TODO @jepe: move this to its own module (e.g. as a cellpy-exporters?):
    @staticmethod
    def _convert2fid_table(cell):
        return cellpy_file_fids.convert2fid_table(cell)

    # TODO @jepe: move this to its own module (e.g. as a cellpy-loader in instruments?):
    @staticmethod
    def _convert2fid_list(tbl):
        return cellpy_file_fids.convert2fid_list(tbl)

    # -------------------- cellpy file handling end ----------------------

    # -------------------- incremental refresh (#164) --------------------

    def update(self, force=False, reapply_counter_resets=None, **loader_kwargs):
        """Refresh this cell from its raw source(s) if they have grown.

        The headline live/incremental feature (Epic L, cellpy 2.2). Works on a
        cell loaded from raw and on a cell loaded from a cellpy-file (the
        raw-file ids stored there name the source).

        Flow:

        1. Change detection on the recorded raw files (size and mtime, as in
           ``check_file_ids``). Unchanged and not ``force`` → no-op. A cell
           that came from a metadata-source record whose `FileRef` carries
           ``size`` / ``mtime`` (`external_links[...].file_refs`) is compared
           against those first and the remote ``stat`` is skipped when they
           match what was loaded (#1124); a differing or missing value falls
           back to the stat.
        2. Single source whose loader implements ``SupportsIncrementalLoad``
           (arbin_res, arbin_sql, neware_txt, maccor_txt): read only the rows
           since the load marker and append them through core
           ``update_core_data`` (overlap trimmed, affected steps rebuilt,
           summary refreshed). The marker is derived from the loaded raw when
           this cell has none yet, so a cellpy-file round trip needs no extra
           state.
        3. Otherwise, or when the incremental path rejects the chunk (for
           example the head held a single cycle), or when `cycle_opening` is
           set (new rows carry the tester's counter): full reload of every raw
           file, then step table and summary. Cell and test metadata (mass,
           nominal capacity, area, cycle mode, voltage limits, cycle opening,
           name, uuid), `external_links` and the raw limits are kept.
        4. Counter resets stored on the cell (`reset_counters_at`, #1297) are
           re-applied to the cycles that were read again, so a cut cycle that
           keeps growing stays cut. Re-reading restores the tester's values,
           so without this the cut would be lost.

        A refreshed cell always gets a step table and a summary, also when it
        was loaded with ``auto_summary=False`` and had none. The columns of
        `add_soc`, `add_energy_columns` and `add_step_ir` are remade if the
        summary has them, with the options they were added with (#1433). A
        cellpy-file does not store those options, so a reopened cell gets the
        default ones, with a warning.

        Args:
            force: refresh even when the file stats did not change.
            reapply_counter_resets: re-apply stored counter resets to the
                re-read cycles. ``None`` (default) uses
                ``config.reader.reapply_counter_resets`` (default True).
                ``False`` drops the cuts of those cycles from
                ``c.data.counter_resets`` and warns.
            **loader_kwargs: forwarded to ``set_instrument`` when the loader has
                to be (re)created from the stored provenance, e.g.
                ``model="UIO"`` for a neware export.

        Returns:
            bool: ``True`` when the frames changed, ``False`` for a no-op.

        Raises:
            NoDataFound: if the cell has no recorded raw source.

        Examples:
            ```python
            c = cellpy.get("running_test.csv", instrument="neware_txt")
            ...  # the tester keeps writing
            if c.update():
                print(c.data.summary.tail(1))
            ```
        """
        data = self.data
        fids = [f for f in (data.raw_data_files or []) if f is not None]
        if not fids:
            raise NoDataFound("cannot update: no raw source recorded on this cell")

        if not force and not self._raw_sources_changed(fids):
            _module_logger.info("update: raw source(s) unchanged")
            return False

        self._ensure_loader_for_update(**loader_kwargs)

        from cellpy.readers.instruments.contract import SupportsIncrementalLoad

        if reapply_counter_resets is None:
            reapply_counter_resets = getattr(config.reader, "reapply_counter_resets", True)
        loader = self.loader_class
        from cellpy.readers.instruments.binding import ContractLoaderBinding

        if isinstance(loader, ContractLoaderBinding):
            # Protocol checks look at the class, not at the binding's
            # delegated attributes: ask the ported loader itself.
            loader = loader.loader
        # New rows carry the tester's cycle counter, so a renumbered cell reloads.
        can_go_incremental = (
            len(fids) == 1
            and self.native_schema
            and self.cycle_opening is None
            and getattr(config.reader, "use_harmonized_raw", True)
            and isinstance(loader, SupportsIncrementalLoad)
        )
        if can_go_incremental:
            try:
                return self._update_incremental(fids[0], loader, reapply_counter_resets)
            except (ValueError, LoaderError) as exc:
                _module_logger.info(f"update: incremental path declined ({exc}); reloading")
        return self._update_full_reload(fids, reapply_counter_resets, **loader_kwargs)

    def _raw_sources_changed(self, fids) -> bool:
        """True if any recorded raw file differs from disk in size or mtime.

        Sources without file stats (databases, missing files) count as changed
        so the caller still tries to refresh them. A file whose metadata-source
        record (`external_links[*].file_refs`, #1124) carries the same size /
        mtime as the load is taken as unchanged without touching the disk.
        """
        for fid in fids:
            if getattr(fid, "is_db", False) or not fid.full_name:
                return True
            hint = self._source_file_hint(fid)
            if hint is not None and _source_hint_matches_loaded(hint[1], fid):
                _module_logger.debug(f"update: {fid.name} unchanged per {hint[0]!r} record; stat skipped")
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

    def _source_file_hint(self, fid):
        """``(source_name, FileRef)`` recorded for this raw file, or None.

        Matches on the URI (as given, then as ``OtherPath.full_path``); when
        no URI matches, a single ref sharing the file name is accepted.
        """
        links = getattr(self.data, "external_links", None) or {}
        by_name = []
        for source_name, link in links.items():
            for ref in getattr(link, "file_refs", ()) or ():
                if _uri_is_path(ref.uri, fid.full_name):
                    return source_name, ref
                if fid.name and _uri_basename(ref.uri) == fid.name:
                    by_name.append((source_name, ref))
        if len(by_name) == 1:
            return by_name[0]
        return None

    @staticmethod
    def _ref_points_at(ref, full_names) -> bool:
        if any(_uri_is_path(ref.uri, name) for name in full_names):
            return True
        base = _uri_basename(ref.uri)
        return any(_uri_basename(name) == base for name in full_names)

    def _ensure_loader_for_update(self, **loader_kwargs):
        """Recreate the loader from stored provenance when the tester changed.

        A cell loaded from a cellpy-file carries the default instrument, not
        the one that read the raw file; ``_provenance['source_type']``
        remembers it.
        """
        provenance = getattr(self.data, "_provenance", None) or {}
        source_type = provenance.get("source_type")
        if loader_kwargs or (source_type and source_type != self.tester):
            instrument = source_type or self.tester
            _module_logger.debug(f"update: setting instrument {instrument} ({loader_kwargs})")
            self.set_instrument(instrument=instrument, **loader_kwargs)
            self.tester = instrument

    def _marker_from_raw(self):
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

        raw = self.data.raw
        frame = raw if isinstance(raw, pl.DataFrame) else pl.from_pandas(raw)
        if frame.height == 0:
            return None
        cycle_column = self.schema.raw.cycle_num
        start_row = last_cycle_start(frame, cycle_column)
        datapoint_column = self.schema.raw.datapoint_num
        datapoint = int(frame.get_column(datapoint_column)[start_row])
        return LoadMarker(last_source_datapoint_num=datapoint - 1, row_count=start_row)

    def _update_incremental(self, fid, loader, reapply_counter_resets=True) -> bool:
        import polars as pl

        marker = getattr(self, "_load_marker", None) or self._marker_from_raw()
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
            self._accept_chunk(chunk, fid)
            return False

        test_id_column = self.schema.raw.test_id
        new_raw = chunk.new_raw.with_columns(pl.lit(int(self.data.active_test_id)).alias(test_id_column))
        new_raw = _align_dtypes(new_raw, self.data.raw)
        reread = self._reread_counter_resets(new_raw)
        find_ir = self._summary_has_ir()
        if not self.data.has_steps:
            # Loaded with auto_summary=False: core joins the new step rows to
            # existing ones, so make those first (#1443).
            self.make_step_table()
        self._update_from_raw_rows(new_raw, find_ir=find_ir)
        self._restore_counter_resets(reread, reapply_counter_resets, find_ir=find_ir)
        self._accept_chunk(chunk, fid)
        _module_logger.info(f"update: appended {chunk.new_raw.height} raw rows (incremental)")
        return True

    def _accept_chunk(self, chunk, fid):
        """Record that the cell now holds every row up to ``chunk.marker``.

        Call this only when the rows are in the cell: the next ``update()``
        reads from the marker, so a marker set too early skips raw rows.
        """
        self._load_marker = chunk.marker
        self.source_complete = bool(getattr(chunk, "complete", False))
        self._refresh_fid(fid)

    def _update_from_raw_rows(self, new_raw, find_ir=True, **core_kwargs):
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

        data = self.data
        has_step_ir = self._has_step_ir()
        extras = summary_extras.optional_summary_columns(self)
        # Core joins its own new step rows to these, so they need core's columns.
        core_data = copy.copy(data)
        core_data.steps = _drop_step_ir(data.steps)
        factor = core_units.calculate_current_conversion_factor(
            data.raw_units["current"], to_units=self.cellpy_units
        )
        nom_cap_abs = self._resolve_nom_cap_abs(data)
        out = self.core.update_core_data(
            core_data,
            new_raw,
            nom_cap_abs=nom_cap_abs,
            current_conversion_factor=factor,
            find_ir=find_ir,
            raw_limits=self.raw_limits,
            **core_kwargs,
        )
        # ``update_core_data`` returns a bare cellpycore ``Data``; copy the
        # frames back so cellpy's metadata-bearing ``Data`` stays the owner.
        data.raw = _frame_to_pandas(out.raw)
        data.steps = _frame_to_pandas(out.steps)
        data.summary = _add_summary_extras(_frame_to_pandas(out.summary), self.core.schema)
        self._refresh_scaled_summary_columns()
        if has_step_ir:
            self.add_step_ir()
        summary_extras.remake_optional_summary_columns(self, extras)
        return self

    def _has_step_ir(self) -> bool:
        """True if the step table has the opt-in `add_step_ir` columns."""
        from cellpy.utils.step_ir import STEP_IR_START

        return STEP_IR_START in getattr(self.data.steps, "columns", ())

    def _summary_has_ir(self) -> bool:
        summary = getattr(self.data, "summary", None)
        if summary is None or getattr(summary, "empty", True):
            return True
        return self.schema.summary.ir_charge in summary.columns

    def _refresh_fid(self, fid):
        """Re-stat the raw source and record the new tail on its `FileID`."""
        if not getattr(fid, "is_db", False) and fid.full_name:
            current = ds.FileID(fid.full_name)
            if current.name is not None:
                fid.size = current.size
                fid.last_modified = current.last_modified
                fid.last_accessed = current.last_accessed
                fid.last_info_changed = current.last_info_changed
        raw = self.data.raw
        datapoint_column = self.schema.raw.datapoint_num
        if datapoint_column in raw.columns and len(raw):
            fid.last_data_point = int(raw[datapoint_column].max())
        if self.data.raw_data_files_length:
            self.data.raw_data_files_length[-1] = len(raw)

    def _reread_counter_resets(self, new_raw) -> list:
        """Stored counter resets whose cycle the incremental chunk reads again.

        The chunk starts at the first row of the last cycle, so those cycles
        come back with the tester's values. A chunk that starts inside a cut
        cycle would mix cut and uncut rows; that raises ``ValueError`` so
        ``update()`` takes the full-reload path instead.
        """
        records = list(getattr(self.data, "counter_resets", None) or [])
        if not records:
            return []
        import polars as pl

        rc = self.schema.raw
        chunk = new_raw if isinstance(new_raw, pl.DataFrame) else pl.from_pandas(new_raw)
        first_new = chunk.group_by([rc.test_id, rc.cycle_num]).agg(pl.col(rc.datapoint_num).min())
        first_new = {(int(t), int(c)): int(d) for t, c, d in first_new.iter_rows()}
        raw = self.data.raw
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

    def _restore_counter_resets(self, reread, reapply, find_ir=True):
        """Re-apply (or drop, with a warning) cuts of cycles that were read again."""
        if not reread:
            return
        from cellpy.utils.counter_resets import CounterCut, reset_counters_frame

        data = self.data
        data.counter_resets = [r for r in data.counter_resets if r not in reread]
        if not reapply:
            warnings.warn(
                "update(): re-read cycles lost their counter resets (reapply_counter_resets=False); "
                f"dropped {reread!r}",
                UserWarning,
                stacklevel=4,
            )
            return
        has_step_ir = self._has_step_ir()
        extras = summary_extras.optional_summary_columns(self)
        cuts = [CounterCut.from_record(record) for record in reread]
        data.raw, report = reset_counters_frame(data.raw, cuts)
        data.counter_resets += [cut.to_record() for cut in cuts]
        _module_logger.info(f"update: re-applied {len(cuts)} counter reset(s) to re-read cycles")
        self.make_step_table()
        self.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
        summary_extras.remake_optional_summary_columns(self, extras)

    def _update_full_reload(self, fids, reapply_counter_resets=True, **loader_kwargs) -> bool:
        sources = [f.name if getattr(f, "is_db", False) else f.full_name for f in fids]
        old = self.data
        keep_meta = copy.deepcopy(old.meta_common)
        keep_test_meta = {k: v for k, v in vars(old.meta_test_dependent).items() if v is not None}
        keep_links = dict(getattr(old, "external_links", None) or {})
        keep_uuid = (getattr(old, "_provenance", None) or {}).get("uuid")
        keep_cycle_mode = self.cycle_mode
        keep_cycle_opening = self.cycle_opening
        # Unrecorded limits are placeholders; the instrument's are better.
        keep_raw_limits = dict(old.raw_limits) if raw_limits_are_recorded(old) else None
        dropped_counter_resets = list(getattr(old, "counter_resets", None) or [])
        keep_name = self.cell_name  # a reopened cell has its name on the data only
        find_ir = self._summary_has_ir()
        has_step_ir = self._has_step_ir()
        extras = summary_extras.optional_summary_columns(self)
        is_a_file = self.tester not in DB_READER_INSTRUMENTS

        self.from_raw(file_names=sources, is_a_file=is_a_file)
        self.data.meta_common = keep_meta
        for name, value in keep_test_meta.items():
            setattr(self.data.meta_test_dependent, name, value)
        self.data.external_links = keep_links
        if keep_uuid:
            self.data._provenance["uuid"] = keep_uuid
        if keep_raw_limits is not None:
            # from_raw recorded the instrument's limits; the user may have set others (#1446)
            self._record_raw_limits(self.data, keep_raw_limits)
        if keep_cycle_mode is not None:
            self.cycle_mode = keep_cycle_mode
        self.cycle_opening = keep_cycle_opening
        if keep_name is not None:
            self._cell_name = keep_name
        self.make_step_table()
        self.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
        summary_extras.remake_optional_summary_columns(self, extras)
        self._restore_counter_resets(dropped_counter_resets, reapply_counter_resets, find_ir=find_ir)
        self._load_marker = None
        _module_logger.info("update: full reload")
        return True

    def append_raw(self, file_names, **loader_kwargs) -> list:
        """Append new raw file(s) to this cell as a continuation of its test.

        Only the new files are read; the raw files already in the cell are
        not reloaded. Each new file is offset like a multi-file
        ``cellpy.get([f1, f2, ...])`` (data points and cycles continue, test
        time is shifted by the start-time difference), and the step table and
        summary are refreshed from the first new row through core
        ``update_core_data``. A cell built from ``[f1, ..., fN]`` and
        appended with ``fN+1`` therefore matches ``cellpy.get([f1, ..., fN+1])``.
        Works on a cell loaded from a cellpy-file; call ``save()`` afterwards
        to persist (v9 writes are atomic). With `cycle_opening` set, the step
        table and summary are rebuilt from the whole raw instead, so the new
        rows are renumbered too.

        Args:
            file_names: a raw file or a list of them, in order. Files already
                recorded on this cell (same name, size and mtime) are skipped,
                so the full, growing file list can be passed every time.
                ``config.reader.max_raw_files_to_merge`` caps the *new* files
                per call, not the cell's total; for more, use
                ``cellpy.readers.streaming.append_to_cellpy_file``.
            **loader_kwargs: forwarded to ``set_instrument`` when the loader
                has to be recreated from the stored provenance (e.g.
                ``model="UIO"``), as in `update`.

        Returns:
            list: names of the appended files (empty if all were recorded).

        Raises:
            ValueError: if a recorded file changed on disk (rebuild the cell,
                or use `update` when it is the last file and still growing),
                if the cell is not in the native schema, or if there are more new
                files than ``config.reader.max_raw_files_to_merge``.

        Examples:
            ```python
            c = cellpy.get("cell.cellpy")
            if c.append_raw(sorted(raw_dir.glob("Test*.csv"))):
                c.save("cell.cellpy")
            ```
        """
        if isinstance(file_names, (str, os.PathLike)):
            file_names = [file_names]
        if not self.native_schema:
            raise ValueError("append_raw needs a native-schema cell (the cellpy 2 default)")
        if getattr(self.data, "_raw_source", None) and not self.data.has_data:
            raise ValueError(
                "this cell was loaded with load_raw=False; use "
                "cellpy.readers.streaming.append_to_cellpy_file to append to its file"
            )
        new_files = [f for f in file_names if not self._raw_file_recorded(f)]
        if not new_files:
            _module_logger.info("append_raw: every file is already part of this cell")
            return []
        if len(new_files) > config.reader.max_raw_files_to_merge:
            raise ValueError(
                f"Too many new raw files to append in memory in one call ({len(new_files)}; max allowed is"
                f" {config.reader.max_raw_files_to_merge}, see config.reader.max_raw_files_to_merge)."
                f" For many files, append to the .cellpy file with"
                f" cellpy.readers.streaming.append_to_cellpy_file instead (bounded memory, no file limit)"
            )

        self._ensure_loader_for_update(**loader_kwargs)
        find_ir = self._summary_has_ir()
        appended = []
        for file_name in new_files:
            file_name = internals.OtherPath(file_name)
            self._append_raw_file(file_name, find_ir=find_ir)
            appended.append(file_name.name)
        if self.cycle_opening is not None:
            # The appended rows carry the tester's counter: renumber the whole raw.
            has_step_ir = self._has_step_ir()
            extras = summary_extras.optional_summary_columns(self)
            self.make_step_table()
            self.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
            summary_extras.remake_optional_summary_columns(self, extras)
        return appended

    def _append_raw_file(self, file_name, find_ir=True, fold=None, **parse_kwargs) -> dict:
        """`append_raw` for one file (the loader is already set up).

        ``parse_kwargs`` go to the loader (``chunked=`` for a chunked
        ``pec_csv`` read, whose rows ``fold`` takes in place of
        `_fold_continuation_raw`). Returns the offsets applied to the file's
        rows, as ``_shift_continuation_raw`` keywords.
        """
        file_name = internals.OtherPath(file_name)
        if not file_name.is_external and not file_name.is_file():
            raise NoDataFound(f"Could not find the file {file_name}")
        new_raw, new_data, shift = self._continuation_raw(file_name, **parse_kwargs)
        if fold is None:
            self._fold_continuation_raw(new_raw, find_ir=find_ir)
        else:
            fold(new_raw)
        data = self.data
        if not isinstance(data.loaded_from, (list, tuple)):
            data.loaded_from = [data.loaded_from]
        data.loaded_from.append(new_data.loaded_from)
        data.raw_data_files.extend(new_data.raw_data_files)
        data.raw_data_files_length.extend(new_data.raw_data_files_length)
        _module_logger.info(f"append_raw: appended {len(new_raw)} raw rows from {file_name.name}")

        provenance = getattr(self.data, "_provenance", None)
        if provenance is not None:
            provenance["raw_file_names"] = [f.name for f in self.data.raw_data_files if f is not None]
        self._load_marker = None
        return shift

    def _raw_file_recorded(self, file_name) -> bool:
        """True if ``file_name`` is one of this cell's raw files, unchanged on disk.

        Matched by file name; a match whose size or mtime differs raises when it
        has the same full path (the file changed) and is treated as a different
        file otherwise (same name in another folder).
        """
        path = internals.OtherPath(file_name)
        current = ds.FileID(path)
        for fid in self.data.raw_data_files or []:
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

    def _continuation_raw(self, file_name, **parse_kwargs):
        """Read one raw file and offset it to continue this cell's raw (native names).

        The file is read like any `from_raw` file (`_read_raw_tests`, #1371),
        so appended rows have the same raw dialect as a multi-file
        ``cellpy.get``. Several tests in the file are joined like
        continuation files. With the emergency off-switch
        ``config.reader.use_harmonized_raw = False`` a legacy loader's frame is
        translated to native names instead. ``parse_kwargs`` go to the loader.

        Returns:
            ``(raw, loader_data, shift)``; ``shift`` holds the
            ``_shift_continuation_raw`` keywords used for the file's first test.
        """
        from cellpy.readers.cellpy_file import translate
        from cellpy.readers.instruments.binding import ContractLoaderBinding

        data = self.data
        s = self.schema.raw
        if not getattr(config.reader, "use_harmonized_raw", True) and not isinstance(
            self.loader_class, ContractLoaderBinding
        ):
            if self.loader_class is not None:
                self.loader_class._harmonized_prefetch_ok = False
            new_data = self.loader(file_name, **parse_kwargs)
            if new_data is None or not new_data.has_data:
                raise EmptyRawFile(f"Could not read any data from {file_name}. Aborting.")
            tests = [(None, new_data)]
        else:
            tests = self._read_raw_tests(file_name, **parse_kwargs)

        first_data = tests[0][1]
        last_data_point = _max_or(data.raw, s.datapoint_num, None)
        last_cycle = _max_or(data.raw, s.cycle_num, None)
        frames = []
        first_shift = None
        for result, new_data in tests:
            raw = translate.raw_to_native(new_data.raw) if result is None else result.raw.to_pandas()
            shift = dict(
                last_data_point=last_data_point,
                last_cycle=last_cycle,
                diff_time=self._continuation_time_shift(
                    data.meta_common.start_datetime, new_data.meta_common.start_datetime
                ),
                data_point_col=s.datapoint_num,
                cycle_col=s.cycle_num,
                test_time_col=s.test_time,
            )
            _shift_continuation_raw(raw, **shift)
            if first_shift is None:
                first_shift = shift
            else:
                first_data.raw_data_files_length[-1] += len(raw)
            last_data_point = _max_or(raw, s.datapoint_num, last_data_point)
            last_cycle = _max_or(raw, s.cycle_num, last_cycle)
            frames.append(raw)
        raw = frames[0] if len(frames) == 1 else externals.pandas.concat(frames, ignore_index=True)
        raw[s.test_id] = data.active_test_id
        return self._union_raw_columns(raw, file_name.name), first_data, first_shift

    def _union_raw_columns(self, new_raw, source: str):
        """``new_raw`` with the cell's raw columns, in the cell's order (#1319).

        Files of one cell need not have the same columns: a PEC export has a
        column for each variable of its test program (``<name> [VarN] (<unit>)``),
        and the program can change between exports. A column only the cell
        has is added to ``new_raw`` as nulls, and a column only ``new_raw``
        has is added to the cell's raw as nulls (at the end), as
        ``pd.concat`` does for a multi-file ``cellpy.get``.
        """
        raw = self.data.raw
        added = [column for column in new_raw.columns if column not in raw.columns]
        missing = [column for column in raw.columns if column not in new_raw.columns]
        for column in added:
            raw[column] = _null_column(raw.index, new_raw[column].dtype)
        for column in missing:
            new_raw[column] = _null_column(new_raw.index, raw[column].dtype)
        if added or missing:
            _module_logger.info(f"{source}: new raw columns {added}; raw columns not in this file {missing} (left empty)")
        return new_raw[list(raw.columns)]

    def _widen_raw_for(self, new_raw):
        """Widen the raw columns that ``new_raw`` needs wider (int -> float, as pd.concat would)."""
        data = self.data
        for column in new_raw.columns:
            if new_raw[column].dtype != data.raw[column].dtype:
                common = externals.pandas.concat([data.raw[column].head(1), new_raw[column].head(1)]).dtype
                if common != data.raw[column].dtype:
                    data.raw[column] = data.raw[column].astype(common)

    def _fold_continuation_raw(self, new_raw, find_ir=True):
        """Append continuation rows and refresh steps / summary from them."""
        import polars as pl

        data = self.data
        # Widen first, so the cast to the base dtypes below never truncates.
        self._widen_raw_for(new_raw)
        has_summary = data.has_steps and data.summary is not None and not data.summary.empty
        if not has_summary:
            data.raw = externals.pandas.concat([data.raw, new_raw], ignore_index=True)
            return
        summary_columns = list(data.summary.columns)
        chunk = _align_dtypes(pl.from_pandas(new_raw), data.raw)
        self._update_from_raw_rows(chunk, find_ir=find_ir, partition_col=self.schema.raw.datapoint_num)
        if set(data.summary.columns) == set(summary_columns):
            data.summary = data.summary[summary_columns]

    def _summarize_step_stats(self, earlier_steps, state, find_ir=True):
        """Set the steps to ``earlier_steps`` plus those of ``state``, and remake the summary.

        ``earlier_steps`` None: the cell has no steps yet (only those of ``state``).

        ``state`` is a cellpycore step state (``cellpycore.step_stats``): the
        statistics of steps whose raw rows are not in memory. The summary
        reads the last raw row of each step only, so ``data.raw`` needs no
        other rows (see ``cellpy.readers.streaming``).
        """
        import polars as pl
        from cellpycore import summarizers

        data = self.data
        schema = self.core.schema
        steps = summarizers.finish_step_stats(state, schema=schema, raw_limits=self.raw_limits)
        # One cycle after the other, as when files are folded one by one (a
        # file's test time need not continue the time of the file before it).
        steps = steps.sort(schema.step.cycle_num, maintain_order=True)
        # ``earlier_steps`` None: the cell has no steps yet; make them as make_step_table does
        if earlier_steps is None or schema.step.c_rate in earlier_steps.columns:
            steps = steps.with_columns(summarizers._step_c_rate_expr(schema.step, self._resolve_nom_cap_abs(data)))
        has_step_ir = self._has_step_ir()
        if earlier_steps is not None and len(earlier_steps):
            steps = pl.concat([pl.from_pandas(_drop_step_ir(earlier_steps)), steps], how="vertical_relaxed")
        summary_columns = None if data.summary is None else list(data.summary.columns)
        extras = summary_extras.optional_summary_columns(self)
        data.steps = steps.to_pandas()
        self.make_summary(find_ir=find_ir, calculate_ir=has_step_ir)
        summary_extras.remake_optional_summary_columns(self, extras)
        if summary_columns is not None and set(data.summary.columns) == set(summary_columns):
            data.summary = data.summary[summary_columns]

    # -------------------- incremental refresh end -----------------------

    # -------------------- external metadata sources (#784) ---------------

    @property
    def external_links(self) -> dict:
        """Back-links to external metadata sources, keyed by source name.

        Each value is an ``ExternalLink`` (``external_id``, ``source_uri``,
        ``fetched_at``, ``fields`` supplied). Empty until `fetch_meta` has
        applied a record; survives ``save()`` / load of v9 cellpy-files.
        """
        return dict(getattr(self.data, "external_links", None) or {})

    def fetch_meta(
        self,
        source: str,
        key: Optional[str] = None,
        *,
        kind: str = "cell_name",
        project: Optional[str] = None,
        apply: bool = True,
        strict: bool = False,
        **extra,
    ) -> tuple:
        """Pull cell/test metadata from an external source and apply it.

        Read-only towards the source. The record is merged the way a batch
        journal row would be — above what the instrument file wrote, below
        anything you set explicitly afterwards — and a back-link is kept in
        `external_links` so the fetch is reproducible.

        Args:
            source: registered source name (``"batbase"``); see
                ``cellpy.readers.metadata_sources.names()``.
            key: lookup value; defaults to this cell's ``cell_name``.
            kind: what ``key`` is (``"cell_name"``, ``"tag"``, ``"serial"``,
                ``"external_id"``, ...). Sources document what they accept.
            project: optional project scope.
            apply: write the first record's fields onto this cell. With
                ``False`` the records are only returned.
            strict: raise when the source is unknown or unreachable instead
                of returning ``()`` (an auth failure raises either way).
            **extra: source-specific filters.

        Returns:
            The matching ``MetaRecord`` tuple — possibly empty, in which case
            nothing was changed.

        Examples:
            >>> c = cellpy.get("cell_042.res")
            >>> c.fetch_meta("batbase", kind="tag", key="SAL_010")
            >>> c.data.meta_common.mass
        """
        from cellpy.readers.metadata_sources import MetaQuery, fetch_meta

        if key is None:
            key = self.cell_name
        query = MetaQuery(key=key, kind=kind, project=project, extra=extra)
        records = fetch_meta(source, query, strict=strict)
        if not records:
            _module_logger.info(f"fetch_meta: {source!r} had nothing for {query.describe()}")
            return records
        if apply:
            if len(records) > 1:
                _module_logger.warning(
                    f"fetch_meta: {source!r} returned {len(records)} records for "
                    f"{query.describe()}; applying the first "
                    f"(external_id={records[0].external_id!r})"
                )
            self._apply_meta_record(records[0])
        return records

    def _apply_meta_record(self, record, files=()) -> tuple:
        """Write one ``MetaRecord`` onto the legacy meta boxes and link it.

        ``files`` are the URIs cellpy opened because the record pointed at
        them (#1107); they are kept on the `ExternalLink`. Returns the
        applied field names.
        """
        from cellpycore.metadata.models import CellMeta, TestMeta

        from cellpy.readers.meta_resolver import resolve_cell_meta, resolve_test_meta

        cell_record, cell_res = resolve_cell_meta(CellMeta(), external=record)
        test_record, test_res = resolve_test_meta(TestMeta(), external=record)
        test_record.cell = cell_record
        test_record.test_id = self.data.active_test_id
        # ``test_meta`` here is the helper module imported at the top.
        test_meta.apply_test_meta_to_legacy(
            test_record, self.data.meta_common, self.data.meta_test_dependent
        )
        applied = tuple(
            sorted(
                set(cell_res.fields_from_origin(record.source_name))
                | set(test_res.fields_from_origin(record.source_name))
            )
        )
        if "cell_name" in applied and test_record.cell_name:
            self._cell_name = test_record.cell_name
        link = record.link(files=files)
        from dataclasses import replace

        if not files:
            # A re-fetch on a loaded cell: keep only the refs that point at
            # the raw files this cell was read from, so they can serve as
            # ``update()`` hints (#1124) without claiming files we never opened.
            loaded = {str(f.full_name) for f in (self.data.raw_data_files or []) if f is not None and f.full_name}
            if loaded:
                link = replace(link, file_refs=tuple(ref for ref in link.file_refs if self._ref_points_at(ref, loaded)))
        link = replace(link, fields=applied)
        if not hasattr(self.data, "external_links") or self.data.external_links is None:
            self.data.external_links = {}
        self.data.external_links[record.source_name] = link
        _module_logger.info(
            f"fetch_meta: applied {len(applied)} field(s) from {record.source_name!r} "
            f"(external_id={record.external_id!r}): {', '.join(applied) or '-'}"
        )
        return applied

    def merge(self, cells, mode="campaign", renumber_cycles=True, **kwargs):
        """Merge other cells/datasets into this one.

        Two distinct semantics:

        - ``mode="campaign"`` (default): the sources are *different tests*
          (possibly different cells or programs). Each source keeps its
          identity via a distinct compact ``test_id`` stamped on the raw
          frame (this **overwrites** tester-assigned ids such as Arbin's
          ``Test_ID`` — those remain as provenance in
          ``meta_test_dependent.test_ID``), and its metadata becomes a
          record in ``self.data.tests``. Cycle numbers are renumbered to be
          globally unique by default (see ``renumber_cycles``); data points
          are offset; ``test_time`` /
          ``date_time`` are *not* shifted (independent timelines). Sources
          are never mutated. Mixing different ``cycle_mode`` values is
          allowed here, but computing steps/summary on the merged object
          then raises ``MixedCycleModesError``.
        - ``mode="continuation"``: the sources are the *same physical test*
          resumed across files — the classic fold, numerically identical to
          ``from_raw([file1, file2])`` (cycles, data points and test time
          are renumbered into one continuous run; source metadata is
          dropped). Extra ``**kwargs`` (e.g. ``recalc``) are forwarded.

        Args:
            cells: a CellpyCell or Data instance, or a sequence of them.
            mode (str): "campaign" (default) or "continuation".
            renumber_cycles (bool): campaign mode only. If True (default),
                cycle numbers are renumbered to be globally unique. If False
                (needs cellpycore >= 0.2.2), sources keep their original
                cycle numbers: the identifying key becomes
                ``(test_id, cycle)`` and cycle numbers repeat across tests —
                cycle-keyed consumers (``get_cap(cycle=...)``, ``split`` /
                ``with_cycles``, exporters) then operate on the union of the
                matching cycles. Data points are always offset to stay
                globally unique.
            **kwargs: forwarded to the continuation fold.

        Returns:
            self (chainable), with ``self.data`` holding the merged object.
        """
        from cellpy.readers import merger

        if cells is None:
            raise TypeError(
                "merge() requires the cells/datasets to merge into this one "
                "(a CellpyCell/Data or a sequence of them)"
            )
        if isinstance(cells, (CellpyCell, ds.Data)):
            cells = [cells]
        datas = [c.data if isinstance(c, CellpyCell) else c for c in cells]

        # Native-headers flip Stage 5b: the merge machinery (_append /
        # campaign_fold) is written against legacy column names, so on a native
        # cell we round-trip through legacy — translate this object and copies of
        # the participants to legacy (keeping test_id on every frame so the
        # merge's id assignments survive), merge, then translate back to native.
        # Copies keep the source cells' native frames intact.
        if self.native_schema:
            import copy as _copy

            from cellpy import legacy
            from cellpy.readers.cellpy_file import translate as _merge_translate

            legacy.to_legacy(self.data, injected_test_id=False)
            legacy_datas = []
            for other in datas:
                other_copy = _copy.copy(other)
                legacy.to_legacy(other_copy, injected_test_id=False)
                legacy_datas.append(other_copy)
            datas = legacy_datas

        if mode == "continuation":
            _module_logger.info("Merging (continuation)")
            for other in datas:
                self.data = self._append(self.data, other, **kwargs)
                for raw_data_file, file_size in zip(
                    other.raw_data_files,
                    other.raw_data_files_length,
                ):
                    self.data.raw_data_files.append(raw_data_file)
                    self.data.raw_data_files_length.append(file_size)
            if self.native_schema:
                _merge_translate.to_native(self.data)
            return self

        if mode != "campaign":
            raise ValueError(f"unknown merge mode: {mode!r}")

        _module_logger.info("Merging (campaign)")
        merger.campaign_fold_many(
            self.data, datas, renumber_cycles=renumber_cycles, **kwargs
        )
        if self.native_schema:
            _merge_translate.to_native(self.data)
        modes = test_meta.cycle_modes_in_data(self.data)
        if len(modes) > 1:
            _module_logger.warning(
                f"merged object stores tests with different cycle_modes "
                f"{sorted(modes)}; computing steps/summary will raise "
                f"MixedCycleModesError until per-test engine polarity lands"
            )
        return self

    def _continuation_time_shift(self, start_time_1, start_time_2) -> float:
        """Seconds between two files' start times (test-time offset of the second).

        Accepts the loader values (datetimes; Excel day numbers for arbin_res)
        and the ISO strings a cellpy-file round trip gives back.
        """

        def as_datetime(value):
            if isinstance(value, str):
                return datetime.datetime.fromisoformat(value)
            if self.tester in ["arbin_res"]:
                return ds.xldate_as_datetime(value)
            return value

        diff_time = (as_datetime(start_time_2) - as_datetime(start_time_1)).total_seconds()
        if diff_time < 0:
            _module_logger.warning("Wow! your new dataset is older than the old!")
        _module_logger.debug(f"diff time: {diff_time}")
        return diff_time

    def _append(self, t1, t2, merge_summary=False, merge_step_table=False, recalc=True):
        _module_logger.debug(
            f"merging two datasets\n(merge summary = {merge_summary})\n"
            f"(merge step table = {merge_step_table})"
        )
        if t1.raw.empty:
            _module_logger.debug("OBS! the first dataset is empty")
            _module_logger.debug(" -> merged contains only second")
            return t2

        if t2.raw.empty:
            _module_logger.debug("OBS! the second dataset was empty")
            _module_logger.debug(" -> merged contains only first")
            return t1

        if not isinstance(t1.loaded_from, (list, tuple)):
            t1.loaded_from = [t1.loaded_from]

        # _append runs during load, before the to_native boundary, so the
        # frames still carry legacy names; use the legacy header singletons
        # (identical to self.headers_* on the legacy path).
        cycle_index_header = headers_summary.cycle_index
        data = t1
        if recalc:
            diff_time = self._continuation_time_shift(
                t1.meta_common.start_datetime, t2.meta_common.start_datetime
            )
            data_point_header = headers_normal.data_point_txt
            test_time_header = headers_normal.test_time_txt
            last_data_point = _max_or(t1.raw, data_point_header, None) or 0
            last_cycle = _max_or(t1.raw, cycle_index_header, None) or 0
            _shift_continuation_raw(
                t2.raw,
                last_data_point=last_data_point,
                last_cycle=last_cycle,
                diff_time=diff_time,
                data_point_col=data_point_header,
                cycle_col=cycle_index_header,
                test_time_col=test_time_header,
            )
        else:
            _module_logger.debug("not doing recalc")
        # merging
        _module_logger.debug("performing concat")
        raw = externals.pandas.concat([t1.raw, t2.raw], ignore_index=True)
        data.raw = raw
        data.loaded_from.append(t2.loaded_from)

        if merge_summary:
            # checking if we already have made a summary file of these datasets
            # (to be used if merging summaries (but not properly implemented yet))
            if t1.summary.empty or t2.summary.empty:
                summary_made = False
            else:
                summary_made = True

            try:
                _ = t1.summary[
                    cycle_index_header
                ]  # during loading arbin res files, a stats-frame is loaded into
                _ = t2.summary[
                    cycle_index_header
                ]  # the summary. This prevents merging those.
            except KeyError:
                summary_made = False
                _module_logger.info("The summary is not complete - run make_summary()")

            if summary_made:
                # check if (self-made) summary exists.
                _module_logger.debug("merge summaries")
                if recalc:
                    # This part of the code is seldom ran. Careful!
                    # mod cycle index for set 2
                    last_cycle = max(t1.summary[cycle_index_header])
                    t2.summary[cycle_index_header] = (
                        t2.summary[cycle_index_header] + last_cycle
                    )
                    # mod test time for set 2
                    t2.summary[test_time_header] = (
                        t2.summary[test_time_header] + diff_time
                    )
                    # to-do: mod all the cumsum stuff in the summary (best to make
                    # summary after merging) merging

                    t2.summary[data_point_header] = (
                        t2.summary[data_point_header] + last_data_point
                    )

                summary2 = externals.pandas.concat(
                    [t1.summary, t2.summary], ignore_index=True
                )

                data.summary = summary2
            else:
                _module_logger.debug(
                    "could not merge summary tables (non-existing) -create them first!"
                )

        if merge_step_table:
            # (fixed in #507: was gated on a flag only set inside the
            # merge_summary branch, offset the wrong frame, and NameError'd
            # on last_cycle when recalc=False)
            if t1.has_steps and t2.has_steps:
                if recalc:
                    t2.steps[self.schema.steps.cycle_num] = (
                        t2.steps[self.schema.steps.cycle_num] + last_cycle
                    )
                steps2 = externals.pandas.concat(
                    [t1.steps, t2.steps], ignore_index=True
                )
                data.steps = steps2
            else:
                _module_logger.debug(
                    "could not merge step tables (non-existing) -create them first!"
                )

        _module_logger.debug(" -> merged with new dataset")
        # TODO: @jepe -  update merging for more variables
        return data

    # TODO: check if this can be moved to helpers
    def _validate_step_table(self, simple=False):
        step_index_header = self.schema.raw.step_num
        _module_logger.debug(f"-validating step table ({step_index_header=!r})")
        d = self.data.raw
        s = self.data.steps

        if not self.data.has_steps:
            return False

        no_cycles_raw = externals.numpy.amax(d[self.schema.raw.cycle_num])
        no_cycles_step_table = externals.numpy.amax(s[self.schema.steps.cycle_num])

        if simple:
            _module_logger.debug("  (simple)")
            if no_cycles_raw == no_cycles_step_table:
                return True
            else:
                return False

        else:
            validated = True
            if no_cycles_raw != no_cycles_step_table:
                _module_logger.debug("  differ in no. of cycles")
                validated = False
            else:
                for j in range(1, no_cycles_raw + 1):
                    cycle_number = j
                    no_steps_raw = len(
                        externals.numpy.unique(
                            d.loc[
                                d[self.schema.raw.cycle_num] == cycle_number,
                                self.schema.raw.step_num,
                            ]
                        )
                    )
                    no_steps_step_table = len(
                        s.loc[
                            s[self.schema.steps.cycle_num] == cycle_number,
                            self.schema.steps.step_num,
                        ]
                    )
                    if no_steps_raw != no_steps_step_table:
                        validated = False
            return validated

    def print_steps(self):
        """Print the step table."""
        st = self.data.steps
        print(st)

    def get_step_numbers(
        self,
        steptype: str = "charge",
        allctypes: bool = True,
        pdtype: bool = False,
        cycle_number: int = None,
        trim_taper_steps: int = None,
        steps_to_skip: Optional[list] = None,
        steptable: Any = None,
        usteps: bool = False,
    ) -> Union[dict, Any]:
        # TODO: @jepe - include sub_steps here
        # TODO: @jepe - include option for not selecting taper steps here
        # TODO: @jepe - refactor this method!
        """Get the step numbers of selected type.

        Returns the selected step_numbers for the selected type of step(s).
        Either in a dictionary containing a list of step numbers corresponding
        to the selected steptype for the cycle(s), or a ``pandas.DataFrame`` instead of
        a dict of lists if pdtype is set to True. The frame is a sub-set of the
        step-table frame (i.e. all the same columns, only filtered by rows).

        Args:
            steptype (str): string identifying type of step.
            allctypes (bool): get all types of charge (or discharge).
            pdtype (bool): return results as pandas.DataFrame
            cycle_number (int): selected cycle, selects all if not set.
            trim_taper_steps (int): number of taper steps to skip (counted
                from the end, i.e. 1 means skip last step in each cycle).
            steps_to_skip (list): step numbers that should not be included.
            steptable (pandas.DataFrame): optional steptable

        Returns:
            dict or ``pandas.DataFrame``

        Examples:
            >>> my_charge_steps = CellpyCell.get_step_numbers(
            >>>    "charge",
            >>>    cycle_number = 3
            >>> )
            >>> print my_charge_steps
            {3: [5,8]}

        """
        if trim_taper_steps is not None and usteps:
            _module_logger.warning(
                "Trimming taper steps is not possible when using usteps. Not doing any trimming."
            )
            trim_taper_steps = None

        if steps_to_skip is None:
            steps_to_skip = []

        if steptable is None:
            if not self.data.has_steps:
                _module_logger.debug("step-table is not made")

                if self.force_step_table_creation or self.force_all:
                    _module_logger.debug("creating step-table for")
                    _module_logger.debug(self.data.loaded_from)
                    self.make_step_table()

                else:
                    _module_logger.info(
                        "ERROR! Cannot use get_step_numbers: you must create your step-table first"
                    )
                    return None

        # check if steptype is valid
        steptype = steptype.lower()
        steptypes = []
        helper_step_types = ["ocv", "charge_discharge"]
        valid_step_type = True
        if steptype in self.list_of_step_types:
            steptypes.append(steptype)
        else:
            if steptype in helper_step_types:
                if steptype == "ocv":
                    steptypes.append("ocvrlx_up")
                    steptypes.append("ocvrlx_down")
                elif steptype == "charge_discharge":
                    steptypes.append("charge")
                    steptypes.append("discharge")
            else:
                valid_step_type = False
        if not valid_step_type:
            return None

        # in case of selection `allctypes`, then modify charge, discharge
        if allctypes:
            add_these = []
            for st in steptypes:
                if st in ["charge", "discharge"]:
                    st1 = st + "_cv"
                    add_these.append(st1)
                    st1 = "cv_" + st
                    add_these.append(st1)
            for st in add_these:
                steptypes.append(st)

        if steptable is None:
            st = self.data.steps
        else:
            st = steptable
        shdr = self.schema.steps

        # Retrieving cycle numbers (if cycle_number is None, it selects all cycles)
        if cycle_number is None:
            cycle_numbers = self.get_cycle_numbers(steptable=steptable)
        else:
            if isinstance(cycle_number, collections.abc.Iterable):
                cycle_numbers = cycle_number
            else:
                cycle_numbers = [cycle_number]

        if trim_taper_steps is not None:
            trim_taper_steps = -trim_taper_steps
            _module_logger.debug("taper steps to trim given")

        if pdtype:
            if trim_taper_steps:
                _module_logger.info(
                    "Trimming taper steps is currently not"
                    "possible when returning externals.pandas.DataFrame. "
                    "Do it manually instead."
                )
            out = st[
                st[shdr.step_type].isin(steptypes)
                & st[shdr.cycle_num].isin(cycle_numbers)
            ]
            return out

        out = dict()
        # ustep is legacy-only (no native column); kept as a literal name
        step_hdr = "ustep" if usteps else shdr.step_num
        for cycle in cycle_numbers:
            steplist = []
            for s in steptypes:
                mask_type_and_cycle = (st[shdr.step_type] == s) & (
                    st[shdr.cycle_num] == cycle
                )
                if not any(mask_type_and_cycle):
                    _module_logger.debug(f"Cycle {cycle} | StepType {s}: Not present!")
                else:
                    # Get the step numbers
                    step = st[mask_type_and_cycle][step_hdr].tolist()
                    for newstep in step[:trim_taper_steps]:
                        if newstep in steps_to_skip:
                            _module_logger.debug(f"skipping step {newstep}")
                        else:
                            steplist.append(int(newstep))

            if not steplist:
                steplist = [0]
            out[cycle] = steplist
        return out

    def load_step_specifications(self, file_name, short=False):
        """Load a table that contains step-type definitions.

        This method loads a file containing a specification for each step or
        for each (cycle_number, step_number) combinations if `short==False`, and
        runs the `make_step_table` method. The step_cycle specifications that
        are allowed are stored in the variable `cellreader.list_of_step_types`.

        Args:
            file_name (str): name of the file to load
            short (bool): if True, the file only contains step numbers and
                step types. If False, the file contains cycle numbers as well.

        Returns:
            None
        """

        # if short:
        #     # the table only consists of steps (not cycle,step pairs) assuming
        #     # that the step numbers uniquely defines step type (this is true
        #     # for arbin at least).
        #     raise NotImplementedError

        step_specs = externals.pandas.read_csv(file_name, sep=config.reader.sep)
        if "step" not in step_specs.columns:
            _module_logger.info("Missing column: step")
            raise IOError

        if "type" not in step_specs.columns:
            _module_logger.info("Missing column: type")
            raise IOError

        if not short and "cycle" not in step_specs.columns:
            _module_logger.info("Missing column: cycle")
            raise IOError

        self.make_step_table(step_specifications=step_specs, short=short)

    def _sort_data(self, dataset):
        # TODO: [# index]
        # pre-boundary (frames still legacy until to_native); use the legacy
        # header singleton.
        if headers_normal.data_point_txt in dataset.raw.columns:
            dataset.raw = dataset.raw.sort_values(
                headers_normal.data_point_txt
            ).reset_index()
            return dataset

        _module_logger.debug("_sort_data: no datapoint header to sort by")

    def _ustep(self, n):
        un = []
        c = 0
        dn = n.diff()
        for i in dn:
            if i != 0:
                c += 1
            un.append(c)
        _module_logger.debug("created u-steps")
        return un

    def make_step_table(
        self,
        step_specifications=None,
        short=False,
        override_step_types=None,
        override_raw_limits=None,
        profiling=False,
        all_steps=False,  # should be deprecated
        usteps=False,
        add_c_rate=True,
        skip_steps=None,
        sort_rows=True,
        from_data_point=None,
        nom_cap_specifics=None,
    ):
        """Create a table (v.4) that contains summary information for each step.

        This function creates a table containing information about the
        different steps for each cycle and, based on that, decides what type of
        step it is (e.g. charge) for each cycle.

        The format of the steps is:

        - index: cycleno - stepno - sub-step-no - ustep
        - Time info: average, stdev, max, min, start, end, delta
        - Logging info: average, stdev, max, min, start, end, delta
        - Current info: average, stdev, max, min, start, end, delta
        - Voltage info: average,  stdev, max, min, start, end, delta
        - Type: (from pre-defined list) - SubType
        - Info: not used.

        Args:
            step_specifications (pandas.DataFrame): step specifications
            short (bool): step specifications in short format
            override_step_types (dict): override the provided step types, for example set all
                steps with step number 5 to "charge" by providing {5: "charge"}.
            override_raw_limits (dict): override the instrument limits (resolution), for example set
                'current_hard' to 0.1 by providing {'current_hard': 0.1}.
            profiling (bool): turn on profiling
            usteps (bool): investigate all steps including same steps within
                one cycle (this is useful for e.g. GITT).
            add_c_rate (bool): include a C-rate estimate in the steps
            skip_steps (list of integers): list of step numbers that should not
                be processed (future feature - not used yet).
            sort_rows (bool): sort the rows after processing.
            from_data_point (int): first data point to use.
            nom_cap_specifics (str): "gravimetric", "areal", or "absolute".

        Returns:
            None

        """
        # TODO: @jepe - include option for omitting steps
        # TODO: @jepe  - make it is possible to update only new data

        if all_steps:
            warnings.warn(
                "all_steps will be deprecated, use usteps instead", FutureWarning
            )
            usteps = True

        self._guard_mixed_cycle_modes()

        time_00 = time.time()

        if nom_cap_specifics is None:
            nom_cap_specifics = self.nom_cap_specifics

        if profiling:
            print("PROFILING MAKE_STEP_TABLE".center(80, "="))

        # cellpy-core seam: delegate the per-step table computation to the core
        # (``make_core_step_table`` -> ``summarizers.make_step_table``). cellpy keeps
        # orchestration here: deprecation handling above, resolving the absolute
        # nominal capacity for the C-rate, and supplying the instrument resolution
        # limits (``self.raw_limits``). Both ``nom_cap`` (absolute) and
        # ``raw_limits`` are passed across the seam by value.
        nom_cap_abs = None
        if add_c_rate:
            # remark that no unit conversion is done with the current values!
            _module_logger.debug("resolving nominal capacity for c-rate")
            nom_cap_abs = self.data.nom_cap
            if nom_cap_specifics == "gravimetric":
                nom_cap_abs = self.nominal_capacity_as_absolute(
                    nom_cap_abs, self.data.mass, nom_cap_specifics
                )
            elif nom_cap_specifics == "areal":
                nom_cap_abs = self.nominal_capacity_as_absolute(
                    nom_cap_abs, self.data.active_electrode_area, nom_cap_specifics
                )
            elif nom_cap_specifics == "absolute":
                nom_cap_abs = self.nominal_capacity_as_absolute(
                    nom_cap_abs, 1.0, nom_cap_specifics
                )

        core_kwargs = dict(
            raw_limits=self.raw_limits,
            step_specifications=step_specifications,
            short=short,
            override_step_types=override_step_types,
            override_raw_limits=override_raw_limits,
            usteps=usteps,
            add_c_rate=add_c_rate,
            nom_cap=nom_cap_abs,
            skip_steps=skip_steps,
            sort_rows=sort_rows,
            from_data_point=from_data_point,
        )
        if usteps and self.cycle_opening is not None:
            raise ValueError("cycle_opening does not support usteps=True")
        result = self.core.make_core_step_table(self.data, **core_kwargs)

        if from_data_point is None and self.cycle_opening is not None:
            if self._renumber_cycles(self.cycle_opening):
                self.core.make_core_step_table(self.data, **core_kwargs)

        _module_logger.debug(f"(dt: {(time.time() - time_00):4.2f}s)")

        if from_data_point is not None:
            return result

        return self

    def _renumber_cycles(self, opening: str) -> bool:
        """Renumber the raw cycles so each opens with ``opening``; True if any changed.

        Runs cellpy-core ``renumber_cycles`` on the schema columns of ``raw``
        and the current step table, then writes ``cycle_num`` and the
        cycle-cumulative capacity / energy columns back onto ``raw`` by row
        position. The caller rebuilds the step table; a summary made before is
        dropped.
        """
        import polars as pl
        from cellpycore import renumber_cycles
        from cellpycore.cell_core import Data as CoreData

        from cellpy.readers.native_core import _core_raw

        if not self.native_schema:
            raise ValueError("cycle_opening needs a native-schema cell (the cellpy 2 default)")
        schema = self.core.schema
        raw = self.data.raw
        tmp = CoreData()
        tmp.raw = _core_raw(raw, schema).with_row_index("__row")
        tmp.steps = pl.from_pandas(self.data.steps)
        new_raw = renumber_cycles(tmp, schema=schema, opening=opening).raw.sort("__row")

        cycle_col = schema.raw.cycle_num
        if (new_raw[cycle_col].to_numpy() == raw[cycle_col].to_numpy()).all():
            return False
        columns = [
            cycle_col,
            schema.raw.cumulative_charge_capacity,
            schema.raw.cumulative_discharge_capacity,
            schema.raw.cumulative_charge_energy,
            schema.raw.cumulative_discharge_energy,
        ]
        for column in columns:
            if column in raw.columns:
                values = externals.pandas.Series(new_raw[column].to_numpy(), index=raw.index)
                raw[column] = values.astype(raw[column].dtype)
        summary = self.data.summary
        if summary is not None and not summary.empty:
            _module_logger.info("cycle_opening: cycles renumbered; dropping the stale summary")
            self.data.summary = externals.pandas.DataFrame()
        return True

    def _select_usteps(self, cycle: int, steps: Union[list, np.ndarray]):
        # TODO: @jepe - insert sub_step here
        s_hdr = self.schema.steps.step_num
        us_hdr = "ustep"
        c_txt = self.schema.raw.cycle_num
        s_txt = self.schema.raw.step_num
        steps = self.data.steps.loc[self.data.steps[us_hdr].isin(steps), s_hdr].unique()
        v = self.data.raw[
            (self.data.raw[c_txt] == cycle) & (self.data.raw[s_txt].isin(steps))
        ]

        if self._is_empty_array(v):
            _module_logger.debug("empty dataframe")
            return None
        else:
            return v

    def _select_step(self, cycle, step):
        # TODO: @jepe - insert sub_step here
        c_txt = self.schema.raw.cycle_num
        s_txt = self.schema.raw.step_num
        v = self.data.raw[
            (self.data.raw[c_txt] == cycle) & (self.data.raw[s_txt] == step)
        ]

        if self._is_empty_array(v):
            _module_logger.debug("empty dataframe")
            return None
        else:
            return v

    # TODO: move this out of CellpyCell
    # The tabular exporters live in cellpy.exporters.tabular (issue #518);
    # thin delegates below keep the public API and subclass dispatch.
    def _export_cycles(
        self,
        setname=None,
        sep=None,
        outname=None,
        shifted=False,
        method=None,
        shift=0.0,
        last_cycle=None,
    ):
        """Export voltage-capacity curves to a .csv file. See `cellpy.exporters.tabular.export_cycles`."""
        return exporters_tabular.export_cycles(
            self,
            setname=setname,
            sep=sep,
            outname=outname,
            shifted=shifted,
            method=method,
            shift=shift,
            last_cycle=last_cycle,
        )

    def _export_normal(self, data, setname=None, sep=None, outname=None):
        """Export the raw frame to a .csv file. See `cellpy.exporters.tabular.export_normal`."""
        return exporters_tabular.export_normal(
            self, data, setname=setname, sep=sep, outname=outname
        )

    def _export_stats(self, data, setname=None, sep=None, outname=None):
        """Export the summary frame to a .csv file. See `cellpy.exporters.tabular.export_stats`."""
        return exporters_tabular.export_stats(
            self, data, setname=setname, sep=sep, outname=outname
        )

    def _export_steptable(self, data, setname=None, sep=None, outname=None):
        """Export the steps frame to a .csv file. See `cellpy.exporters.tabular.export_steptable`."""
        return exporters_tabular.export_steptable(
            self, data, setname=setname, sep=sep, outname=outname
        )

    def to_excel(
        self,
        filename=None,
        cycles=None,
        raw=False,
        steps=True,
        nice=True,
        get_cap_kwargs=None,
        to_excel_kwargs=None,
    ):
        """Saves the data as .xlsx file(s).

        Wraps the implementation. See `cellpy.exporters.tabular.to_excel`.

        Args:
            filename: name of the Excel file.
            cycles: (None, bool, or list of ints) export voltage-capacity curves if given.
            raw: (bool) export raw-data if True.
            steps: (bool) export steps if True.
            nice: (bool) use nice formatting if True.
            get_cap_kwargs: (dict) kwargs for CellpyCell.get_cap method.
            to_excel_kwargs: (dict) kwargs for pandas.DataFrame.to_excel method.

        Examples:
            ```python
            c.to_excel("my_cell.xlsx")   # summary, steps and metadata as sheets
            ```

            See [Get your data out](../guides/exporting.md).
        """
        return exporters_tabular.to_excel(
            self,
            filename=filename,
            cycles=cycles,
            raw=raw,
            steps=steps,
            nice=nice,
            get_cap_kwargs=get_cap_kwargs,
            to_excel_kwargs=to_excel_kwargs,
        )

    def to_csv(
        self,
        datadir=None,
        sep=None,
        cycles=False,
        raw=True,
        summary=True,
        shifted=False,
        method=None,
        shift=0.0,
        last_cycle=None,
    ):
        """Saves the data as .csv file(s).

        Wraps the implementation. See `cellpy.exporters.tabular.to_csv`.

        Args:
            datadir: folder where to save the data (uses current folder if not
                given).
            sep: the separator to use in the csv file
                (defaults to CellpyCell.sep).
            cycles: (bool) export voltage-capacity curves if True.
            raw: (bool) export raw-data if True.
            summary: (bool) export summary if True.
            shifted (bool): export with cumulated shift.
            method (str): how the curves are given:

                - "back-and-forth" - standard back and forth; discharge (or charge)
                  reversed from where charge (or discharge) ends.
                - "forth" - discharge (or charge) continues along x-axis.
                - "forth-and-forth" - discharge (or charge) also starts at 0
                  (or shift if not shift=0.0)

            shift: start-value for charge (or discharge)
            last_cycle: process only up to this cycle (if not None).

        Returns:
            None

        Examples:
            ```python
            from pathlib import Path

            Path("out_folder").mkdir(exist_ok=True)
            c.to_csv("out_folder")   # raw, steps and summary as separate files
            ```
        """
        return exporters_tabular.to_csv(
            self,
            datadir=datadir,
            sep=sep,
            cycles=cycles,
            raw=raw,
            summary=summary,
            shifted=shifted,
            method=method,
            shift=shift,
            last_cycle=last_cycle,
        )

    def to_bdf(
        self,
        filename=None,
        *,
        cycles=None,
        last_cycle=None,
        header_style="preferred",
        format="csv",
        extras=False,
        preprocess_fn=None,
        bdf_units=None,
    ):
        """Export the raw time-series in Battery Data Format (BDF).

        See `Battery Data Format <https://github.com/battery-data-alliance/battery-data-format>`_
        for the full specification.

        Args:
            filename: Output path. If ``None`` or extensionless, a default
                ``<cell_name>.bdf.<format>`` (or ``<filename>.bdf.<format>``)
                is used. An explicit suffix is honoured as-is.
            cycles: Optional cycle filter. ``None`` exports all cycles; an
                ``int`` exports that single cycle; an iterable of ints
                exports the listed cycles. Combines with ``last_cycle``.
            last_cycle: If given, drop rows whose cycle index exceeds
                ``last_cycle``.
            header_style: ``"preferred"`` (default, BDF spec) writes
                headers like ``"Test Time / s"``. ``"machine"`` writes
                machine-readable names like ``"test_time_second"``.
            format: ``"csv"`` (default) or ``"parquet"``.
            extras: Append columns from ``data.raw`` that are not in the
                BDF column map. ``False`` (default) exports only the BDF
                columns. ``True`` appends every unmapped raw column
                verbatim (no unit conversion, original name preserved).
                A string or iterable of strings restricts the appended
                columns to the listed names. The resulting file is no
                longer strictly BDF-compliant.
            preprocess_fn: A function that takes the raw DataFrame and returns
                a new DataFrame. This function is applied to the raw DataFrame
                after the cycle filter and before the BDF export.
            bdf_units: Optional
                `CellpyUnits`
                controlling the **units written into the BDF file**.
                ``None`` (default) emits a strictly BDF-compliant file
                (``A``, ``V``, ``Ah``, ``Wh``, ``s``, ``W``, ``ohm``).
                When set, each attribute on the ``CellpyUnits`` overrides
                the spec target for the corresponding column kind
                (``charge`` → charge / discharge capacity, ``energy`` →
                charge / discharge energy, etc.); column labels and
                machine names are rebuilt from the override
                (e.g. ``"Charging Capacity / mAh"`` /
                ``"charging_capacity_mah"``) and values are scaled
                accordingly via pint. An incompatible unit (e.g.
                ``charge="kg"``) raises `ValueError`. A file
                written with overrides is no longer strictly BDF-
                compliant; this is logged once at INFO level.

                Example::

                    from cellpy.parameters.internal_settings import CellpyUnits

                    # write charge in mAh and current in mA
                    bdf_units = CellpyUnits(charge="mAh", current="mA")
                    cell.to_bdf("out.bdf.csv", bdf_units=bdf_units)

        Returns:
            pathlib.Path: The path that the file was written to.

        Raises:
            ValueError: If the cell has no raw data, any BDF-required
                column is missing from ``data.raw``, or ``bdf_units``
                specifies a unit that cannot be converted from the
                cell's source unit.
        """
        from cellpy.exporters import to_bdf as _to_bdf

        return _to_bdf(
            self,
            filename,
            cycles=cycles,
            last_cycle=last_cycle,
            header_style=header_style,
            format=format,
            extras=extras,
            preprocess_fn=preprocess_fn,
            bdf_units=bdf_units,
        )

    # --------------helper-functions--------------------------------------------
    def _fix_dtype_step_table(self, dataset):
        return cellpy_file_dtype.fix_dtype_step_table(dataset)

    # near-dead, test-pinned only; moved to cellpy.exporters.tabular (#518),
    # removal decision deferred to the DI pass (#520)
    def _cap_mod_summary(self, summary, capacity_modifier="reset"):
        """See `cellpy.exporters.tabular.cap_mod_summary`."""
        return exporters_tabular.cap_mod_summary(
            self, summary, capacity_modifier=capacity_modifier
        )

    def _cap_mod_normal(self, capacity_modifier="reset", allctypes=True):
        """See `cellpy.exporters.tabular.cap_mod_normal`."""
        return exporters_tabular.cap_mod_normal(
            self, capacity_modifier=capacity_modifier, allctypes=allctypes
        )

    def get_mass(self):
        """Returns the mass of the active material (in mg).

        This method will be deprecated in the future.
        """
        return self.data.meta_common.mass

    def sget_voltage(self, cycle, step):
        """Returns voltage for cycle, step.

        Convenience function; same as issuing::

            raw[(raw[cycle_index_header] == cycle) &
                 (raw[step_index_header] == step)][voltage_header]

        Args:
            cycle: cycle number
            step: step number

        Returns:
            pandas.Series or None if empty
        """
        header = self.schema.raw.potential
        return self._sget(cycle, step, header)

    def sget_current(self, cycle, step):
        """Returns current for cycle, step.

        Convenience function; same as issuing::

            raw[(raw[cycle_index_header] == cycle) & (raw[step_index_header] == step)][current_header]

        Args:
            cycle: cycle number
            step: step number

        Returns:
            pandas.Series or None if empty
        """
        header = self.schema.raw.current
        return self._sget(cycle, step, header)

    def get_raw(
        self,
        header,
        cycle: Optional[Union[Iterable, int]] = None,
        with_index: bool = True,
        with_step: bool = False,
        with_time: bool = False,
        additional_headers: Optional[list] = None,
        as_frame: bool = True,
        scaler: Optional[float] = None,
    ) -> Union["externals.pandas.DataFrame", List["externals.numpy.array"]]:
        """Returns the values for column with given header (in raw units).

        Args:
            header: header name.
            cycle: cycle number (all cycles if None).
            with_index: if True, includes the cycle index as a column in the returned pandas.DataFrame.
            with_step: if True, includes the step index as a column in the returned pandas.DataFrame.
            with_time: if True, includes the time as a column in the returned pandas.DataFrame.
            additional_headers (list): additional headers to include in the returned pandas.DataFrame.
            as_frame: if not True, returns a list of current values as numpy arrays (one for each cycle).
                Remark that with_time and with_index will be False if as_frame is set to False.
            scaler: if not None, the returned values are scaled by this value.

        Returns:
            pandas.DataFrame (or list of numpy arrays if as_frame=False)
        """
        y_header = header  # Consider including some lookup handling here
        cycle_index_header = self.schema.raw.cycle_num
        time_header = self.schema.raw.test_time
        step_index_header = self.schema.raw.step_num

        if not as_frame:
            with_time = False
            with_index = True
            with_step = False
            additional_headers = None

        y_headers = [y_header]
        if with_time:
            y_headers.append(time_header)
        if with_step:
            y_headers.append(step_index_header)
        if with_index:
            y_headers.append(cycle_index_header)

        y_headers = reversed(y_headers)
        if additional_headers is not None:
            y_headers.extend(additional_headers)

        data = self.data.raw

        if cycle is None:
            cycle = self.get_cycle_numbers()
        else:
            if not isinstance(cycle, collections.abc.Iterable):
                cycle = [cycle]

        _module_logger.debug(f"getting current for cycles {cycle}")
        c = data.loc[(data[cycle_index_header].isin(cycle)), y_headers]

        if scaler is not None:
            c[y_header] = c[y_header] * scaler

        if not as_frame:
            gb = c.groupby(cycle_index_header)
            c = [gb.get_group(x) for x in gb.groups]
            c = [x[y_header].values for x in c]
        return c

    def get_voltage(self, cycle=None, with_index=True, with_time=False, as_frame=True):
        """Returns voltage (in raw units).

        Args:
            cycle: cycle number (all cycles if None).
            with_index: if True, includes the cycle index as a column in the returned pandas.DataFrame.
            with_time: if True, includes the time as a column in the returned pandas.DataFrame.
            as_frame: if not True, returns a list of current values as numpy arrays (one for each cycle).
                Remark that with_time and with_index will be False if as_frame is set to False.

        Returns:
            pandas.DataFrame (or list of pandas.Series if cycle=None and as_frame=False)
        """

        y_header = self.schema.raw.potential
        return self.get_raw(
            y_header,
            cycle=cycle,
            with_index=with_index,
            with_time=with_time,
            as_frame=as_frame,
            with_step=False,
            additional_headers=None,
            scaler=None,
        )

    def get_current(self, cycle=None, with_index=True, with_time=False, as_frame=True):
        """Returns current (in raw units).

        Args:
            cycle: cycle number (all cycles if None).
            with_index: if True, includes the cycle index as a column in the returned pandas.DataFrame.
            with_time: if True, includes the time as a column in the returned pandas.DataFrame.
            as_frame: if not True, returns a list of current values as numpy arrays (one for each cycle).
                Remark that with_time and with_index will be False if as_frame is set to False.

        Returns:
            ``pandas.DataFrame`` (or list of ``pandas.Series`` if cycle=None and as_frame=False)
        """

        y_header = self.schema.raw.current
        return self.get_raw(
            y_header,
            cycle=cycle,
            with_index=with_index,
            with_time=with_time,
            as_frame=as_frame,
            with_step=False,
            additional_headers=None,
            scaler=None,
        )

    def get_datetime(self, cycle=None, with_index=True, with_time=False, as_frame=True):
        """Returns datetime (in raw units).

        Args:
            cycle: cycle number (all cycles if None).
            with_index: if True, includes the cycle index as a column in the returned pandas.DataFrame.
            with_time: if True, includes the time as a column in the returned pandas.DataFrame.
            as_frame: if not True, returns a list of current values as numpy arrays (one for each cycle).
                Remark that with_time and with_index will be False if as_frame is set to False.

        Returns:
            ``pandas.DataFrame`` (or list of ``pandas.Series`` if cycle=None and as_frame=False)
        """

        y_header = "date_time"
        return self.get_raw(
            y_header,
            cycle=cycle,
            with_index=with_index,
            with_time=with_time,
            as_frame=as_frame,
            with_step=False,
            additional_headers=None,
            scaler=None,
        )

    def get_timestamp(
        self, cycle=None, with_index=True, as_frame=True, in_minutes=False, units="raw"
    ):
        """Returns timestamp.

        Args:
            cycle: cycle number (all cycles if None).
            with_index: if True, includes the cycle index as a column in the returned pandas.DataFrame.
            as_frame: if not True, returns a list of current values as numpy arrays (one for each cycle).
                Remark that with_time and with_index will be False if as_frame is set to False.
            in_minutes: (deprecated, use units="minutes" instead) return values in minutes
                instead of seconds if True.
            units: return values in given time unit ("raw", "seconds", "minutes", "hours").

        Returns:
            ``pandas.DataFrame`` (or list of ``pandas.Series`` if cycle=None and as_frame=False)
        """

        y_header = self.schema.raw.test_time

        if in_minutes:
            units = "minutes"

        if units == "raw":
            scaler = None
        else:
            scaler = self.unit_scaler_from_raw(units, "time")

        return self.get_raw(
            y_header,
            cycle=cycle,
            with_index=with_index,
            with_time=False,
            as_frame=as_frame,
            with_step=False,
            additional_headers=None,
            scaler=scaler,
        )

    def sget_steptime(self, cycle, step):
        """Returns step time for cycle, step.

        Convenience function; Convenience function; same as issuing::

            raw[(raw[cycle_index_header] == cycle) & (raw[step_index_header] == step)][step_time_header]

        Args:
            cycle: cycle number
            step: step number

        Returns:
            ``pandas.Series`` or None if empty
        """

        header = self.schema.raw.step_time
        return self._sget(cycle, step, header)

    def _sget(self, cycle, step, header):
        _module_logger.debug(f"searching for {header}")

        cycle_index_header = self.schema.raw.cycle_num
        step_index_header = self.schema.raw.step_num

        test = self.data.raw

        if not isinstance(step, (list, tuple)):
            step = [step]

        return test.loc[
            (test[cycle_index_header] == cycle) & (test[step_index_header].isin(step)),
            header,
        ].reset_index(drop=True)

    def sget_timestamp(self, cycle, step):
        """Returns timestamp for cycle, step.

        Convenience function; same as issuing::

            raw[(raw[cycle_index_header] == cycle) &
                 (raw[step_index_header] == step)][timestamp_header]

        Args:
            cycle: cycle number
            step: step number (can be a list of several step numbers)

        Returns:
            ``pandas.Series``
        """

        header = self.schema.raw.test_time
        return self._sget(cycle, step, header)

    def sget_step_numbers(self, cycle, step):
        """Returns step number for cycle, step.

        Convenience function; same as issuing::

            raw[(raw[cycle_index_header] == cycle) &
                 (raw[step_index_header] == step)][step_index_header]

        Args:
            cycle: cycle number
            step: step number (can be a list of several step numbers)

        Returns:
            ``pandas.Series``
        """

        header = self.schema.raw.step_num
        return self._sget(cycle, step, header)

    def _using_usteps(self):
        if "ustep" in self.data.steps.columns:
            return True
        return False

    # The capacity/curve getters live in cellpy.readers.capacity_curves
    # (issue #509); these delegates keep the public API and subclass
    # dispatch unchanged.

    def get_dcap(
        self,
        cycle=None,
        converter=None,
        mode='gravimetric',
        as_frame=True,
        usteps=False,
        **kwargs,
    ):
        """Returns discharge capacity and voltage for the selected cycle.

        See `cellpy.readers.capacity_curves.get_dcap`.
        """
        return capacity_curves.get_dcap(
            self,
            cycle=cycle,
            converter=converter,
            mode=mode,
            as_frame=as_frame,
            usteps=usteps,
            **kwargs,
        )

    def get_ccap(
        self,
        cycle=None,
        converter=None,
        mode='gravimetric',
        as_frame=True,
        usteps=False,
        **kwargs,
    ):
        """Returns charge capacity and voltage for the selected cycle. See `cellpy.readers.capacity_curves.get_ccap`."""
        return capacity_curves.get_ccap(
            self,
            cycle=cycle,
            converter=converter,
            mode=mode,
            as_frame=as_frame,
            usteps=usteps,
            **kwargs,
        )

    def get_cap(
        self,
        cycle=None,
        cycles=None,
        method='back-and-forth',
        insert_nan=None,
        shift=0.0,
        categorical_column=False,
        label_cycle_number=False,
        split=False,
        interpolated=False,
        dx=0.1,
        number_of_points=None,
        ignore_errors=True,
        inter_cycle_shift=True,
        interpolate_along_cap=False,
        capacity_then_voltage=False,
        mode='gravimetric',
        mass=None,
        area=None,
        volume=None,
        cycle_mode=None,
        usteps=None,
        dynamic=False,
        rpt=None,
        **kwargs,
    ):
        """Gets the capacity for the run.

        Wraps the implementation. See `cellpy.readers.capacity_curves.get_cap`.

        Args:
            cycle (int, list): cycle number (s).
            cycles (list): list of cycle numbers.
            method (str): how the curves are given

                - "back-and-forth" - standard back and forth; discharge
                  (or charge) reversed from where charge (or discharge) ends.
                - "forth" - discharge (or charge) continues along x-axis.
                - "forth-and-forth" - discharge (or charge) also starts at 0
                  (or shift if not shift=0.0)

            insert_nan (bool): insert a externals.numpy.nan between the charge and discharge curves.
                Defaults to True for "forth-and-forth", else False
            shift: start-value for charge (or discharge) (typically used when
                plotting shifted-capacity).
            categorical_column: add a categorical column showing if it is
                charge or discharge.
            label_cycle_number (bool): add column for cycle number
                (tidy format).
            split (bool): return a list of c and v instead of the default
                that is to return them combined in a DataFrame. This is only
                possible for some specific combinations of options (neither
                categorical_column=True or label_cycle_number=True are
                allowed).
            interpolated (bool): set to True if you would like to get
                interpolated data (typically if you want to save disk space
                or memory). Defaults to False.
            dx (float): the step used when interpolating.
            number_of_points (int): number of points to use (over-rides dx)
                for interpolation (i.e. the length of the interpolated data).
            ignore_errors (bool): don't break out of loop if an error occurs.
            inter_cycle_shift (bool): cumulative shifts between consecutive
                cycles. Defaults to True.
            interpolate_along_cap (bool): interpolate along capacity axis instead
                of along the voltage axis. Defaults to False.
            capacity_then_voltage (bool): return capacity and voltage instead of
                voltage and capacity. Defaults to False.
            mode (str): 'gravimetric', 'areal', 'volumetric' or 'absolute'. Defaults
                to 'gravimetric'.
            mass (float): mass of active material (in set cellpy unit, typically mg).
            area (float): area of electrode (in set cellpy units, typically cm2).
            volume (float): volume of electrode (in set cellpy units, typically cm3).
            cycle_mode (str): if 'anode' the first step is assumed to be the discharge,
                else charge (defaults to ``CellpyCell.cycle_mode``).
            dynamic: for dynamic retrieving data from cellpy-file.
                [NOT IMPLEMENTED YET]
            rpt (str, ReferencePerformanceTest, sequence): opt-in reference
                performance test. A name (``"default"`` uses
                ``config.rpt.default``), a recipe, or a sequence of those
                (OR). Collects the chosen cycles of roles with ``curves=True``
                and passes them as ``cycles``. Pulse cycles stay out.
                ``cycle`` / ``cycles`` together with ``rpt`` raises
                ``ValueError``. No role with ``curves=True`` raises
                ``ValueError``. An empty match warns and returns the same
                shape as an empty cycle list (a frame, or a pair when
                ``split`` is set). Omit ``rpt`` to keep today's cycle
                selection.
            **kwargs: sent to ``get_ccap`` and ``get_dcap``. ``rpt`` is not
                forwarded.

        Returns:
            ``pandas.DataFrame`` ((cycle) voltage, capacity, (direction (-1, 1)))
            unless split is explicitly set to True. Then it returns a tuple
            with capacity and voltage.

        Note:
            Raw capacity columns are cycle-cumulative after load: each cycle
            starts at 0. Testers that never reset (or reset per step) are
            rebased in ``normalize_reset_granularity``; a ``UserWarning`` names
            the columns when values actually change. 1.x kept the tester column
            as-is, so a forgotten reset looked like doubled capacity (#989).

        Examples:
            ```python
            curve = c.get_cap(5)                     # potential and capacity, mAh/g
            curve = c.get_cap(5, mode="absolute")    # not normalised
            curves = c.get_cap([2, 3], label_cycle_number=True)  # tidy, with a cycle column
            curves = c.get_cap(rpt="c20_25c")  # roles that set curves=True
            ```

            See [Capacity vs voltage](../examples/03_capacity_vs_voltage.md).
        """
        if rpt is not None:
            if cycle is not None or cycles is not None:
                raise ValueError("get_cap received both rpt and a cycle selection; pass rpt or cycles, not both")
            from cellpy.utils.rpt import _curve_cycles

            selected = _curve_cycles(self, rpt)
            if not selected:
                # Same shape as capacity_curves.get_cap on an empty cycle
                # list: a frame, or (None, None) when split asks for a pair.
                if split and not (categorical_column or label_cycle_number):
                    return None, None
                return externals.pandas.DataFrame()
            cycle = None
            cycles = selected
        return capacity_curves.get_cap(
            self,
            cycle=cycle,
            cycles=cycles,
            method=method,
            insert_nan=insert_nan,
            shift=shift,
            categorical_column=categorical_column,
            label_cycle_number=label_cycle_number,
            split=split,
            interpolated=interpolated,
            dx=dx,
            number_of_points=number_of_points,
            ignore_errors=ignore_errors,
            inter_cycle_shift=inter_cycle_shift,
            interpolate_along_cap=interpolate_along_cap,
            capacity_then_voltage=capacity_then_voltage,
            mode=mode,
            mass=mass,
            area=area,
            volume=volume,
            cycle_mode=cycle_mode,
            usteps=usteps,
            dynamic=dynamic,
            **kwargs,
        )

    def _get_cap(
        self,
        cycle=None,
        cap_type='charge',
        trim_taper_steps=None,
        steps_to_skip=None,
        steptable=None,
        converter=None,
        usteps=False,
        detailed=False,
    ):
        """ See `cellpy.readers.capacity_curves._get_cap`."""
        return capacity_curves._get_cap(
            self,
            cycle=cycle,
            cap_type=cap_type,
            trim_taper_steps=trim_taper_steps,
            steps_to_skip=steps_to_skip,
            steptable=steptable,
            converter=converter,
            usteps=usteps,
            detailed=detailed,
        )

    def get_ocv(
        self,
        cycles=None,
        direction='up',
        remove_first=False,
        interpolated=False,
        dx=None,
        number_of_points=None,
    ):
        """Get the open circuit voltage relaxation curves.

        Wraps the implementation. See `cellpy.readers.capacity_curves.get_ocv`.

        Args:
            cycles (list of ints or None): the cycles to extract from
                (selects all if not given).
            direction ("up", "down", or "both"): extract only relaxations that
                is performed during discharge for "up" (because then the
                voltage relaxes upwards) etc.
            remove_first: remove the first relaxation curve (typically,
                the first curve is from the initial rest period between
                assembling the data to the actual testing/cycling starts)
            interpolated (bool): set to True if you want the data to be
                interpolated (e.g. for creating smaller files)
            dx (float): the step used when interpolating.
            number_of_points (int): number of points to use (over-rides dx)
                for interpolation (i.e. the length of the interpolated data).

        Returns:
            ``pandas.DataFrame`` with cycle-number, step-number, step-time, and voltage columns.

        Examples:
            ```python
            ocv = c.get_ocv(cycles=5, direction="up")   # relaxation after the discharge
            ```
        """
        return capacity_curves.get_ocv(
            self,
            cycles=cycles,
            direction=direction,
            remove_first=remove_first,
            interpolated=interpolated,
            dx=dx,
            number_of_points=number_of_points,
        )

    def get_first_rest(self):
        """Raw rows of this cell's first ``rest`` step.

        Wraps `cellpy.readers.capacity_curves.get_first_rest`. The earliest
        step whose type is exactly ``rest`` (by ``datapoint_num_first``).
        A relaxation labelled ``ocvrlx_up`` or ``ocvrlx_down`` is not included.
        One step even when the cell holds several tests.

        Returns:
            ``pandas.DataFrame`` with ``cycle_num``, ``step_num``,
            ``step_time``, ``test_time``, and ``potential``. Empty when the
            cell has no rest step.

        Examples:
            ```python
            rest = c.get_first_rest()
            rest.plot(x="step_time", y="potential")
            ```
        """
        return capacity_curves.get_first_rest(self)

    def get_number_of_cycles(self, steptable=None):
        """Get the number of cycles in the test."""
        if steptable is None:
            d = self.data.raw
            number_of_cycles = externals.numpy.amax(
                d[self.schema.raw.cycle_num]
            )
        else:
            number_of_cycles = externals.numpy.amax(
                steptable[self.schema.steps.cycle_num]
            )
        return number_of_cycles

    def get_rates(self, steptable=None, agg="first", direction=None):
        """
        Get the rates in the test (only valid for constant current).

        Args:
            steptable: provide custom steptable (if None, the steptable from the cellpydata object will be used).
            agg (str): perform an aggregation if more than one step of charge or
                discharge is found (e.g. "mean", "first", "max"). For example, if agg='mean', the average rate
                for each cycle will be returned. Set to None if you want to keep all the rates.
            direction (str or list of str): only select rates for this direction (e.g. "charge" or "discharge").

        Returns:
            ``pandas.DataFrame`` with cycle, type, and rate_avr (i.e. C-rate) columns.
        """

        if steptable is None:
            steptable = self.data.steps
        rates = steptable[
            [
                self.schema.steps.cycle_num,
                self.schema.steps.step_type,
                self.schema.steps.c_rate,
            ]
        ].dropna()

        if agg:
            rates = (
                rates.groupby(
                    [self.schema.steps.cycle_num, self.schema.steps.step_type]
                )
                .agg(agg)
                .reset_index()
            )

        if direction is not None:
            if not isinstance(direction, (list, tuple)):
                direction = [direction]
            rates = rates.loc[rates[self.schema.steps.step_type].isin(direction), :]

        return rates

    def get_cycle_numbers(
        self,
        steptable=None,
        rate=None,
        rate_on=None,
        rate_std=None,
        rate_agg="first",
        inverse=False,
    ):
        """Get a array containing the cycle numbers in the test.

        Args:
            steptable (pandas.DataFrame): the step-table to use (if None, the step-table
                from the cellpydata object will be used).
            rate (float): the rate to filter on. Remark that it should be given
                as a float, i.e. you will have to convert from C-rate to
                the actual numeric value. For example, use rate=0.05 if you want
                to filter on cycles that has a C/20 rate.
            rate_on (str): only select cycles if based on the rate of this step-type (e.g. on="discharge").
            rate_std (float): allow for this inaccuracy in C-rate when selecting cycles
            rate_agg (str): perform an aggregation on rate if more than one step of charge or discharge is found
                (e.g. "mean", "first", "max"). For example, if agg='mean', the average rate for each cycle
                will be returned. Set to None if you want to keep all the rates.
            inverse (bool): select steps that does not have the given C-rate.

        Returns:
            numpy.ndarray of cycle numbers.

        Examples:
            ```python
            cycles = c.get_cycle_numbers()
            # only cycles run at C/16 (needs a nominal capacity)
            c.get_cycle_numbers(rate=0.061, rate_on="charge", rate_std=0.005)
            ```
        """

        # TODO: add support for selecting cycles based on other criteria (for example, based on the
        #   existence of particular step-types, or max, min values of current, voltage, etc)

        _module_logger.debug("getting cycle numbers")

        if steptable is None:
            d = self.data.raw
            cycles = d[self.schema.raw.cycle_num].dropna().unique()
            steptable = self.data.steps
        else:
            _module_logger.debug("steptable is given as input parameter")
            cycles = steptable[self.schema.steps.cycle_num].dropna().unique()

        if rate is None:
            return cycles

        _module_logger.debug("filtering on rate")

        if rate is None:
            rate = 0.05

        if rate_std is None:
            rate_std = 0.1 * rate

        if rate_on is None:
            rate_on = ["charge", "discharge"]
        rates = self.get_rates(steptable=steptable, agg=rate_agg, direction=rate_on)
        rate_column = self.schema.steps.c_rate
        cycles_mask = (rates[rate_column] < (rate + rate_std)) & (
            rates[rate_column] > (rate - rate_std)
        )

        if inverse:
            cycles_mask = ~cycles_mask

        filtered_rates = rates[cycles_mask]
        filtered_cycles = filtered_rates[self.schema.steps.cycle_num].unique()

        return filtered_cycles

    def get_ir(self):
        """Get the IR data (Deprecated)."""
        raise DeprecatedFeature(
            "CellpyCell.get_ir() was removed; the step table holds the IR "
            "(c.data.steps, internal_resistance_* columns) and the summary "
            "holds ir_charge / ir_discharge."
        )

    def has_data_point_as_index(self):
        """Check if the raw data has data_point as index."""
        return self.data.raw.index.name == self.schema.raw.datapoint_num

    def has_data_point_as_column(self):
        """Check if the raw data has data_point as column."""
        return self.schema.raw.datapoint_num in self.data.raw.columns

    def has_no_full_duplicates(self):
        """Check if the raw data has no full duplicates."""
        return not self.data.raw.duplicated().any()

    def has_no_partial_duplicates(self, subset="data_point"):
        """Check if the raw data has no partial duplicates."""
        if subset == "data_point":
            subset = self.schema.raw.datapoint_num
        return not self.data.raw.duplicated(subset=subset).any()

    def total_time_at_voltage_level(
        self,
        cycles=None,
        voltage_limit=0.5,
        sampling_unit="S",
        at="low",
    ):
        """Experimental method for getting the total time spent at low / high voltage.

        Args:
            cycles: cycle number (all cycles if None).
            voltage_limit: voltage limit (default 0.5 V). Can be a tuple (low, high) if at="between".
            sampling_unit: sampling unit (default "S")
                    H: hourly frequency
                    T, min: minutely frequency
                    S: secondly frequency
                    L, ms:  milliseconds
                    U, us: microseconds
                    N: nanoseconds
            at (str): "low", "high", or "between" (default "low")
        """

        from pandas.api.types import is_datetime64_any_dtype as is_datetime

        if at not in ["low", "high", "between"]:
            raise ValueError("at must be either 'low', 'high', or 'between'")

        if sampling_unit not in ["S"]:
            _module_logger.critical("Only 'S' (seconds) has been tested so far.")
            _module_logger.critical(
                f"It might work with sampling_unit='{sampling_unit}'"
                f"however, the result you get is probably in {sampling_unit} and not"
                f"seconds."
            )

        date_time_hdr = "date_time"
        cycle_index_hdr = self.schema.raw.cycle_num
        voltage_hdr = self.schema.raw.potential
        date_time_format = prms._date_time_format

        if cycles is not None:
            if not isinstance(cycles, (list, tuple)):
                cycles = [cycles]
            v = self.data.raw.loc[
                self.data.raw[cycle_index_hdr].isin(cycles),
                [date_time_hdr, cycle_index_hdr, voltage_hdr],
            ].copy()
        else:
            v = self.data.raw[[date_time_hdr, cycle_index_hdr, voltage_hdr]].copy()

        # make sure data_time is datetime64[ns] (not sure if this works for all tester formats/loaders):
        col_has_date_time_dtype = is_datetime(v[date_time_hdr])
        duplicated = v[date_time_hdr].duplicated().any()

        if not col_has_date_time_dtype:
            _module_logger.debug("converting date_time to datetime64[ns]")
            v[date_time_hdr] = externals.pandas.to_datetime(
                v[date_time_hdr], format=date_time_format
            )

        if duplicated:
            _module_logger.debug("removing duplicated date_time values")
            v = v.loc[~v[date_time_hdr].duplicated(), :]

        v = v.set_index(date_time_hdr, drop=True)
        # Convert 'S' to 's' to avoid pandas FutureWarning about deprecated frequency alias
        resample_unit = "s" if sampling_unit == "S" else sampling_unit
        v = v.resample(resample_unit).ffill().bfill()
        v["is_at_target"] = 0

        if at == "low":
            v.loc[v[voltage_hdr] < voltage_limit, "is_at_target"] = 1
        elif at == "high":
            v.loc[v[voltage_hdr] > voltage_limit, "is_at_target"] = 1
        elif at == "between":
            v.loc[
                (v[voltage_hdr] > voltage_limit[0])
                & (v[voltage_hdr] < voltage_limit[1]),
                "is_at_target",
            ] = 1
        else:
            # This will never occur, but keeping it here for completeness
            raise ValueError("at must be either 'low' or 'high'")

        # missing option - convert to seconds
        return v.is_at_target.sum()

    def nominal_capacity_as_absolute(
        self,
        value=None,
        specific=None,
        nom_cap_specifics=None,
        convert_charge_units=False,
    ):
        """Get the nominal capacity as absolute value.

        Delegated to ``cellpycore.units.nominal_capacity_as_absolute``
        (unit plan Phase 2). A ``DimensionalityError`` here usually
        means the nominal capacity is given in a different unit than the
        chosen ``nom_cap_specifics`` — e.g. ``nom_cap='1.2 mAh/cm**2'`` with
        gravimetric specifics; pass ``nom_cap_specifics='areal'`` (or set it
        on the cell before processing).
        """
        return core_units.nominal_capacity_as_absolute(
            data=self.data,
            value=value,
            specific=specific,
            nom_cap_specifics=nom_cap_specifics or "gravimetric",
            convert_charge_units=convert_charge_units,
            cellpy_units=self.cellpy_units,
        )

    def with_cellpy_unit(self, parameter, as_str=False):
        """Return quantity as `pint.Quantity` object."""
        _look_up = {
            "nom_cap": "nominal_capacity",
            "active_electrode_area": "area",
        }
        _parameter = parameter
        if parameter in _look_up.keys():
            _parameter = _look_up[parameter]

        try:
            _unit = self.cellpy_units[_parameter]
        except KeyError:
            _module_logger.warning("Did not find any units registered for %s", parameter)
            return

        try:
            _value = getattr(self.data, parameter)
        except AttributeError:
            _module_logger.warning(
                "%s is not a valid cellpy data attribute (but the unit is %s)", parameter, _unit
            )
            return

        if as_str:
            return f"{_value} {_unit}"

        return ds.Q(_value, _unit)

    def to_cellpy_unit(self, value, physical_property):
        """Convert value to cellpy units.

        Args:
            value (numeric, pint.Quantity or str): what you want to convert from
            physical_property (str): What this value is a measure of
                (must correspond to one of the keys in the CellpyUnits class).

        Returns (numeric):
            the value in cellpy units
        """
        # Delegated to cellpycore.units.convert_value (#451); pint Quantity
        # inputs are handled here since core's public API takes plain values.
        if isinstance(value, externals.pint.Quantity):
            return value.to(self.cellpy_units[physical_property]).m
        try:
            raw_units = self.data.raw_units
        except NoDataFound:
            raise NoDataFound(
                "If you dont have any cells you cannot convert"
                " values to cellpy units without providing what"
                " unit to convert from!"
            )
        return core_units.convert_value(
            value,
            physical_property,
            from_units=raw_units,
            to_units=self.cellpy_units,
        )

    def unit_scaler_from_raw(self, unit, physical_property):
        """Get the conversion factor going from raw to given unit.

        Args:
            unit (str): what you want to convert to
            physical_property (str): what this value is a measure of
                (must correspond to one of the keys in the CellpyUnits class).

        Returns (numeric):
            conversion factor (scaler)
        """
        # Delegated to cellpycore.units.calculate_scaler (#451).
        return core_units.calculate_scaler(
            self.data.raw_units[physical_property], unit
        )

    def get_converter_to_specific(
        self,
        dataset: ds.Data = None,
        value: float = None,
        from_units: CellpyUnits = None,
        to_units: CellpyUnits = None,
        mode: str = "gravimetric",
    ) -> float:
        """Convert from absolute units to specific (areal or gravimetric).

        The method provides a conversion factor that you can multiply your
        values with to get them into specific values.

        Args:
            dataset: data instance
            value: value used to scale on.
            from_units: defaults to data.raw_units.
            to_units: defaults to cellpy_units.
            mode (str): gravimetric, areal or absolute

        Returns:
            conversion factor (float). NaN if the value to scale on (mass,
            area or volume) is zero or negative, so the specific values
            become NaN instead of the load crashing (a warning is logged).

        """
        # TODO @jepe: implement handling of edge-cases
        # TODO @jepe: fix all the instrument readers (replace floats in raw_units with strings)
        # Delegated to cellpycore.units (unit plan Phase 2); the core
        # port is the extended verbatim copy, guarded by converter-parity
        # fixtures on both sides.
        if mode is None:
            return 1.0
        if dataset is None:
            dataset = self.data
        if _has_non_positive_scale(dataset, value, mode):
            return np.nan
        return core_units.get_converter_to_specific(
            data=dataset,
            value=value,
            from_units=from_units,
            to_units=to_units or self.cellpy_units,
            mode=mode,
        )

    @staticmethod
    def set_col_first(df, col_names):
        """Set selected columns first in a pandas.DataFrame.

        This function sets cols with names given in  col_names (a list) first in
        the DataFrame. The last col in col_name will come first (processed last)

        """

        column_headings = df.columns
        column_headings = column_headings.tolist()
        try:
            for col_name in col_names:
                _ = column_headings.index(col_name)
                column_headings.pop(column_headings.index(col_name))
                column_headings.insert(0, col_name)

        finally:
            df = df.reindex(columns=column_headings)

        return df

    def get_cycle_summary(self, cycles=None, rpt=None):
        """Return a copy of the cycle summary.

        With no arguments this is ``data.summary`` copied. ``cycles`` keeps
        those cycle indexes (``filter_cycles``). ``rpt`` keeps every member
        cycle of the reference performance test and adds ``rpt_name``,
        ``rpt_version``, ``rpt_block``, and ``rpt_role``. ``rpt_role`` is the
        matching role names in definition order, joined with ``+``. One row
        per summary row, not one row per role. ``cycles`` together with
        ``rpt`` raises ``ValueError``. An empty match warns and returns an
        empty frame.

        Use ``data.summary`` for the summary frame itself.
        """

        from cellpy.utils.rpt import _cycle_summary

        return _cycle_summary(self, cycles=cycles, rpt=rpt)

    # -----------internal-helpers-----------------------------------------------

    @staticmethod
    def _is_empty_array(v):
        try:
            if not v:
                return True
            else:
                return False
        except Exception:
            try:
                if v.empty:
                    return True
                else:
                    return False
            except Exception:
                if v.isnull:
                    return False
                else:
                    return True

    @staticmethod
    def _is_listtype(x):
        if isinstance(x, (list, tuple)):
            return True
        else:
            return False

    @staticmethod
    def _bounds(x):
        return externals.numpy.amin(x), externals.numpy.amax(x)

    @staticmethod
    def _roundup(x):
        n = 1000.0
        x = externals.numpy.ceil(x * n)
        x /= n
        return x

    def _rounddown(self, x):
        x = self._roundup(-x)
        x = -x
        return x

    @staticmethod
    def _reverse(x):
        x = x[::-1]
        # x = x.sort_index(ascending=True)
        return x

    def _select_y(self, x, y, points):
        # uses interpolation to select y = f(x)
        from scipy import interpolate

        min_x, max_x = self._bounds(x)
        if x[0] > x[-1]:
            # need to reverse
            x = self._reverse(x)
            y = self._reverse(y)
        f = interpolate.interp1d(y, x)
        y_new = f(points)
        return y_new

    def _select_last(self, raw):
        # this legacy method gives a set of indexes pointing to the last
        # datapoints for each cycle in the dataset (only used in the old
        # summary method and for the new summary method if use_cellpy_stat_file is True)

        c_txt = self.schema.raw.cycle_num
        d_txt = self.schema.raw.datapoint_num
        steps = []
        unique_steps = raw[c_txt].unique()
        max_step = max(raw[c_txt])
        for j in range(int(max_step)):
            if j + 1 not in unique_steps:
                _module_logger.debug(f"Warning: Cycle {j + 1} is missing!")
            else:
                last_item = max(raw.loc[raw[c_txt] == j + 1, d_txt])
                steps.append(last_item)

        last_items = raw[d_txt].isin(steps)
        return last_items

    # ----------making-summary------------------------------------------------------
    def refresh_after(self, fields=None, **kwargs):
        """Rebuild meta-dependent summary columns after editing cell metadata.

        Prefer this over a full ``make_summary()`` when only mass, electrode
        area, nominal capacity, or cycle mode changed and a summary already
        exists. Re-runs the scaled / equivalent-cycle half of the summary
        pipeline (``core.add_scaled_summary_columns``) without rebuilding the
        base cycle-end table. A mass, area, or nominal-capacity change also
        recomputes step and summary C-rates from step current and the new
        absolute nominal capacity. Falls back to ``make_summary`` when no
        summary is present.

        See ``SUMMARY_META_DEPENDENCIES`` for the meta → column map apps can
        use for messaging / UI scope.

        Args:
            fields: Meta field name(s) that changed. Accepted names and
                aliases: ``mass`` / ``active_mass``, ``active_electrode_area``
                / ``area``, ``nominal_capacity`` / ``nom_cap``, ``cycle_mode``.
                If omitted, all meta-dependent scaled columns are refreshed.
            **kwargs: Forwarded to ``make_summary`` when no summary exists yet.
                ``normalization_cycles``, ``nom_cap``, and ``nom_cap_specifics``
                are also honoured on the selective path.

        Returns:
            self (chainable).

        Raises:
            ValueError: If ``fields`` contains an unknown name.

        Examples:
            ```python
            c.mass = 0.704
            c.refresh_after("mass")
            ```
        """
        normalized = normalize_summary_meta_fields(fields)
        try:
            data = self.data
        except NoDataFound:
            _module_logger.info("Empty test (no data found)")
            return self

        summary = getattr(data, "summary", None)
        if summary is None or getattr(summary, "empty", False):
            return self.make_summary(**kwargs)

        self._refresh_scaled_summary_columns(
            normalization_cycles=kwargs.get("normalization_cycles"),
            nom_cap=kwargs.get("nom_cap"),
            nom_cap_specifics=kwargs.get("nom_cap_specifics"),
            refresh_soc=False,
        )
        if _C_RATE_REFRESH_FIELDS.intersection(normalized):
            self._refresh_c_rates()
        # After the C-rates: an RPT re-anchor re-matches on step c_rate (#1276).
        self._refresh_soc_columns_if_present()
        return self

    def _resolve_nom_cap_abs(self, data, nom_cap=None, nom_cap_specifics=None):
        """Resolve absolute nominal capacity from cell meta / overrides."""
        if nom_cap_specifics is None:
            nom_cap_specifics = self.nom_cap_specifics
        if nom_cap is None:
            nom_cap = data.nom_cap
        mass = data.mass or 1.0
        if nom_cap_specifics == "gravimetric":
            return self.nominal_capacity_as_absolute(nom_cap, mass, nom_cap_specifics)
        if nom_cap_specifics == "areal":
            return self.nominal_capacity_as_absolute(
                nom_cap, data.active_electrode_area, nom_cap_specifics
            )
        if nom_cap_specifics == "absolute":
            return self.nominal_capacity_as_absolute(nom_cap, 1.0, nom_cap_specifics)
        if nom_cap_specifics == "volumetric":
            return self.nominal_capacity_as_absolute(
                nom_cap, data.volume, nom_cap_specifics
            )
        raise ValueError(f"Unknown nom_cap_specifics: {nom_cap_specifics!r}")

    def _refresh_scaled_summary_columns(
        self,
        normalization_cycles=None,
        nom_cap=None,
        nom_cap_specifics=None,
        refresh_soc=True,
    ):
        """Recompute meta-dependent summary columns in place."""
        self._guard_mixed_cycle_modes()
        data = self.data
        specifics = ["gravimetric", "areal", "absolute"]
        nom_cap_abs = self._resolve_nom_cap_abs(
            data, nom_cap=nom_cap, nom_cap_specifics=nom_cap_specifics
        )
        specific_conversion_factors = {
            mode: self.get_converter_to_specific(
                dataset=data, mode=mode, to_units=self.cellpy_units
            )
            for mode in specifics
        }
        data = self.core.add_scaled_summary_columns(
            data,
            nom_cap_abs=nom_cap_abs,
            normalization_cycles=normalization_cycles,
            specifics=specifics,
            specific_conversion_factors=specific_conversion_factors,
        )
        self.data = data
        if refresh_soc:
            self._refresh_soc_columns_if_present()
        self._refresh_step_ir_if_present()
        return data

    def _refresh_step_ir_if_present(self):
        """Rebuild opt-in step-jump IR columns when the step table already has them."""
        from cellpy.utils.step_ir import STEP_IR_START

        steps = getattr(self.data, "steps", None)
        if steps is None or getattr(steps, "empty", True):
            return
        if STEP_IR_START not in getattr(steps, "columns", ()):
            return
        try:
            self.add_step_ir()
        except Exception as exc:  # pragma: no cover - defensive
            _module_logger.warning("refresh_after: could not rebuild step IR columns: %s", exc)

    def _refresh_soc_columns_if_present(self):
        """Rebuild opt-in SOC columns after nom_cap / summary scale changes."""
        from cellpy.utils import soc as soc_mod

        summary = getattr(self.data, "summary", None)
        if summary is None or getattr(summary, "empty", True):
            return
        if soc_mod.SOC_END not in summary.columns:
            return
        meta = getattr(self.data, "meta_test_dependent", None)
        anchor = soc_mod.ANCHOR_FIRST_FULL_STATE
        carry = False
        kwargs = {}
        if meta is not None:
            stored = getattr(meta, soc_mod.SOC_META_ANCHOR, None)
            if stored:
                # Stored value may be a resolved label like
                # "first_full_state:cycle_row=1:target_ah=0"; keep the policy name.
                # A numeric anchor is stored as "explicit:<Ah>": rebuild the number.
                policy, _, rest = str(stored).partition(":")
                anchor = policy
                if policy == soc_mod.ANCHOR_EXPLICIT_PREFIX:
                    try:
                        anchor = float(rest)
                    except ValueError:
                        _module_logger.warning(
                            "refresh_after: unreadable numeric SOC anchor %r; using %s",
                            stored,
                            soc_mod.ANCHOR_FIRST_FULL_STATE,
                        )
                        anchor = soc_mod.ANCHOR_FIRST_FULL_STATE
            stored_carry = getattr(meta, soc_mod.SOC_META_CARRY, None)
            if isinstance(stored_carry, bool):
                carry = stored_carry
            stored_reanchor = getattr(meta, soc_mod.SOC_META_REANCHOR, None)
            if stored_reanchor:
                kwargs["reanchor"] = soc_mod.ReanchorSettings.from_json(str(stored_reanchor))
            stored_order = getattr(meta, soc_mod.SOC_META_CYCLE_ORDER, None)
            if isinstance(stored_order, str) and stored_order:
                kwargs["cycle_order"] = stored_order
            stored_fraction = getattr(meta, soc_mod.SOC_META_DEEP_FRACTION, None)
            if isinstance(stored_fraction, (int, float)) and not isinstance(stored_fraction, bool):
                kwargs["deep_discharge_fraction"] = float(stored_fraction)
        try:
            self.add_soc(anchor=anchor, carry_across_tests=carry, **kwargs)
        except Exception as exc:  # pragma: no cover - defensive
            _module_logger.warning("refresh_after: could not rebuild SOC columns: %s", exc)

    def _refresh_c_rates(self):
        """Recompute step and summary C-rates from the current absolute capacity.

        Matches ``make_summary``: step ``c_rate`` is
        ``abs(round(current_mean / nom_cap_abs, DIGITS_C_RATE))``, and the
        summary charge / discharge columns take the first step of that type
        in each cycle, scaled by the raw-current → cellpy-current factor.
        The summary copy does not divide by nominal capacity again.
        """
        data = self.data
        steps = getattr(data, "steps", None)
        summary = getattr(data, "summary", None)
        if steps is None or summary is None:
            return data
        if getattr(steps, "empty", True) or getattr(summary, "empty", True):
            return data

        sh = self.schema.steps
        ch = self.schema.summary
        try:
            current_col = sh.current_mean
            rate_col = sh.c_rate
            type_col = sh.step_type
            step_cycle = sh.cycle_num
        except AttributeError:
            _module_logger.debug("refresh_after: step schema has no C-rate columns")
            return data
        if current_col not in steps.columns or type_col not in steps.columns:
            _module_logger.debug(
                "refresh_after: steps missing %s or %s; skipping C-rate refresh",
                current_col,
                type_col,
            )
            return data

        nom_cap_abs = self._resolve_nom_cap_abs(data)
        if nom_cap_abs in (None, 0) or not np.isfinite(nom_cap_abs):
            _module_logger.warning(
                "refresh_after: absolute nominal capacity is %r; skipping C-rate refresh",
                nom_cap_abs,
            )
            return data

        steps[rate_col] = (steps[current_col] / nom_cap_abs).round(DIGITS_C_RATE).abs()

        try:
            raw_current = data.raw_units["current"]
        except (KeyError, TypeError):
            raw_current = None
        if raw_current:
            factor = core_units.calculate_current_conversion_factor(
                raw_current, to_units=self.cellpy_units
            )
        else:
            factor = 1.0

        step_keys = [step_cycle]
        summary_keys = [ch.cycle_num]
        if sh.test_id in steps.columns and ch.test_id in summary.columns:
            step_keys = [sh.test_id, step_cycle]
            summary_keys = [ch.test_id, ch.cycle_num]

        for step_type, out_name in (
            ("charge", ch.charge_c_rate),
            ("discharge", ch.discharge_c_rate),
        ):
            if out_name not in summary.columns:
                continue
            subset = steps.loc[steps[type_col] == step_type]
            if subset.empty:
                summary[out_name] = np.nan
                continue
            first = subset.drop_duplicates(subset=step_keys, keep="first")
            if len(summary_keys) == 1:
                lookup = first.set_index(step_keys[0])[rate_col].to_dict()
                mapped = summary[summary_keys[0]].map(lookup).to_numpy()
            else:
                lookup = first.set_index(step_keys)[rate_col].to_dict()
                keys = list(zip(*(summary[key].tolist() for key in summary_keys)))
                mapped = np.array(
                    [lookup.get(key, np.nan) for key in keys], dtype=float
                )
            summary[out_name] = mapped * factor
        return data

    def make_summary(
        self,
        find_ir=False,
        calculate_ir=False,
        calculate_energy=False,
        find_end_voltage=True,
        use_cellpy_stat_file=None,
        ensure_step_table=True,
        remove_duplicates=True,
        normalization_cycles=None,
        nom_cap=None,
        nom_cap_specifics=None,
        create_copy=False,
        exclude_step_types=None,
        **kwargs,
    ):
        """Convenience function that makes a summary of the cycling data.

        After editing mass / area / nominal capacity / cycle mode on a cell
        that already has a summary, prefer ``refresh_after(...)`` over a full
        rebuild when only those meta-dependent columns need updating.

        Args:
            find_ir (bool): if True, copy the tester's internal resistance into
                ``ir_charge`` / ``ir_discharge``.
            calculate_ir (bool): if True, estimate internal resistance from the
                potential jump between a charge or discharge and the
                neighbouring rest (Ohm's law) and add ``ir_start`` / ``ir_end``
                on the step table plus ``ir_start_charge`` /
                ``ir_end_charge`` / ``ir_start_discharge`` /
                ``ir_end_discharge`` (and the relaxation / open-circuit
                potentials) on the summary. Default False, so a normal summary
                is unchanged. Independent of ``find_ir``. See
                ``CellpyCell.add_step_ir``.
            calculate_energy (bool): if True, add per-cycle energy,
                capacity-weighted mean voltages (E/Q), energy and voltage
                efficiency and the voltage hysteresis to the summary. Default
                False, so a normal summary is unchanged. See
                ``CellpyCell.add_energy_columns``.
            find_end_voltage (bool): if True, the end voltage will be calculated.
            use_cellpy_stat_file (bool): if True, the summary will be made from
                the cellpy_stat file (soon to be deprecated).
            ensure_step_table (bool): if True, the step-table will be made if it does not exist.
            remove_duplicates (bool): if True, duplicates will be removed from the summary.
            normalization_cycles (int or list of int): cycles to use for normalization.
            nom_cap (float or str): nominal capacity (if None, the nominal capacity from the data will be used).
            nom_cap_specifics (str): gravimetric, areal, or volumetric.
            create_copy (bool): if True, a copy of the cellpy object will be returned.
            exclude_step_types (list of str): step-type *prefixes* whose capacity
                contributions are excluded from the summary.
                E.g. ``["cv_"]`` matches ``cv_charge`` and ``cv_discharge``; the
                capacity gained during the excluded steps is subtracted per cycle
                from the cycle-end charge/discharge capacities before derived
                columns (coulombic efficiency, losses, cumulated and specific
                columns) are computed — a summary "as if those steps never
                happened". Replaces the removed selector-based exclusion.
            **kwargs: additional keyword arguments sent to internal method (check source for info).

        Returns:
            cellpy.CellpyData: cellpy object with the summary added to it.

        Examples:
            ```python
            c.make_step_table()   # the summary is built on the step table
            c.make_summary()
            ```
        """
        # TODO: @jepe  - make it is possible to update only new data by implementing
        #  from_cycle (only calculate summary from a given cycle number).
        #  Probably best to keep the old summary and make
        #  a new one for the rest, then use pandas.concat to merge them.
        #  Might have to create the cumulative cols etc after merging?

        # first - check if we need some "instrument-specific" prms
        if ensure_step_table is None:
            ensure_step_table = self.ensure_step_table

        if use_cellpy_stat_file is None:
            use_cellpy_stat_file = config.reader.use_cellpy_stat_file
            _module_logger.debug("using use_cellpy_stat_file from prms")
            _module_logger.debug(f"use_cellpy_stat_file: {use_cellpy_stat_file}")

        txt = "creating summary for file "
        try:
            test = self.data
        except NoDataFound:
            _module_logger.info("Empty test (no data found)")
            return

        self._guard_mixed_cycle_modes()

        if isinstance(test.loaded_from, (list, tuple)):
            for f in test.loaded_from:
                txt += f"{f}\n"
        else:
            txt += str(test.loaded_from)

        _module_logger.debug(txt)

        data = self._make_summary(
            find_ir=find_ir,
            calculate_ir=calculate_ir,
            calculate_energy=calculate_energy,
            find_end_voltage=find_end_voltage,
            use_cellpy_stat_file=use_cellpy_stat_file,
            ensure_step_table=ensure_step_table,
            remove_duplicates=remove_duplicates,
            normalization_cycles=normalization_cycles,
            nom_cap=nom_cap,
            nom_cap_specifics=nom_cap_specifics,
            create_copy=create_copy,
            exclude_step_types=exclude_step_types,
            **kwargs,
        )
        if create_copy:
            other = copy.deepcopy(self)
            other.data = data
            return other
        else:
            # TODO: check if anything is using this feature (returning self), if not, remove it.
            return self

    def _make_summary(
        self,
        mass=None,
        nom_cap=None,
        nom_cap_specifics=None,
        update_mass=False,
        select_columns=True,
        find_ir=True,
        calculate_ir=False,
        calculate_energy=False,
        find_end_voltage=False,
        ensure_step_table=True,
        remove_duplicates=True,
        sort_my_columns=True,
        use_cellpy_stat_file=False,
        normalization_cycles=None,
        create_copy=True,
        exclude_step_types=None,
        **kwargs,
    ):
        # ---------------- discharge loss --------------------------------------
        # Assume that both charge and discharge is defined as positive.
        # The gain for cycle n (compared to cycle n-1)
        # is then cap[n] - cap[n-1]. The loss is the negative of gain.
        # discharge loss = discharge_cap[n-1] - discharge_cap[n]

        # ---------------- charge loss -----------------------------------------
        # charge loss = charge_cap[n-1] - charge_cap[n]

        # --------- shifted capacities ------------------------------------------
        #  as defined by J. Dahn et al.
        # Note! Should double-check this (including checking
        # if it is valid in cathode mode).

        # --------- relative irreversible capacities -----------------------------
        #  as defined by Gauthier et al.
        # RIC = discharge_cap[n-1] - charge_cap[n] /  charge_cap[n-1]
        # RIC_SEI = discharge_cap[n] - charge_cap[n-1] / charge_cap[n-1]
        # RIC_disconnect = charge_cap[n-1] - charge_cap[n] / charge_cap[n-1]

        # --------- notes --------------------------------------------------------
        # @jepe 2022.09.11: trying to use .assign from now on
        #   as it is recommended (but this will likely increase memory usage)

        for k in kwargs:
            if cell_type := kwargs.get("cell_type", None):
                self.cycle_mode = cell_type.lower()
            else:
                warnings.warn(f"Unknown keyword argument: {k}")

        # TODO: add this to arguments and possible prms:
        if nom_cap_specifics is None:
            nom_cap_specifics = self.nom_cap_specifics
        specifics = ["gravimetric", "areal", "absolute"]
        # Polars Phase A (#457): keys live in columns, never in an index.
        cycle_index_as_index = False
        time_00 = time.time()
        _module_logger.debug("start making summary")

        if create_copy:
            data = copy.deepcopy(self.data)
        else:
            data = self.data

        if not mass:
            mass = data.mass or 1.0
        else:
            if update_mass:
                data.mass = mass

        if use_cellpy_stat_file:
            warnings.warn(
                "using cellpy 'statfile' - this feature is not properly supported anymore"
            )

        if nom_cap is None:
            nom_cap = data.nom_cap

        _module_logger.info(f"Using the following nominal capacity: {nom_cap}")

        # cellpy has historically assumed that the nominal capacity (nom_cap) is specific gravimetric
        # (i.e. in units of for example mAh/g), but now we need it in absolute units (e.g. Ah). The plan
        # is to set stuff like this during initiation of the cell (but not yet)

        # generating absolute nominal capacity (this should be refactored):
        if nom_cap_specifics == "gravimetric":
            nom_cap_abs = self.nominal_capacity_as_absolute(
                nom_cap, mass, nom_cap_specifics
            )
        elif nom_cap_specifics == "areal":
            nom_cap_abs = self.nominal_capacity_as_absolute(
                nom_cap, data.active_electrode_area, nom_cap_specifics
            )
        elif nom_cap_specifics == "absolute":
            nom_cap_abs = self.nominal_capacity_as_absolute(
                nom_cap, 1.0, nom_cap_specifics
            )

        # TODO: this will break because cell.volume (data.volume) is not set yet
        elif nom_cap_specifics == "volumetric":
            nom_cap_abs = self.nominal_capacity_as_absolute(
                nom_cap, data.volume, nom_cap_specifics
            )

        else:
            nom_cap_abs = self.nominal_capacity_as_absolute(
                nom_cap, mass, nom_cap_specifics
            )

        # ensuring that a step table exists:
        if ensure_step_table:
            _module_logger.debug("ensuring existence of step-table")
            if not data.has_steps:
                _module_logger.debug("dataset.step_table_made is not True")
                _module_logger.info("running make_step_table")

                # update nom_cap in case it is given as argument to make_summary:
                data.nom_cap = nom_cap
                self.make_step_table()

        if not self.data.raw.index.is_unique:
            warnings.warn(f"{self.cell_name}: index is not unique for raw data")
            if remove_duplicates:
                _module_logger.debug("removing duplicates before making summary")
                self.data.raw = self.data.raw[
                    ~self.data.raw.index.duplicated(keep="first")
                ]
            else:
                warnings.warn(
                    "You should remove the duplicates before making summary. For example using"
                    "c.data.raw = c.data.raw[~raw.index.duplicated(keep='first')]"
                )

        # cellpy-core seam: delegate the per-cycle summary pipeline to the ds.
        # ``make_core_summary`` builds the base summary (cycle-end selection +
        # index reset + column pruning) and the absolute / IR / end-voltage /
        # C-rate columns; ``add_scaled_summary_columns`` adds the meta-dependent
        # (equivalent-cycle and gravimetric/areal/absolute) columns. cellpy keeps
        # the nominal-capacity resolution, step-table/dedup handling above and
        # the column sort / index post-processing below.
        # cellpy-core takes unit conversions by value: cellpy (the consumer, which
        # owns cellpy_units and pint) computes the factors and passes them in, so
        # the core summary engine needs no pint.
        current_conversion_factor = core_units.calculate_current_conversion_factor(
            data.raw_units["current"], to_units=self.cellpy_units
        )
        specific_conversion_factors = {
            mode: self.get_converter_to_specific(
                dataset=data, mode=mode, to_units=self.cellpy_units
            )
            for mode in specifics
        }
        data = self.core.make_core_summary(
            data,
            find_ir=find_ir,
            find_end_voltage=find_end_voltage,
            select_columns=select_columns,
            current_conversion_factor=current_conversion_factor,
            exclude_step_types=exclude_step_types,
        )
        data = self.core.add_scaled_summary_columns(
            data,
            nom_cap_abs=nom_cap_abs,
            normalization_cycles=normalization_cycles,
            specifics=specifics,
            specific_conversion_factors=specific_conversion_factors,
        )
        if calculate_ir:
            from cellpy.utils.step_ir import add_step_ir_frames

            data.steps, data.summary = add_step_ir_frames(data.steps, data.summary, **self._step_ir_scales())
        if calculate_energy:
            data.summary, _ = self._energy_frames(data, exclude_step_types=exclude_step_types)

        if sort_my_columns:
            if self.native_schema:
                # #511 opt-in: the legacy first-column names do not exist on the
                # native summary; keep the engine's column order.
                _module_logger.debug("native path: skipping legacy column sort")
            else:
                _module_logger.debug("sorting columns")
                new_first_col_list = [
                    "date_time",
                    self.schema.raw.test_time,
                    self.schema.raw.datapoint_num,
                    self.schema.raw.cycle_num,
                ]
                data.summary = self.set_col_first(data.summary, new_first_col_list)

        if cycle_index_as_index:
            index_col = self.schema.summary.cycle_num
            try:
                data.summary.set_index(index_col, inplace=True)
            except KeyError:
                _module_logger.debug("Setting cycle_index as index failed")

        _module_logger.debug(f"(dt: {(time.time() - time_00):4.2f}s)")
        return data

    def add_step_ir(self) -> "CellpyCell":
        """Estimate internal resistance from the rest-to-step potential jump.

        Writes ``ir_start`` and ``ir_end`` on charge and discharge rows of the
        step table (including CV and taper labels), plus the first and last
        potential of the following rest. ``ir_start`` / ``ir_end`` are in
        ohms whatever the loader's raw units; the potentials stay in the step
        table's raw voltage unit. Projects those onto the summary as
        ``ir_start_charge``, ``ir_end_charge``, ``ir_start_discharge``,
        ``ir_end_discharge``, and the matching relaxation and open-circuit
        potentials. Does not change ``ir_charge`` / ``ir_discharge``.

        A normal ``make_summary()`` does not do this. Pass
        ``calculate_ir=True`` (or ``summary_kwargs={"calculate_ir": True}`` to
        ``cellpy.get``) to run it at the end of a summary rebuild.
        ``make_step_table()`` drops the step columns; call this again afterwards.
        ``refresh_after`` rebuilds the summary columns when the step columns
        are already present.

        Returns:
            self (chainable).

        Raises:
            ValueError: If the step table is missing or lacks the columns the
                estimate needs.
        """
        from cellpy.utils.step_ir import add_step_ir_frames

        try:
            data = self.data
        except NoDataFound:
            _module_logger.info("add_step_ir: empty test (no data found)")
            return self

        steps = getattr(data, "steps", None)
        summary = getattr(data, "summary", None)
        data.steps, data.summary = add_step_ir_frames(steps, summary, **self._step_ir_scales())
        _module_logger.debug("add_step_ir: wrote step-jump IR columns")
        return self

    def _step_ir_scales(self) -> dict:
        """Factors from the step table's raw potential and current to V and A.

        The step table keeps the tester's raw units, so the step-jump IR
        needs these to come out in ohms for every loader (#1289).
        """
        return {
            "voltage_scale": self.unit_scaler_from_raw("V", "voltage"),
            "current_scale": self.unit_scaler_from_raw("A", "current"),
        }

    def add_energy_columns(self, exclude_step_types=None, max_dt=None) -> "CellpyCell":
        """Add per-cycle energy and capacity-weighted mean voltages to the summary.

        Adds ``charge_energy`` / ``discharge_energy`` (raw energy unit),
        ``potential_charge_mean_cw`` / ``potential_discharge_mean_cw`` (E/Q,
        V), ``energy_efficiency`` and ``voltage_efficiency`` (discharge over
        charge, %, for every ``cycle_mode``), and ``potential_hysteresis_cw``
        (V). Uses the raw energy counters when there are any, otherwise
        integrates V dQ from the raw rows. See `cellpy.utils.energy` for the
        definitions.

        A normal ``make_summary()`` does not do this. Pass
        ``calculate_energy=True`` (or ``summary_kwargs={"calculate_energy":
        True}`` to ``cellpy.get``) to run it as part of a summary rebuild.

        Args:
            exclude_step_types: Step-type prefixes to leave out. Use the same
                value you gave ``make_summary``.
            max_dt: Longest interval (s) under current allowed in the
                integral fallback before the cycle becomes NaN (default 300).

        Returns:
            self (chainable).
        """
        try:
            data = self.data
        except NoDataFound:
            _module_logger.info("add_energy_columns: empty test (no data found)")
            return self
        data.summary, _ = self._energy_frames(data, exclude_step_types=exclude_step_types, max_dt=max_dt)
        return self

    def _energy_frames(self, data, exclude_step_types=None, max_dt=None):
        from cellpy.utils.energy import DEFAULT_MAX_DT, add_energy_frames

        summary, source = add_energy_frames(
            data.raw,
            getattr(data, "steps", None),
            data.summary,
            charge_to_ah=self.unit_scaler_from_raw("Ah", "charge"),
            energy_to_wh=self.unit_scaler_from_raw("Wh", "energy"),
            voltage_to_v=self.unit_scaler_from_raw("V", "voltage"),
            current_to_a=self.unit_scaler_from_raw("A", "current"),
            time_to_s=self.unit_scaler_from_raw("s", "time"),
            exclude_step_types=exclude_step_types,
            max_dt=DEFAULT_MAX_DT if max_dt is None else max_dt,
        )
        _module_logger.info(f"energy columns: computed from the raw {source}")
        data.summary_extra_options["energy"] = {"exclude_step_types": exclude_step_types, "max_dt": max_dt}
        return summary, source

    def reset_counters_at(
        self,
        cuts,
        columns=("discharge",),
        refresh=True,
        summary_kwargs=None,
    ) -> "CellpyCell":
        """Restart the raw capacity and energy counters at caller-named steps.

        For schedules that loop many steps inside one cycle and never reset
        the cumulative counter, so the cycle's capacity reads as the gross
        throughput of the loop (#1297). At the first row of each named step
        the counters of the chosen directions restart at 0: the value just
        before the cut is subtracted from that row to the end of the cycle.
        The cycle total is then the increments after the last cut.

        The raw columns are rewritten in place. The cuts are stored in
        ``c.data.counter_resets`` and saved in the ``.cellpy`` file. Loading
        the raw file again does not apply them; use
        `apply_counter_resets` with the stored list. Every call that changes
        values emits a `cellpy.utils.counter_resets.CounterResetWarning`
        naming the cycles, the steps cut and the change in the cycle totals.

        Args:
            cuts: ``(test_id, cycle_num, step_num)`` tuples, or
                ``(test_id, cycle_num, step_num, visit)`` to cut only the
                n-th visit (from 1) of a step that repeats in the cycle.
                Without ``visit`` every visit of the step is cut.
                ``test_id`` is the raw frame's ``test_id`` (0 for a single
                test).
            columns: ``"charge"``, ``"discharge"`` or both. Capacity and
                energy of a direction are cut together.
            refresh: Rebuild the step table and summary afterwards (default
                True).
            summary_kwargs: Keyword arguments for ``make_summary`` when
                ``refresh`` is True.

        Returns:
            self (chainable).

        Raises:
            ValueError: When a cut names no raw rows.

        Examples:
            >>> c.reset_counters_at(cuts=[(1, 6, 269)], columns=("discharge",))
        """
        from cellpy.utils.counter_resets import make_cuts

        return self._apply_cuts(make_cuts(cuts, columns), refresh=refresh, summary_kwargs=summary_kwargs)

    def apply_counter_resets(self, records, refresh=True, summary_kwargs=None) -> "CellpyCell":
        """Apply stored counter resets, for example after reloading from raw.

        Args:
            records: A list as stored in ``c.data.counter_resets`` (or in
                ``meta.json`` of a saved file).
            refresh: Rebuild the step table and summary afterwards.
            summary_kwargs: Keyword arguments for ``make_summary``.

        Returns:
            self (chainable).

        Examples:
            >>> stored = cellpy.get("cell.cellpy").data.counter_resets
            >>> c = cellpy.get("raw.csv", instrument="pec_csv")
            >>> c.apply_counter_resets(stored)
        """
        from cellpy.utils.counter_resets import CounterCut

        cuts = [CounterCut.from_record(record) for record in records]
        return self._apply_cuts(cuts, refresh=refresh, summary_kwargs=summary_kwargs)

    def _apply_cuts(self, cuts, refresh, summary_kwargs) -> "CellpyCell":
        from cellpy.utils.counter_resets import reset_counters_frame, warn_about_changes

        if not cuts:
            return self
        data = self.data
        data.raw, report = reset_counters_frame(data.raw, cuts)
        data.counter_resets = list(data.counter_resets or []) + [cut.to_record() for cut in cuts]
        warn_about_changes(report, stacklevel=4)
        if refresh:
            self.make_step_table()
            self.make_summary(**(summary_kwargs or {}))
        return self

    def add_soc(
        self,
        *,
        reference: str = "nominal",
        anchor: Optional[Union[str, float]] = None,
        deep_discharge_fraction: float = 0.85,
        cycle_order: str = "discharge_then_charge",
        nom_cap: Optional[float] = None,
        nom_cap_specifics: Optional[str] = None,
        carry_across_tests: bool = False,
        reanchor=None,
        reanchor_state: Optional[str] = None,
        reanchor_fraction: float = 0.85,
        reanchor_reference: str = "nominal",
        reanchor_window: int = 3,
        reanchor_min_gap: int = 1,
        reanchor_rpt_role: str = "capacity",
    ) -> "CellpyCell":
        """Add derived SOC and Ah-balance columns to the summary (opt-in).

        Coulomb-counts per-cycle ``charge_capacity - discharge_capacity`` into
        a running Ah balance, divides by absolute nominal capacity, and writes
        unclamped percent SOC. The balance resets per ``test_id`` unless
        ``carry_across_tests`` is true. Default ``make_summary`` does **not**
        add these columns.

        Args:
            reference: Capacity reference. Only ``"nominal"`` is supported in
                this MVP.
            anchor: Absolute SOC anchor. Default ``"first_full_state"``: the
                first cycle whose discharge is about one nominal capacity
                (capacity-check deep discharge) sets Ah balance to empty
                (0 Ah) after that discharge, then counting continues.
                Alternatives: ``"empty_at_start"``, ``"full_at_start"``,
                ``"first_empty"``,                 ``"none"`` / ``"relative"``, or a numeric
                start-of-window Ah balance. A number is the Ah at the first
                row of the window and is the manual override for a known
                starting state of charge (for a cell kept separate, pass the
                previous cell's last ``ah_balance_end``).
            carry_across_tests: When true, one Ah window in summary row order
                across every ``test_id``, anchored once. A later capacity
                check does not re-zero. Default false (campaign merges reset).
                Continuation of one test is already a single ``test_id``;
                this flag does not change that path or the raw capacity
                columns.
            deep_discharge_fraction: Fraction of ``nom_cap`` that counts as
                the first deep discharge for ``first_full_state``.
            cycle_order: ``"discharge_then_charge"`` (default) or
                ``"charge_then_discharge"`` — used for mid-cycle empty
                anchoring and Ah max/min within a cycle.
            nom_cap / nom_cap_specifics: Optional overrides for resolving
                absolute nominal capacity (same semantics as ``make_summary``).
            reanchor: Opt-in re-anchoring (#1276); default ``None`` anchors
                once per window, as before. Resets the Ah balance at more
                than one point so a long (carried) campaign does not drift:

                - ``"deep_discharge"``: empty after the discharge block of
                  every cycle whose discharge is at least
                  ``reanchor_fraction`` of the reference.
                - ``"full_charge"``: full (nominal) after the charge block of
                  every cycle whose charge passes the same test.
                - ``[(test_id, cycle), ...]``: only those cycles
                  (``(None, cycle)`` when the summary has no ``test_id``).
                  Bare cycle numbers are refused: campaign merges with
                  ``renumber_cycles=False`` repeat them across tests.
                - an RPT recipe: a ``ReferencePerformanceTest``, ``"rpt"``
                  (the config default recipe) or ``"rpt:<name>"``. Resolved
                  with ``find_rpt_blocks``; anchors at
                  ``(block.test_id, block.roles[reanchor_rpt_role])``, the
                  last ``capacity`` cycle of each block. RPT rate matching
                  reads step ``c_rate`` from the cell's nominal capacity, so
                  set the nominal on the cell (and ``refresh_after``) rather
                  than through ``nom_cap=`` here (a differing override warns).
                - a ``cellpy.utils.soc.ReanchorSettings``: used as is.

                Each re-anchor writes ``ah_balance_reanchor_offset`` (Ah): the
                running count at the anchor point minus the target (positive
                when the count ran high), NaN on other rows. Works with and
                without ``carry_across_tests``. The settings are stored in the
                cell meta (``soc_reanchor``) and reused by
                ``refresh_after("nominal_capacity")``; a direct ``add_soc``
                call uses its own arguments. With full-depth ageing cycles
                every cycle re-anchors; ``reanchor_min_gap`` or explicit
                pairs / RPT thin that out.
            reanchor_state: ``"empty"`` or ``"full"`` at each anchor. Default
                ``full`` for ``"full_charge"``, ``empty`` otherwise.
            reanchor_fraction: Detector threshold fraction (default 0.85).
            reanchor_reference: ``"nominal"`` (fixed), ``"previous"`` (last
                detected capacity) or ``"rolling"`` (median of the last
                ``reanchor_window`` detected capacities). The fade-aware
                ones use nominal for the first detection only, so a faded
                cell keeps re-anchoring.
            reanchor_window: Size of the ``"rolling"`` median (default 3).
            reanchor_min_gap: Minimum distance in summary rows between two
                detected anchors (default 1: every hit).
            reanchor_rpt_role: RPT role whose chosen cycle is the anchor
                (default ``"capacity"``).

        Returns:
            self (chainable).

        Raises:
            ValueError: If ``reference`` is not ``"nominal"``, the summary is
                missing, or ``nom_cap_abs`` cannot be resolved to a positive Ah.
        """
        from cellpy.utils import soc as soc_mod

        # As given, so that update() can make the columns again (#1433).
        options = {
            "reference": reference,
            "anchor": anchor,
            "deep_discharge_fraction": deep_discharge_fraction,
            "cycle_order": cycle_order,
            "nom_cap": nom_cap,
            "nom_cap_specifics": nom_cap_specifics,
            "carry_across_tests": carry_across_tests,
            "reanchor": reanchor,
            "reanchor_state": reanchor_state,
            "reanchor_fraction": reanchor_fraction,
            "reanchor_reference": reanchor_reference,
            "reanchor_window": reanchor_window,
            "reanchor_min_gap": reanchor_min_gap,
            "reanchor_rpt_role": reanchor_rpt_role,
        }

        if reference != "nominal":
            raise ValueError(
                f"add_soc: only reference='nominal' is supported in this MVP "
                f"(got {reference!r})"
            )

        try:
            data = self.data
        except NoDataFound:
            _module_logger.info("add_soc: empty test (no data found)")
            return self

        summary = getattr(data, "summary", None)
        if summary is None or getattr(summary, "empty", True):
            raise ValueError("add_soc: summary is empty; run make_summary() first")

        nom_cap_abs = self._resolve_nom_cap_abs(
            data, nom_cap=nom_cap, nom_cap_specifics=nom_cap_specifics
        )
        if nom_cap_abs is None or not np.isfinite(nom_cap_abs) or nom_cap_abs <= 0:
            raise ValueError(
                f"add_soc: need a positive absolute nominal capacity "
                f"(got {nom_cap_abs!r})"
            )

        # Summary base capacities are in raw charge units; Ah-balance columns
        # are always Ah. nom_cap_abs from cellpy is in the same capacity unit
        # family as the frames being divided for EFC — convert both to Ah.
        raw_charge_unit = getattr(data.raw_units, "charge", None) or data.raw_units.get(
            "charge", "Ah"
        )
        to_ah = self.unit_scaler_from_raw("Ah", "charge")
        # unit_scaler_from_raw(target, property) scales FROM raw TO target.
        # Capacities (raw units) * to_ah → Ah. nom_cap_abs is already in the
        # unit used with those capacities for EFC (typically raw charge unit
        # when nom_cap_specifics='absolute' with matching units). Scale nom
        # the same way as the capacity columns.
        nom_cap_ah = float(nom_cap_abs) * float(to_ah)

        cyc = self.schema.summary
        charge_col = cyc.charge_capacity
        discharge_col = cyc.discharge_capacity
        test_id_col = getattr(cyc, "test_id", "test_id")

        # Cycle index may be the DataFrame index after make_summary.
        working = summary
        index_is_cycle = cyc.cycle_num not in summary.columns
        if index_is_cycle:
            working = summary.reset_index()

        settings = soc_mod.resolve_reanchor(
            reanchor,
            state=reanchor_state,
            fraction=reanchor_fraction,
            reference=reanchor_reference,
            window=reanchor_window,
            min_gap=reanchor_min_gap,
            rpt_role=reanchor_rpt_role,
        )
        summary_reanchor = settings
        if settings is not None and settings.mode == soc_mod.REANCHOR_RPT:
            if nom_cap is not None or nom_cap_specifics is not None:
                cell_nom = self._resolve_nom_cap_abs(data)
                if cell_nom is None or not np.isclose(float(cell_nom), float(nom_cap_abs)):
                    warnings.warn(
                        "add_soc: the RPT recipe is matched on step c_rate from the cell's "
                        f"nominal capacity ({cell_nom!r}), but SoC uses nom_cap={nom_cap_abs!r}. "
                        "Set the nominal capacity on the cell and refresh_after('nominal_capacity') "
                        "so both use the same value.",
                        UserWarning,
                        stacklevel=2,
                    )
            import dataclasses

            summary_reanchor = dataclasses.replace(
                settings,
                mode=soc_mod.REANCHOR_EXPLICIT,
                pairs=self._soc_rpt_pairs(settings),
            )

        updated = soc_mod.add_soc_to_summary(
            working,
            nom_cap_ah=nom_cap_ah,
            charge_col=charge_col,
            discharge_col=discharge_col,
            test_id_col=test_id_col,
            anchor=anchor,
            deep_discharge_fraction=deep_discharge_fraction,
            to_ah_factor=to_ah,
            cycle_order=cycle_order,
            carry_across_tests=carry_across_tests,
            reanchor=summary_reanchor,
            cycle_col=cyc.cycle_num,
        )

        if index_is_cycle and cyc.cycle_num in updated.columns:
            updated = updated.set_index(cyc.cycle_num)
            # Drop a leftover index column name clash if reset_index named it.
            if updated.index.name == cyc.cycle_num and cyc.cycle_num in updated.columns:
                updated = updated.drop(columns=[cyc.cycle_num])

        data.summary = updated
        data.summary_extra_options["soc"] = options

        # Record how SOC was derived (best-effort; meta box may be a plain object).
        resolved_anchor = updated.attrs.get(
            "soc_anchor_resolved",
            soc_mod._resolve_anchor_name(anchor),
        )
        meta = getattr(data, "meta_test_dependent", None)
        if meta is not None:
            try:
                setattr(meta, soc_mod.SOC_META_REFERENCE, "nominal")
                setattr(meta, soc_mod.SOC_META_ANCHOR, resolved_anchor)
                setattr(meta, soc_mod.SOC_META_NOM_CAP_AH, nom_cap_ah)
                setattr(meta, soc_mod.SOC_META_CARRY, bool(carry_across_tests))
                setattr(meta, soc_mod.SOC_META_REANCHOR, settings.to_json() if settings else None)
                setattr(meta, soc_mod.SOC_META_CYCLE_ORDER, cycle_order)
                setattr(meta, soc_mod.SOC_META_DEEP_FRACTION, float(deep_discharge_fraction))
            except Exception:
                _module_logger.debug("add_soc: could not store SOC meta on cell", exc_info=True)

        _module_logger.debug(
            "add_soc: added %s (nom_cap_ah=%s, raw_charge_unit=%s, anchor=%s, "
            "carry_across_tests=%s, reanchor=%s)",
            list(soc_mod.SOC_SUMMARY_COLUMNS),
            nom_cap_ah,
            raw_charge_unit,
            resolved_anchor,
            carry_across_tests,
            settings.to_dict() if settings else None,
        )
        return self

    def _soc_rpt_pairs(self, settings):
        """``(test_id, cycle)`` anchors from an RPT recipe (``add_soc(reanchor=...)``)."""
        from collections.abc import Mapping

        from cellpy.utils.rpt import ReferencePerformanceTest, find_rpt_blocks, resolve_rpt

        source = settings.rpt
        if isinstance(source, Mapping):
            recipe = ReferencePerformanceTest.from_dict(source)
        else:
            recipe = resolve_rpt(str(source))
        role = settings.rpt_role
        if role not in {r.name for r in recipe.roles}:
            raise ValueError(
                f"add_soc: RPT {recipe.name!r} has no role {role!r} "
                f"(roles: {[r.name for r in recipe.roles]})"
            )
        blocks = find_rpt_blocks(self, recipe)
        return tuple((block.test_id, block.roles[role]) for block in blocks if role in block.roles)

    def add_to_summary(
        self,
        column: str,
        method: str = "last",
        new_name: Optional[str] = None,
    ) -> "CellpyCell":
        """Augment the summary frame with one value per cycle pulled from raw.

        For every cycle present in ``self.data.summary``, group the raw
        rows of ``column`` by ``cycle_index`` and reduce them with
        ``method``. The result is written onto the summary frame in place.

        Args:
            column: name of the column in ``self.data.raw`` to look up.
            method: groupby reducer applied per cycle. One of
                ``"last"`` (default), ``"first"``, ``"mean"``,
                ``"min"``, ``"max"``.
            new_name: name to use for the new summary column. Defaults
                to ``column``.

        Returns:
            self (chainable).

        Raises:
            ValueError: if ``column`` is not present in the raw frame or
                ``method`` is not one of the supported reducers.
            NoDataFound: propagated from ``self.data`` if no data is loaded.
        """
        allowed = {"last", "first", "mean", "min", "max"}
        if method not in allowed:
            raise ValueError(
                f"add_to_summary: method must be one of {sorted(allowed)}, "
                f"got {method!r}"
            )

        raw = self.data.raw
        summary = self.data.summary

        if column not in raw.columns:
            raise ValueError(
                f"add_to_summary: column {column!r} not found in raw "
                f"(available: {sorted(raw.columns)})"
            )

        hdrn_cycle = self.schema.raw.cycle_num
        hdrs_cycle = self.schema.summary.cycle_num
        target = new_name or column

        per_cycle = raw.groupby(hdrn_cycle)[column].agg(method)

        if hdrs_cycle in summary.columns:
            summary[target] = summary[hdrs_cycle].map(per_cycle)
        else:
            summary[target] = per_cycle.reindex(summary.index)

        _module_logger.debug(
            "add_to_summary: added %r (method=%s, %d non-null / %d rows)",
            target,
            method,
            summary[target].notna().sum(),
            len(summary),
        )
        return self

    def filtered_summary(
        self,
        *,
        rate=None,
        rate_columns=None,
        **extra_filters,
    ):
        """Return a filtered copy of the summary DataFrame.

        Thin wrapper around `filter_summary` that
        resolves the rate column names from ``self.schema.summary``.
        See the underlying function for the full range semantics; in
        short ``(low, high)`` keeps rows where ``low < value <= high``
        and ``{"value": v, "delta": d}`` keeps rows where
        ``v - d < value <= v + d``.

        Note:
            The name deliberately reads as a property-style "give me a
            filtered summary" - the return is just the summary
            DataFrame. The slot ``CellpyCell.filter_summary`` is
            reserved for a future method that returns a full
            ``CellpyCell`` with the summary, raw, and steps frames all
            filtered consistently.

        Args:
            rate: Range filter applied to the rate columns. ``None``
                disables it (default).
            rate_columns: Override which rate columns are filtered.
                Defaults to both
                ``(headers_summary.charge_c_rate,
                headers_summary.discharge_c_rate)``. Pass a single
                string to filter on only one side.
            **extra_filters: Additional range filters registered with
                `register_range_filter`.

        Returns:
            Filtered copy of ``self.data.summary`` (cycle index reset
            to a column so the result is a plain DataFrame).
        """
        from cellpy.filters import filter_summary as _fs

        h = self.schema.summary
        if rate_columns is None:
            rate_columns = (h.charge_c_rate, h.discharge_c_rate)
        return _fs(
            self.data.summary.reset_index(),
            rate=rate,
            rate_columns=rate_columns,
            **extra_filters,
        )

    def inspect_nominal_capacity(self, cycles=None):
        """Method for estimating the nominal capacity

        Args:
            cycles (list of ints): the cycles where it is assumed that the data reaches nominal capacity.

        Returns:
            Nominal capacity (float).
        """
        _module_logger.debug("inspecting: nominal capacity")
        print("Sorry! This method is still under development.")
        print("Maybe you can plot your data and find the nominal capacity yourself?")
        if cycles is None:
            cycles = [1, 2, 3]

        summary = self.data.summary

        try:
            nc = summary.loc[
                summary[self.schema.raw.cycle_num].isin(cycles),
                self.schema.summary.discharge_capacity,
            ].mean()
            print("All I can say for now is that the average discharge capacity")
            print(f"for the cycles {cycles} is {nc:0.2f}")
            nc = float(nc)

        except ZeroDivisionError:
            _module_logger.warning("inspect_nominal_capacity: zero division error")
            nc = None

        return nc


def merge_cells(cells, mode="campaign", **kwargs) -> "CellpyCell":
    """Merge several cells into a new CellpyCell without mutating any of them.

    Convenience wrapper around `merge`: the
    first cell is deep-copied and the rest are folded in. See the method
    docstring for the "campaign" vs "continuation" semantics.

    Args:
        cells: sequence of CellpyCell (or Data) instances; order matters.
        mode (str): "campaign" (default) or "continuation".
        **kwargs: forwarded to `merge`.

    Returns:
        A new CellpyCell holding the merged object.
    """
    cells = list(cells)
    if not cells:
        raise ValueError("merge_cells() needs at least one cell")
    first, rest = cells[0], cells[1:]
    if isinstance(first, CellpyCell):
        merged = copy.deepcopy(first)
    else:
        merged = CellpyCell(initialize=True)
        merged.data = copy.deepcopy(first)
    if rest:
        merged.merge(rest, mode=mode, **kwargs)
    return merged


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
    _module_logger.info(f"Loading raw file(s) in chunks of {chunk_rows} rows")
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
        _module_logger.debug("cell_name set on the session; the cell has no data yet")
    else:
        _module_logger.debug(f"stored cell_name={cell_name!r}")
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
    mass: Union[str, numbers.Number] = None,
    nominal_capacity: Union[str, numbers.Number] = None,
    nom_cap_specifics=None,
    loading=None,
    area: Union[str, numbers.Number] = None,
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
            they are similar (use with care!).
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
            ``summary_kwargs`` other than ``find_ir``, or ``cycle_opening``
            raises ``ValueError``. Rows with no cycle number, or cycle numbers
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
        auto_summary (bool): (re-) create summary.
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

    from cellpy import log

    db_readers = list(DB_READER_INSTRUMENTS)

    step_kwargs = step_kwargs or {}
    summary_kwargs = dict(summary_kwargs or {})
    summary_kwargs.setdefault("find_ir", True)
    load_cellpy_file = False
    logging_mode = "DEBUG" if testing else logging_mode
    # Logging is opt-in: configure cellpy's own logger (never the root logger)
    # only when the caller asks for it.
    if logging_mode or custom_log_dir or custom_log_config_path:
        log.setup_logging(
            default_level=logging_mode,
            testing=testing,
            custom_log_dir=custom_log_dir,
            default_json_path=custom_log_config_path,
        )
    _module_logger.debug("-------running-get--------")
    cellpy_instance = CellpyCell(debug=debug, initialize=initialize)
    _module_logger.debug("created CellpyCell instance")

    _module_logger.debug(f"{cellpy_file=}")
    _module_logger.debug(f"{filename=}")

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

    # used if all you want is an empty CellpyCell object
    if filename is None:
        if cellpy_file is None:
            if chunk_rows is not None:
                raise ValueError("chunk_rows needs one or more raw pec_csv files")
            _module_logger.info("Running cellpy.get without a filename")
            _module_logger.info("Returning an empty CellpyCell object.")
            cellpy_instance = _update_meta(
                cellpy_instance,
                cycle_mode=cycle_mode,
                cycle_opening=cycle_opening,
                mass=mass,
                nominal_capacity=nominal_capacity,
                nom_cap_specifics=nom_cap_specifics,
                area=area,
                loading=loading,
                estimate_area=estimate_area,
                units=units,
            )
            return _store_requested_cell_name(cellpy_instance, cell_name)

        else:
            load_cellpy_file = True
            filename = internals.OtherPath(cellpy_file)

    if isinstance(filename, (list, tuple)):
        _module_logger.debug("got a list or tuple of names")
        load_cellpy_file = False
    else:
        _module_logger.debug("got a single name")
        _module_logger.debug(f"{filename=}")
        filename = internals.OtherPath(filename)
        # .cellpy/.cpy are unambiguous. .h5/.hdf5 collide with raw loaders
        # (e.g. arbin_sql_h5): a set instrument= wins over suffix auto-pick.
        if auto_pick_cellpy_format:
            suffix = filename.suffix
            if suffix in [".cellpy", ".cpy"]:
                load_cellpy_file = True
            elif suffix in [".h5", ".hdf5"] and not instrument:
                load_cellpy_file = True

    if filename and cellpy_file and not load_cellpy_file:
        try:
            similar = cellpy_instance.check_file_ids(filename, cellpy_file)
            _module_logger.debug("checked if the files were similar")
            if similar:
                load_cellpy_file = True
                filename = internals.OtherPath(cellpy_file)
        except Exception as e:
            _module_logger.debug(f"Error during checking if similar: {e}")
            _module_logger.debug("Setting load_cellpy_file to False")

    if chunk_rows is not None and load_cellpy_file:
        raise ValueError(
            "chunk_rows reads raw pec_csv files in row chunks; this call loads a cellpy file"
        )

    if load_cellpy_file:
        _module_logger.info(f"Loading cellpy-file: {filename}")
        if kwargs.pop("post_processor_hook", None) is not None:
            _module_logger.warning(
                "post_processor_hook is not allowed when loading cellpy-files"
            )

        cellpy_instance.load(filename, selector=selector, **kwargs)
        if source_record is not None:
            applied = cellpy_instance._apply_meta_record(
                source_record, files=source_files
            )
            summary = getattr(cellpy_instance.data, "summary", None)
            if applied and summary is not None and not getattr(summary, "empty", False):
                # a loaded .cellpy already has a summary: keep it consistent
                cellpy_instance.refresh_after()
        stored_cycle_opening = cellpy_instance.cycle_opening
        cellpy_instance = _update_meta(
            cellpy_instance,
            cycle_mode=cycle_mode,
            cycle_opening=cycle_opening,
            mass=mass,
            nominal_capacity=nominal_capacity,
            nom_cap_specifics=nom_cap_specifics,
            area=area,
            loading=loading,
            estimate_area=estimate_area,
            units=units,
        )
        if cellpy_instance.cycle_opening != stored_cycle_opening:
            if cellpy_instance.data.raw.empty:
                raise ValueError(
                    "cycle_opening renumbers the raw cycles, but this cell has no raw rows "
                    "(load it without load_raw=False)"
                )
            cellpy_instance.make_step_table(**step_kwargs)
            cellpy_instance.make_summary(**summary_kwargs)
        return _store_requested_cell_name(cellpy_instance, cell_name)

    auto_chunked = False
    if chunk_rows is None and instrument_file is None:
        from cellpy.readers.streaming import auto_chunk_rows

        chunk_rows = auto_chunk_rows(
            filename,
            instrument,
            dict(step_kwargs=step_kwargs, summary_kwargs=summary_kwargs, cycle_opening=cycle_opening, **kwargs),
        )
        auto_chunked = chunk_rows is not None

    if chunk_rows is not None:
        # Legacy callers put nom_cap_specifics inside summary_kwargs. Pull it
        # out before the streaming checks, which only allow find_ir there.
        if nom_cap_specifics is None:
            nom_cap_specifics = summary_kwargs.pop("nom_cap_specifics", None)
        try:
            cell = _get_chunked(
                filename,
                chunk_rows=chunk_rows,
                instrument=instrument,
                instrument_file=instrument_file,
                cycle_mode=cycle_mode,
                mass=mass,
                nominal_capacity=nominal_capacity,
                nom_cap_specifics=nom_cap_specifics,
                loading=loading,
                area=area,
                estimate_area=estimate_area,
                logging_mode=logging_mode,
                custom_log_dir=custom_log_dir,
                custom_log_config_path=custom_log_config_path,
                auto_summary=auto_summary,
                units=units,
                step_kwargs=step_kwargs or None,
                summary_kwargs=summary_kwargs,
                testing=testing,
                refuse_copying=refuse_copying,
                debug=debug,
                cycle_opening=cycle_opening,
                **kwargs,
            )
        except EmptyRawFile:
            raise  # no rows to find by reading the file whole either
        except (LoaderError, ValueError) as exc:
            if not auto_chunked:
                raise
            warnings.warn(
                f"{filename}: a chunked read (switched on for a big file) refused it ({exc}); "
                "reading it whole instead. Set config.reader.auto_chunk_mib = None to always read whole files.",
                UserWarning,
                stacklevel=2,
            )
            cell = None
    if chunk_rows is not None and cell is not None:
        if source_record is not None:
            # Same order as a raw get: source, then explicit keywords, then summary.
            applied = cell._apply_meta_record(source_record, files=source_files)
            cell = _update_meta(
                cell,
                cycle_mode=cycle_mode,
                cycle_opening=cycle_opening,
                mass=mass,
                nominal_capacity=nominal_capacity,
                nom_cap_specifics=nom_cap_specifics,
                area=area,
                loading=loading,
                estimate_area=estimate_area,
                units=units,
            )
            if applied and auto_summary:
                cell.make_step_table(**step_kwargs)
                cell.make_summary(**summary_kwargs)
        return _store_requested_cell_name(cell, cell_name)

    _module_logger.debug("Prepare for loading raw-file(s)")
    _module_logger.debug("checking instrument and instrument_file")

    if instrument_file is not None:
        _module_logger.debug(f"got instrument file {instrument_file=}")
        cellpy_instance.set_instrument(
            instrument="custom", instrument_file=instrument_file
        )

    elif instrument is not None:
        _module_logger.debug(f"got instrument in stead of instrument file, {instrument=}")
        model = kwargs.pop("model", None)
        cellpy_instance.set_instrument(instrument=instrument, model=model, **kwargs)

    is_a_file = True
    if cellpy_instance.tester in db_readers:
        is_a_file = False

    _module_logger.info(f"Loading raw-file: {filename}")
    try:
        cellpy_instance.from_raw(
            filename, is_a_file=is_a_file, refuse_copying=refuse_copying, **kwargs
        )
    except LoaderError as exc:
        if instrument is not None or instrument_file is not None:
            raise
        error_type = EmptyRawFile if isinstance(exc, EmptyRawFile) else LoaderError
        raise error_type(f"{exc}{_no_instrument_hint(filename, cellpy_instance.tester)}") from exc

    if not cellpy_instance:
        _module_logger.warning("Could not load file %s: returning None", filename)
        return

    # fix for allowing for setting nom_cap_specifics the "old" way:
    if nom_cap_specifics is None:
        nom_cap_specifics = summary_kwargs.pop("nom_cap_specifics", None)

    # lowest layer: the defaults profile of this instrument (#1248)
    _apply_defaults_profile(cellpy_instance)

    if source_record is not None:
        # below explicit keywords (applied next), above the raw file
        cellpy_instance._apply_meta_record(source_record, files=source_files)

    cellpy_instance = _update_meta(
        cellpy_instance,
        cycle_mode=cycle_mode,
        cycle_opening=cycle_opening,
        mass=mass,
        nominal_capacity=nominal_capacity,
        nom_cap_specifics=nom_cap_specifics,
        area=area,
        loading=loading,
        estimate_area=estimate_area,
        units=units,
    )

    _warn_placeholder_metadata(cellpy_instance, mass=mass, nominal_capacity=nominal_capacity, area=area)

    if auto_summary:
        _module_logger.info("Creating step table")
        cellpy_instance.make_step_table(**step_kwargs)
        _module_logger.info("Creating summary data")
        cellpy_instance.make_summary(**summary_kwargs)

    _module_logger.info("Created CellpyCell object")
    return _store_requested_cell_name(cellpy_instance, cell_name)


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
            _module_logger.warning(
                f"cellpy.get: {label!r} had no record for {query.describe()}; "
                "loading the file without it"
            )
            return filename, cellpy_file, instrument, None, ()
        raise NoDataFound(
            f"metadata source {label!r} has no record for {query.describe()} "
            "and no filename was given"
        )
    if len(records) > 1:
        _module_logger.warning(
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
        _module_logger.info(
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
    _module_logger.info(f"cellpy.get: {label!r} gave no file pointers; searching for {cell_name!r}")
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
    _module_logger.debug(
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
    from cellpy import config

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
        stacklevel=3,
    )


#: A unit with the dimensions of each ``nom_cap_specifics``.
_NOM_CAP_SPECIFICS_UNITS = {
    "gravimetric": "mAh/g",
    "areal": "mAh/cm**2",
    "volumetric": "mAh/cm**3",
    "absolute": "mAh",
}


def _nom_cap_specifics_from_unit(nominal_capacity):
    """The ``nom_cap_specifics`` that the unit of ``nominal_capacity`` implies.

    ``None`` when it has no unit (a plain number) or not one of a capacity.
    """
    if nominal_capacity is None or isinstance(nominal_capacity, numbers.Number):
        return None
    try:
        dimensionality = ds.Q(nominal_capacity).dimensionality
    except (ValueError, UndefinedUnitError):
        return None
    for specifics, unit in _NOM_CAP_SPECIFICS_UNITS.items():
        if dimensionality == ds.Q(1.0, unit).dimensionality:
            return specifics
    return None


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
):
    """Used by get to update metadata in the CellpyCell object."""
    # Note: this is a bit messy, but it is a quick fix for now.
    #       I will clean it up later.
    # Note: if you want to add more metadata or similar for use by the get function,
    #       please also add a property to the CellpyCell class (e.g. don't update
    #       the data object directly, especially if handling units).

    if cycle_mode is not None:
        _module_logger.debug("Setting cycle mode")
        cellpy_instance.cycle_mode = cycle_mode

    if cycle_opening is not None:
        _module_logger.debug(f"Setting cycle opening: {cycle_opening}")
        cellpy_instance.cycle_opening = cycle_opening

    if nom_cap_specifics is not None:
        _module_logger.info(f"Setting nom_cap_specifics as given {nom_cap_specifics=}")
        cellpy_instance.nom_cap_specifics = nom_cap_specifics
    elif nominal_capacity is not None and units is not None:
        # units={"nominal_capacity": "mAh/g"} with a plain number
        specifics = _nom_cap_specifics_from_unit(units.get("nominal_capacity"))
        if specifics is not None:
            cellpy_instance.nom_cap_specifics = specifics

    if units is not None:
        _module_logger.debug(f"Updating units: {units}")
        cellpy_instance.cellpy_units.update(units)

    if mass is not None:
        _module_logger.info(f"Setting mass: {mass}")
        cellpy_instance.mass = mass

    if nominal_capacity is not None:
        _module_logger.info(f"Setting nominal capacity: {nominal_capacity}")
        if nom_cap_specifics is None:
            cellpy_instance.nom_cap = nominal_capacity
        else:
            # an explicit nom_cap_specifics is kept, whatever the unit says
            cellpy_instance.data.nom_cap = cellpy_instance._dump_cellpy_unit(nominal_capacity, "nominal_capacity")

    if area is not None:
        _module_logger.debug(f"got area: {area}")
        cellpy_instance.active_electrode_area = area

    elif loading and estimate_area:
        _module_logger.debug("-------------AREA-CALC----------------")
        _module_logger.debug(f"got loading: {logging}")
        area = cellpy_instance.data.mass / loading
        _module_logger.debug(
            f"calculating area from loading ({loading}) and mass ({cellpy_instance.data.mass}): {area}"
        )
        cellpy_instance.active_electrode_area = area

    else:
        _module_logger.debug("using default area")

    if volume is not None:
        _module_logger.debug(f"got volume: {volume}")
        _module_logger.critical("Volume not implemented yet")

    return cellpy_instance


def instruments_dict():
    """
    Create a dictionary with the available instrument loaders.

    The dictionary keys are the instrument names and the values are lists of the available models.
    If no models are available, the list will be empty.

    Returns:
        dict: dictionary with the available instrument loaders.
    """
    instruments = dict()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name, value in ds.instrument_configurations().items():
            instruments[name] = []
            instrument_models = value["__all__"].copy()
            instrument_models.remove("default")
            if len(instrument_models) > 0:
                instruments[name].extend(instrument_models)
    return instruments


def print_instruments():
    """Prints out the available instrument loaders and their models."""
    print(80 * "=")
    print("Implemented instrument loaders")
    print(80 * "=")
    for name, value in ds.instrument_configurations().items():
        print(name)
        instrument_models = value["__all__"].copy()
        instrument_models.remove("default")
        if len(instrument_models) > 0:
            model_text = "  models: "
            model_text += ", ".join(instrument_models)
            print(model_text)

    # Loaders installed by other packages via the ``cellpy.loaders`` entry
    # point (#210). Listed separately: they are not shipped with cellpy, and
    # "why can't cellpy see my loader?" should be answerable from here.
    from cellpy.readers.instruments import registry

    plugins = registry.available_loaders()
    if plugins:
        print()
        print(80 * "=")
        print("Instrument loaders installed by other packages")
        print(80 * "=")
        for name, info in plugins.items():
            print(name)
            print(f"  instrument: {info['instrument']}")
            print(f"  suffixes: {', '.join(info['supported_suffixes']) or '-'}")
            print(f"  from: {info['module']}")


