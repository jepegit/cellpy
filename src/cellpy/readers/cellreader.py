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
from cellpy import eis

import copy
import logging
import datetime
import warnings
from typing import Union, List, Optional, Iterable, Any

from . import externals as externals
from cellpy.readers import data_structures as ds
from cellpy.exporters import tabular as exporters_tabular
from cellpy.readers import capacity_curves
from cellpy.readers import cell_files
from cellpy.readers import cell_metadata
from cellpy.readers import curation
from cellpy.readers import merger
from cellpy.readers import queries
from cellpy.readers import raw_loading
from cellpy.readers import slicing
from cellpy.readers import step_tables
from cellpy.readers import summaries
from cellpy.readers import updating
import cellpy.internals.connections as internals

from cellpy.readers.opening import PlaceholderMetadataWarning, get  # noqa: F401 - imported from here by apps
from cellpy.readers.raw_loading import DB_READER_INSTRUMENTS  # noqa: F401 - imported from here by tests and apps
from cellpy.readers.summaries import (  # noqa: F401 - imported from here by apps
    DIGITS_C_RATE,
    SUMMARY_META_DEPENDENCIES,
    normalize_summary_meta_fields,
)
from cellpy.exceptions import NoDataFound
from cellpy.parameters.cell_schema import CellSchema
from cellpy.parameters.internal_settings import (
    get_cellpy_units,
    headers_normal as headers_normal,  # not used here, kept for code that takes them from this module
    headers_step_table as headers_step_table,
    headers_summary as headers_summary,
    raw_limits_are_recorded,
    get_default_output_units,
    CellpyUnits,
)

# cellpy-core seam: CellpyCell delegates Data ownership and the per-cycle summary
# pipeline to cellpy-core. The legacy bridge (OldCellpyCellCore, cellpy 1.x
# headers) comes from cellpy.legacy, the one import point for the legacy schema.
# cellpy-core's __init__ is intentionally empty, so import submodules.
from cellpycore import units as core_units
from cellpycore.config import STEP_TYPES, StepDirection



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

    # Set in raw_loading.py and utils/live.py.
    loader: Any
    loader_class: Any
    _instrument_raw_limits: Any
    poll_status: Any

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
        self.group = None
        self.last_uploaded_from = None
        self.last_uploaded_at = None
        self.cellpy_file_name = None
        self.cellpy_object_created_at = datetime.datetime.now()

        self.profile = profile

        self.filestatuschecker = filestatuschecker or config.reader.filestatuschecker
        self.forced_errors = 0

        self.file_names = filenames or []
        if not isinstance(self.file_names, (list, tuple)):
            self.file_names = [self.file_names]

        self.selected_scans = selected_scans or []
        if not isinstance(self.selected_scans, (list, tuple)):
            self.selected_scans = [self.selected_scans]

        self.overwrite_able = True  # attribute that prevents saving to the same filename as loaded from if False

        self.capacity_modifiers = ["reset"]

        # single source of the step-type vocabulary (cellpycore #543);
        # was a hand-maintained duplicate of config.STEP_TYPES.
        # "eis" is set by cellpy (cellpy.eis.label_eis_steps), not by the core.
        self.list_of_step_types = [*STEP_TYPES, eis.STEP_TYPE]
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
        """Sets the session name and the name that is saved with the data."""

        self._cell_name = n
        self.data.cell_name = n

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
        self.data.mass = cell_metadata.parse_cellpy_unit(self, m, "mass")

    @property
    def active_mass(self):
        """Active mass (same as ``mass``)."""
        return self.data.mass

    @active_mass.setter
    def active_mass(self, m):
        self.data.mass = cell_metadata.parse_cellpy_unit(self, m, "mass")

    @property
    def tot_mass(self):
        """Returns the total mass"""
        return self.data.tot_mass

    @tot_mass.setter
    def tot_mass(self, m):
        self.data.tot_mass = cell_metadata.parse_cellpy_unit(self, m, "mass")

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
        self.data.active_electrode_area = cell_metadata.parse_cellpy_unit(self, a, "area")

    @property
    def nom_cap(self):
        """Nominal capacity (alias of ``nominal_capacity``)."""
        return self.data.nom_cap

    @nom_cap.setter
    def nom_cap(self, c):
        # "350 mAh/g" says that the capacity is gravimetric; a number says nothing
        specifics = cell_metadata.nom_cap_specifics_from_unit(c)
        if specifics is not None:
            self.nom_cap_specifics = specifics
        self.data.nom_cap = cell_metadata.parse_cellpy_unit(self, c, "nominal_capacity")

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
    @property
    def nom_cap_specifics(self):
        """Returns the nominal capacity specific"""
        return self.data.meta_common.nom_cap_specifics

    @nom_cap_specifics.setter
    def nom_cap_specifics(self, c):
        cell_metadata.set_nom_cap_specifics(self, c)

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
        raw_loading.set_raw_limits(self, raw_limits)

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

        try:
            _ = self.data
        except NoDataFound:
            return True
        return False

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
            cell_metadata.copy_metadata(cell, new_cell)
        return new_cell

    # The split/drop-cycle helpers live in cellpy.readers.slicing (issue
    # #519); thin delegates below keep the public API and subclass dispatch.
    def mod_raw_split_cycle(self, data_points: List) -> None:
        """Split cycle(s) into several cycles. See `cellpy.readers.slicing.mod_raw_split_cycle`."""
        return slicing.mod_raw_split_cycle(self, data_points)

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

        return raw_loading.set_instrument(
            self,
            instrument=instrument,
            model=model,
            instrument_file=instrument_file,
            unit_test=unit_test,
            **kwargs,
        )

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
        return cell_files.set_raw_datadir(self, directory=directory)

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
        return cell_files.set_cellpy_datadir(self, directory=directory)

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
        return cell_files.check_file_ids(self, rawfiles=rawfiles, cellpyfile=cellpyfile, detailed=detailed)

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
        return raw_loading.from_raw(
            self,
            file_names=file_names,
            pre_processor_hook=pre_processor_hook,
            post_processor_hook=post_processor_hook,
            is_a_file=is_a_file,
            refuse_copying=refuse_copying,
            **kwargs,
        )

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

        Opening an HDF5 (v8) file is deprecated and warns; rewrite it with
        ``cellpy convert``.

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
        return cell_files.load(
            self,
            cellpy_file=cellpy_file,
            parent_level=parent_level,
            return_cls=return_cls,
            accept_old=accept_old,
            selector=selector,
            load_raw=load_raw,
            **kwargs,
        )

    def save(
        self,
        filename,
        force=False,
        overwrite=None,
        extension="cellpy",
        ensure_step_table=None,
        ensure_summary_table=None,
        cellpy_file_format=None,
        only_processed=False,
    ):
        """Save the data structure to cellpy-format.

        Default on-disk format is **v9** (zip-of-parquet + ``meta.json``,
        ``.cellpy``). Pass ``cellpy_file_format="hdf5"`` / ``"v8"`` or a
        ``.h5`` / ``.hdf5`` path to write the legacy HDF5 layout (deprecated,
        warns).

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
            only_processed: (bool) needed to save a cleaned cell (see `clean`).
                The file gets the cleaned raw data and a note of the recipe,
                but **not** the original raw data, so give it a name of its
                own. No effect on a cell that is not cleaned.

        Returns:
            None

        Raises:
            ValueError: if the cell is cleaned and ``only_processed`` is False,
                or if cleaned data would replace a file with original data.

        Examples:
            ```python
            c.save("my_cell.cellpy")
            c = cellpy.get("my_cell.cellpy")   # load it again
            ```
        """
        return cell_files.save(
            self,
            filename=filename,
            force=force,
            overwrite=overwrite,
            extension=extension,
            ensure_step_table=ensure_step_table,
            ensure_summary_table=ensure_summary_table,
            cellpy_file_format=cellpy_file_format,
            only_processed=only_processed,
        )

    # -------------------- cleaning (#1436) ------------------------------

    @property
    def clean(self) -> curation.Cleaner:
        """Clean the raw data: ``c.clean.<step>(...)`` returns a new, cleaned cell.

        The steps are `remove_spikes`, `interpolate` and `downsample`
        (see `cellpy.readers.curation.Cleaner`). Each adds one entry to
        the recipe (`history`). The new cell keeps the original raw data in
        memory, so `revert_to_original` can bring it back, and `update` and
        `append_raw` add new rows to the original before they apply the recipe
        again.

        Cycle numbers and counters are corrected on the original cell first
        (`cycle_opening`, `reset_counters_at`), and cells are merged before
        they are cleaned. Saving needs ``only_processed=True`` (see `save`).

        Examples:
            >>> cleaned = c.clean.remove_spikes(threshold=0.05).clean.downsample(every=10)
            >>> cleaned.history()
        """
        return curation.Cleaner(self)

    def history(self) -> List[curation.CleaningStep]:
        """The recipe of a cleaned cell: its cleaning steps, in order.

        Returns:
            A list of `cellpy.readers.curation.CleaningStep` (``name``,
            ``params``, ``timestamp``, ``cellpy_version``). Empty if the raw data
            is the original.

        Examples:
            >>> for step in cleaned.history():
            ...     print(step)
            remove_spikes(threshold=0.05, column='potential', window=5)
        """
        return curation.history(self)

    def is_original(self) -> bool:
        """True if the raw data has not been cleaned (see `clean`)."""
        return curation.is_original(self)

    def revert_to_original(self) -> "CellpyCell":
        """Undo all cleaning: a new cell with the original raw data (see `clean`).

        The step table and summary are made again, as `cellpy.get` makes them.

        Raises:
            ValueError: if the cell was read from a file saved with
                ``only_processed=True``, which has no original raw data.
        """
        return curation.revert_to_original(self)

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
        return updating.update(self, force=force, reapply_counter_resets=reapply_counter_resets, **loader_kwargs)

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
        return updating.append_raw(self, file_names=file_names, **loader_kwargs)

    # -------------------- incremental refresh end -----------------------

    # -------------------- external metadata sources (#784) ---------------

    @property
    def external_links(self) -> dict:
        """Back-links to external metadata sources, keyed by source name.

        Each value is an ``ExternalLink`` (``external_id``, ``source_uri``,
        ``fetched_at``, ``fields`` supplied). Empty until `fetch_meta` has
        applied a record or `push_meta` has sent one; survives ``save()`` / load of v9 cellpy-files.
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
        return cell_metadata.fetch_meta(
            self,
            source=source,
            key=key,
            kind=kind,
            project=project,
            apply=apply,
            strict=strict,
            **extra,
        )

    def push_meta(self, source: str, external_id: Optional[str] = None, *, dry_run: bool = False):
        """Tell an external source which files this cell was loaded from.

        Nothing is sent unless you call this; loading and saving never do.
        The record holds the cell name, the source's own id for the cell when
        it is known, and one file pointer (path, size, modification time and
        loader) per raw file, plus the ``.cellpy`` file if one was opened. No
        masses or other metadata are sent.

        Args:
            source: registered source name (``"batbase"``); see
                ``cellpy.readers.metadata_sources.names()``.
            external_id: the source's id for this cell. Defaults to the one in
                `external_links`, which `fetch_meta` fills.
            dry_run: only return what would be sent.

        Returns:
            The ``MetaRecord`` that was sent (or would be). After a push, its
            ``external_id`` is the id the source answered with; it is also
            kept in `external_links` if no id was known there.

        Raises:
            MetadataPushNotSupported: the source cannot receive metadata
                (also with ``dry_run=True``).
            MetadataSourceError: the source is unknown, or the push failed.
            NoDataFound: this cell has no record of the files it came from.

        Examples:
            >>> c.push_meta("batbase", dry_run=True).files
            >>> c.push_meta("batbase")
        """
        return cell_metadata.push_meta(self, source=source, external_id=external_id, dry_run=dry_run)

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
        return merger.merge(self, cells, mode=mode, renumber_cycles=renumber_cycles, **kwargs)

    def _validate_step_table(self, simple=False):
        return step_tables.validate_step_table(self, simple=simple)

    def print_steps(self):
        """Print the step table."""
        st = self.data.steps
        print(st)

    def get_step_numbers(
        self,
        steptype: str = "charge",
        allctypes: bool = True,
        pdtype: bool = False,
        cycle_number: int | None = None,
        trim_taper_steps: int | None = None,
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
        return queries.get_step_numbers(
            self,
            steptype=steptype,
            allctypes=allctypes,
            pdtype=pdtype,
            cycle_number=cycle_number,
            trim_taper_steps=trim_taper_steps,
            steps_to_skip=steps_to_skip,
            steptable=steptable,
            usteps=usteps,
        )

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
        step_tables.load_step_specifications(self, file_name, short=short)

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
        cccv_split=None,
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
            cccv_split (bool or list of integers): split steps that are constant
                current followed by constant voltage into two rows: all steps
                (``True``), only these step numbers, or none (``False``). The
                choice is kept in ``c.data.cccv_split`` and in v9 cellpy-files;
                ``None`` uses the one kept. A split step has a ``charge`` /
                ``discharge`` row and a ``cv_charge`` / ``cv_discharge`` row
                with the same step number and ``sub_step_num`` 1 and 2.

        Returns:
            None

        """
        return step_tables.make_step_table(
            self,
            step_specifications=step_specifications,
            short=short,
            override_step_types=override_step_types,
            override_raw_limits=override_raw_limits,
            profiling=profiling,
            all_steps=all_steps,
            usteps=usteps,
            add_c_rate=add_c_rate,
            skip_steps=skip_steps,
            sort_rows=sort_rows,
            from_data_point=from_data_point,
            nom_cap_specifics=nom_cap_specifics,
            cccv_split=cccv_split,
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
        return queries.sget_voltage(self, cycle=cycle, step=step)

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
        return queries.sget_current(self, cycle=cycle, step=step)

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
        return queries.get_raw(
            self,
            header=header,
            cycle=cycle,
            with_index=with_index,
            with_step=with_step,
            with_time=with_time,
            additional_headers=additional_headers,
            as_frame=as_frame,
            scaler=scaler,
        )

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
        return queries.get_voltage(self, cycle=cycle, with_index=with_index, with_time=with_time, as_frame=as_frame)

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
        return queries.get_current(self, cycle=cycle, with_index=with_index, with_time=with_time, as_frame=as_frame)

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
        return queries.get_datetime(self, cycle=cycle, with_index=with_index, with_time=with_time, as_frame=as_frame)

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
        return queries.get_timestamp(
            self,
            cycle=cycle,
            with_index=with_index,
            as_frame=as_frame,
            in_minutes=in_minutes,
            units=units,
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
        return queries.sget_steptime(self, cycle=cycle, step=step)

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
        return queries.sget_timestamp(self, cycle=cycle, step=step)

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
        return queries.sget_step_numbers(self, cycle=cycle, step=step)

    def get_step_data(self, cycle=None, step="charge", pick=None, time_start=0.0):
        """Returns voltage and current versus time for selected steps (in raw units).

        Args:
            cycle: cycle number, or several (all cycles if None).
            step: step type (one of ``c.list_of_step_types``, or "ocv" for both
                ``ocvrlx_up`` and ``ocvrlx_down``), step number, or a list of
                these. Types must match exactly: "charge" does not include
                ``cv_charge``; use ``["charge", "cv_charge"]`` to get both.
            pick (int): return only one of the selected steps in each cycle:
                0 is the first, 1 the second and -1 the last. A cycle without
                that step gives no rows. All selected steps if None.
            time_start (float): value of ``time`` at the first returned row of
                each cycle. If None, ``time`` is the test time in the raw data.

        Returns:
            ``pandas.DataFrame`` with ``test_id``, ``cycle_num``, ``step_num``,
            ``step_type``, ``time``, ``step_time``, ``test_time``, ``potential``
            and ``current``. ``time`` runs on from step to step, also over steps
            that were not selected; ``step_time`` is as in the raw data. Empty
            if there are no such steps.

        Raises:
            ValueError: unknown step type, or the cell has no step table.

        Examples:
            ```python
            first_charge = c.get_step_data(cycle=1, step="charge", pick=0)
            first_charge.plot(x="time", y=["potential", "current"], subplots=True)
            ```
        """
        return queries.get_step_data(self, cycle=cycle, step=step, pick=pick, time_start=time_start)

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

    def get_first_rest(self, step_type="rest", all_steps=False):
        """Raw rows of this cell's first ``rest`` step, or of another step type.

        Wraps `cellpy.readers.capacity_curves.get_first_rest`. The first step
        is the earliest one (by ``datapoint_num_first``), also when the cell
        holds several tests.

        Args:
            step_type (str or sequence of str): type of step, matched exactly
                (``rest``, ``charge``, ``ocvrlx_up``, ...; all of them are in
                ``c.list_of_step_types``). With several, the earliest step of
                any of them is the first one. ``"ocv"`` means both
                ``ocvrlx_up`` and ``ocvrlx_down``.
            all_steps (bool): return every step of that type, not only the
                first.

        Returns:
            ``pandas.DataFrame`` with ``cycle_num``, ``step_num``,
            ``step_time``, ``test_time``, ``potential``, ``step_type``,
            ``step_order`` (1 for the first matching step) and ``visit``
            (counts the times a tester loop ran that step in the cycle).
            Empty when the cell has no such step.

        Raises:
            ValueError: ``step_type`` is not a known step type.

        Examples:
            ```python
            rest = c.get_first_rest()
            rest.plot(x="step_time", y="potential")

            hold = c.get_first_rest(step_type=("rest", "ocv"))  # labelled either way
            charges = c.get_first_rest(step_type="charge", all_steps=True)
            ```
        """
        return capacity_curves.get_first_rest(self, step_type=step_type, all_steps=all_steps)

    def get_number_of_cycles(self, steptable=None):
        """Get the number of cycles in the test."""
        return queries.get_number_of_cycles(self, steptable=steptable)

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
        return queries.get_rates(self, steptable=steptable, agg=agg, direction=direction)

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
        return queries.get_cycle_numbers(
            self,
            steptable=steptable,
            rate=rate,
            rate_on=rate_on,
            rate_std=rate_std,
            rate_agg=rate_agg,
            inverse=inverse,
        )

    def get_ir(self):
        """Get the IR data (Deprecated)."""
        return queries.get_ir(self)

    def has_data_point_as_index(self):
        """Check if the raw data has data_point as index."""
        return queries.has_data_point_as_index(self)

    def has_data_point_as_column(self):
        """Check if the raw data has data_point as column."""
        return queries.has_data_point_as_column(self)

    def has_no_full_duplicates(self):
        """Check if the raw data has no full duplicates."""
        return queries.has_no_full_duplicates(self)

    def has_no_partial_duplicates(self, subset="data_point"):
        """Check if the raw data has no partial duplicates."""
        return queries.has_no_partial_duplicates(self, subset=subset)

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
        return queries.total_time_at_voltage_level(
            self,
            cycles=cycles,
            voltage_limit=voltage_limit,
            sampling_unit=sampling_unit,
            at=at,
        )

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
        return cell_metadata.with_cellpy_unit(self, parameter=parameter, as_str=as_str)

    def to_cellpy_unit(self, value, physical_property):
        """Convert value to cellpy units.

        Args:
            value (numeric, pint.Quantity or str): what you want to convert from
            physical_property (str): What this value is a measure of
                (must correspond to one of the keys in the CellpyUnits class).

        Returns (numeric):
            the value in cellpy units
        """
        return cell_metadata.to_cellpy_unit(self, value=value, physical_property=physical_property)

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
        dataset: ds.Data | None = None,
        value: float | None = None,
        from_units: CellpyUnits | None = None,
        to_units: CellpyUnits | None = None,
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
        return cell_metadata.get_converter_to_specific(
            self,
            dataset=dataset,
            value=value,
            from_units=from_units,
            to_units=to_units,
            mode=mode,
        )

    @staticmethod
    def set_col_first(df, col_names):
        """Set selected columns first in a pandas.DataFrame.

        This function sets cols with names given in  col_names (a list) first in
        the DataFrame. The last col in col_name will come first (processed last)

        """

        return summaries.set_col_first(df, col_names)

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
        return summaries.refresh_after(self, fields=fields, **kwargs)

    def make_summary(
        self,
        find_ir=False,
        calculate_ir=False,
        calculate_energy=False,
        calculate_cv_share=None,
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
            calculate_cv_share (bool): add ``cv_share``, the percentage of the charge
                capacity from constant voltage (the ``cv_charge`` steps). ``None``
                (the default) adds it if the step table was made with ``cccv_split``.
                The capacity between the last constant-current row and the first
                constant-voltage row is not counted.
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
            nom_cap_specifics (str): "gravimetric", "areal", or "absolute".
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
        return summaries.make_summary(
            self,
            find_ir=find_ir,
            calculate_ir=calculate_ir,
            calculate_energy=calculate_energy,
            calculate_cv_share=calculate_cv_share,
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
        return summaries.add_step_ir(self)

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
        return summaries.add_energy_columns(self, exclude_step_types=exclude_step_types, max_dt=max_dt)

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
        return summaries.reset_counters_at(
            self,
            cuts=cuts,
            columns=columns,
            refresh=refresh,
            summary_kwargs=summary_kwargs,
        )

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
        return summaries.apply_counter_resets(self, records=records, refresh=refresh, summary_kwargs=summary_kwargs)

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
        return summaries.add_soc(
            self,
            reference=reference,
            anchor=anchor,
            deep_discharge_fraction=deep_discharge_fraction,
            cycle_order=cycle_order,
            nom_cap=nom_cap,
            nom_cap_specifics=nom_cap_specifics,
            carry_across_tests=carry_across_tests,
            reanchor=reanchor,
            reanchor_state=reanchor_state,
            reanchor_fraction=reanchor_fraction,
            reanchor_reference=reanchor_reference,
            reanchor_window=reanchor_window,
            reanchor_min_gap=reanchor_min_gap,
            reanchor_rpt_role=reanchor_rpt_role,
        )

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
        return summaries.add_to_summary(self, column=column, method=method, new_name=new_name)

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
        return summaries.filtered_summary(self, rate=rate, rate_columns=rate_columns, **extra_filters)

    def inspect_nominal_capacity(self, cycles=None):
        """Method for estimating the nominal capacity

        Args:
            cycles (list of ints): the cycles where it is assumed that the data reaches nominal capacity.

        Returns:
            Nominal capacity (float).
        """
        return summaries.inspect_nominal_capacity(self, cycles=cycles)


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


def instruments_dict():
    """
    Create a dictionary with the available instrument loaders.

    The dictionary keys are the instrument names and the values are lists of the available models.
    If no models are available, the list will be empty.

    Returns:
        dict: dictionary with the available instrument loaders.
    """
    instruments: dict = dict()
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
