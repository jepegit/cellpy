"""arbin res-type data files.

Vendor metadata mapping ("no silent drops"): the Arbin
``Global_Table`` columns and what cellpy does with them:

===============================  ==============================================
Global_Table column              destination
===============================  ==============================================
Channel_Index                    ``meta_test_dependent.channel_index``
Creator                          ``meta_test_dependent.creator``
Item_ID                          ``meta_test_dependent.test_ID`` (tester id;
                                 provenance — the compact grouping key is
                                 ``Data.active_test_id``)
Schedule_File_Name               ``meta_test_dependent.schedule_file_name``
Start_DateTime                   ``meta_common.start_datetime``
Test_Name                        ``Data.test_name`` (orphan attribute; no home
                                 in the metadata model yet)
Comments                         ``meta_common.comment`` (when non-empty and
                                 the box still holds its default)
Test_ID                          selects the rows of the normal table; not kept
                                 (cellpy sets its own compact key after load)
Applications_Path,               deliberately dropped (tester housekeeping,
Channel_Number, Channel_Type,    no metadata value)
DAQ_Index, Log_* flags,
Mapped_Aux_* columns
===============================  ==============================================
"""

import logging
import os
import pathlib
import platform
import shutil
import tempfile
import time
import warnings
from typing import Any

import pandas as pd

import cellpy.config as config
from cellpy.exceptions import (
    LoaderError,
    NoDataFound,
    OptionalDependencyError,
)
from cellpy.parameters.internal_settings import HeaderDict
from cellpy.readers.data_structures import (
    Data,
    FileID,
    check64bit,
    humanize_bytes,
)
from cellpy.readers.instruments import _settings
from cellpy.readers.instruments.base import MINIMUM_SELECTION

logger = logging.getLogger(__name__)

# TODO: use InstrumentSettings (dataclass) from internal_settings instead of HeaderDict.

DEBUG_MODE = config.reader.diagnostics

_is_posix = False
_is_macos = False
if os.name == "posix":
    _is_posix = True
current_platform = platform.system()
if current_platform == "Darwin":
    _is_macos = True

if DEBUG_MODE:
    logger.debug("DEBUG_MODE")
    logger.debug(f"current_platform: {current_platform}")

_MDB_EXPORT_COMMAND = "mdb-export"


# The ODBC / subprocess settings are read from ``config.instruments.Arbin`` when
# a file is loaded, not when this module is imported, so ``config.override``
# and changes made after import apply (#1329).


def _use_subprocess() -> bool:
    """Use mdb-export (subprocess) on Windows instead of ODBC.

    ``config.instruments.Arbin.use_subprocess``; with ``detect_subprocess_need``
    on, also True for 64-bit Python with ``office_version == "32bit"``.
    """
    arbin = config.instruments.Arbin
    use_subprocess = arbin.use_subprocess
    if arbin.detect_subprocess_need:
        python_version, _os_version = platform.architecture()
        if python_version == "64bit" and arbin.office_version == "32bit":
            logger.debug("python 64bit and office 32bit -> setting use_subprocess to True")
            use_subprocess = True
    return use_subprocess


def _sub_process_path() -> str:
    """mdb-export command: ``mdb-export`` on posix, else the configured / bundled path."""
    if _is_posix:
        return _MDB_EXPORT_COMMAND
    # The Windows users most likely have a strange custom path to mdbtools etc.
    return _settings.arbin_sub_process_path()


_DBLOADERS: dict = {}


def _sqlalchemy():
    """Import sqlalchemy (needed for the ODBC route on Windows) or say how to get it.

    Imported here rather than at module top, so reading ``.res`` files with
    mdbtools does not need it (#1248).
    """
    try:
        import sqlalchemy
    except ImportError as e:
        raise OptionalDependencyError(
            "Reading Arbin .res over ODBC needs sqlalchemy (and sqlalchemy-access on Windows): "
            'pip install "cellpy[arbin]"'
        ) from e
    return sqlalchemy


def _get_dbloader():
    """Import the ODBC module named by ``config.instruments.Arbin.odbc`` (cached)."""
    odbc = _settings.arbin_odbc()
    if odbc not in _DBLOADERS:
        module = None
        if odbc == "pyodbc":
            try:
                import pyodbc as module
            except ImportError:
                warnings.warn("COULD NOT LOAD DBLOADER!", ImportWarning, stacklevel=2)
                module = None
        elif odbc == "pypyodbc":
            try:
                import pypyodbc as module
            except ImportError:
                warnings.warn("COULD NOT LOAD DBLOADER!", ImportWarning, stacklevel=2)
                module = None
        if DEBUG_MODE:
            logger.debug(f"dbloader: {module}")
        _DBLOADERS[odbc] = module
    return _DBLOADERS[odbc]


#: An open connection that keeps the Access engine loaded (False: could not be made).
_access_keeper: Any = None


def _keep_access_loaded() -> None:
    """Keep the Access engine in memory, so that the next .res-file opens quickly.

    Windows unloads the engine when its last connection is closed, and loading it
    again takes about half a second for each file. The Access text driver uses the
    same engine and can be connected to an empty folder, so that no data file is
    kept open. The folder is not needed after that. Without the driver, loading is
    only slower.
    """
    global _access_keeper
    if _access_keeper is not None:
        return
    _access_keeper = False
    try:
        with tempfile.TemporaryDirectory(prefix="cellpy_res_") as folder:
            _access_keeper = _get_dbloader().connect(
                f"Driver={{Microsoft Access Text Driver (*.txt, *.csv)}};Dbq={folder};", autocommit=True
            )
    except Exception as e:  # noqa: BLE001 - only the speed depends on it
        logger.debug(f"could not keep the Access engine loaded: {e}")


def mdb_export_unavailable_reason(sub_process_path: str | None = None) -> str | None:
    """Return a reason if the posix ``mdb-export`` command is missing.

    Windows bundled ``mdb-export.exe`` paths are left alone. Callers that
    need a hard failure should use ``require_mdb_export``.
    """
    if sub_process_path is None:
        if not _is_posix:
            return None
        path = _sub_process_path()
    else:
        path = sub_process_path
    if str(path) != _MDB_EXPORT_COMMAND:
        return None
    if shutil.which(_MDB_EXPORT_COMMAND):
        return None
    return (
        "Reading Arbin .res on Linux/macOS needs mdbtools (provides `mdb-export`). "
        "Debian/Ubuntu: apt install mdbtools. macOS: brew install mdbtools."
    )


def require_mdb_export(sub_process_path: str | None = None) -> None:
    """Raise when posix loads need ``mdb-export`` and it is not on PATH."""
    reason = mdb_export_unavailable_reason(sub_process_path)
    if reason is None:
        return
    raise OptionalDependencyError(reason)


# Names of the tables in the .res db that is used by cellpy
TABLE_NAMES = {
    "normal": "Channel_Normal_Table",
    "global": "Global_Table",
    "aux_global": "Aux_Global_Data_Table",
    "aux": "Auxiliary_Table",
}


class ResReader:
    """Reads Arbin .res files (the Access database); internal to `ArbinResLoader`.

    This was the cellpy 1 ``DataLoader``. Since the Stage 6 P2 port (#1367)
    it no longer subclasses ``BaseLoader``: it only reads the file
    (`parse`, `declarations`, `load_since`); `ArbinResLoader` turns that into
    a `LoaderResult`.

    Parameters from configuration (`config.instruments.Arbin`)::

        - chunk_size: size of chunks to load.
        - max_chunks: max number of chunks to load.
        - use_subprocess: use mdbtools or not.
        - detect_subprocess_need: detect if mdbtools is needed.
        - sub_process_path: path to mdbtools (or similar).
        - office_version: version of office (32 or 64 bit).

    """

    def __init__(self):
        self._name = None
        self._temp_file_path = None
        self._fid = None
        # the column headers defined by Arbin
        self.arbin_headers_normal = self.get_headers_normal()
        self.arbin_headers_global = self.get_headers_global()
        self.arbin_headers_aux_global = self.get_headers_aux_global()
        self.arbin_headers_aux = self.get_headers_aux()

    # -- what BaseLoader used to provide ------------------------------------
    @property
    def name(self):
        """The file being read (an ``OtherPath``)."""
        return self._name

    @name.setter
    def name(self, value):
        from cellpy.internals.connections import OtherPath

        self._name = value if isinstance(value, OtherPath) else OtherPath(value)

    @property
    def temp_file_path(self):
        """Where the file is read from (the file itself when it is local)."""
        return self._temp_file_path

    @temp_file_path.setter
    def temp_file_path(self, value):
        self._temp_file_path = value

    def copy_to_temporary(self):
        """Copy the file to a temporary file, always (also a local one).

        The folder of the copy is also where mdb-export writes its csv files,
        and it is deleted after the read, so it must never be the user's.
        """
        if self.name is None:
            raise ValueError("no file name given to the reader")
        if getattr(self.name, "is_external", False):
            self._temp_file_path = pathlib.Path(self.name.copy())
            self._temp_dir = self._temp_file_path.parent
        else:
            source = pathlib.Path(self.name)
            self._temp_dir = pathlib.Path(tempfile.mkdtemp(prefix="cellpy_res_"))
            target = self._temp_dir / source.name
            shutil.copy2(source, target)
            self._temp_file_path = target

    def _remove_temp_dir(self):
        temp_dir = getattr(self, "_temp_dir", None)
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
            self._temp_dir = None

    def generate_fid(self, value=None):
        self._fid = FileID(self.name if value is None else value)

    @property
    def fid(self):
        if self._fid is None:
            self.generate_fid()
        return self._fid

    @staticmethod
    def get_raw_units():
        """The units in the file."""
        return {
            "current": "A",
            "charge": "Ah",
            "mass": "g",
            "voltage": "V",
        }

    @staticmethod
    def get_headers_normal():
        """Defines the so-called normal column headings for Arbin .res-files"""
        return HeaderDict(
            {
                "aci_phase_angle_txt": "ACI_Phase_Angle",
                "ref_aci_phase_angle_txt": "Reference_ACI_Phase_Angle",
                "ac_impedance_txt": "AC_Impedance",
                "ref_ac_impedance_txt": "Reference_AC_Impedance",  # new
                "charge_capacity_txt": "Charge_Capacity",
                "charge_energy_txt": "Charge_Energy",
                "current_txt": "Current",
                "cycle_index_txt": "Cycle_Index",
                "data_point_txt": "Data_Point",
                "datetime_txt": "DateTime",
                "discharge_capacity_txt": "Discharge_Capacity",
                "discharge_energy_txt": "Discharge_Energy",
                "internal_resistance_txt": "Internal_Resistance",
                "is_fc_data_txt": "Is_FC_Data",
                "step_index_txt": "Step_Index",
                "sub_step_index_txt": "Sub_Step_Index",  # new
                "step_time_txt": "Step_Time",
                "sub_step_time_txt": "Sub_Step_Time",  # new
                "test_id_txt": "Test_ID",
                "test_time_txt": "Test_Time",
                "voltage_txt": "Voltage",
                "ref_voltage_txt": "Reference_Voltage",  # new
                "dv_dt_txt": "dV/dt",
                "frequency_txt": "Frequency",  # new
                "amplitude_txt": "Amplitude",  # new
            }
        )

    @staticmethod
    def get_headers_aux():
        """Defines the so-called auxiliary table column headings for Arbin .res-files"""
        return HeaderDict(
            {
                "test_id_txt": "Test_ID",
                "data_point_txt": "Data_Point",
                "aux_index_txt": "Auxiliary_Index",
                "data_type_txt": "Data_Type",
                "x_value_txt": "X",
                "x_dt_value": "dX_dt",
            }
        )

    @staticmethod
    def get_headers_aux_global():
        """Defines the so-called auxiliary global column headings for Arbin .res-files"""
        return HeaderDict(
            {
                "channel_index_txt": "Channel_Index",
                "aux_index_txt": "Auxiliary_Index",
                "data_type_txt": "Data_Type",
                "aux_name_txt": "Nickname",
                "aux_unit_txt": "Unit",
            }
        )

    @staticmethod
    def get_headers_global():
        """Defines the so-called global column headings for Arbin .res-files"""
        return HeaderDict(
            {
                "applications_path_txt": "Applications_Path",
                "channel_index_txt": "Channel_Index",
                "channel_number_txt": "Channel_Number",
                "channel_type_txt": "Channel_Type",
                "comments_txt": "Comments",
                "creator_txt": "Creator",
                "daq_index_txt": "DAQ_Index",
                "item_id_txt": "Item_ID",
                "log_aux_data_flag_txt": "Log_Aux_Data_Flag",
                "log_chanstat_data_flag_txt": "Log_ChanStat_Data_Flag",
                "log_event_data_flag_txt": "Log_Event_Data_Flag",
                "log_smart_battery_data_flag_txt": "Log_Smart_Battery_Data_Flag",
                "mapped_aux_conc_cnumber_txt": "Mapped_Aux_Conc_CNumber",
                "mapped_aux_di_cnumber_txt": "Mapped_Aux_DI_CNumber",
                "mapped_aux_do_cnumber_txt": "Mapped_Aux_DO_CNumber",
                "mapped_aux_flow_rate_cnumber_txt": "Mapped_Aux_Flow_Rate_CNumber",
                "mapped_aux_ph_number_txt": "Mapped_Aux_PH_Number",
                "mapped_aux_pressure_number_txt": "Mapped_Aux_Pressure_Number",
                "mapped_aux_temperature_number_txt": "Mapped_Aux_Temperature_Number",
                "mapped_aux_voltage_number_txt": "Mapped_Aux_Voltage_Number",
                "schedule_file_name_txt": "Schedule_File_Name",  # KEEP FOR CELLPY FILE FORMAT
                "start_datetime_txt": "Start_DateTime",
                "test_id_txt": "Test_ID",  # KEEP FOR CELLPY FILE FORMAT
                "test_name_txt": "Test_Name",  # KEEP FOR CELLPY FILE FORMAT
            }
        )

    @staticmethod
    def get_raw_limits():
        """The limits used to find the step types."""
        return {
            "current_hard": 0.000_000_000_000_1,
            "current_soft": 0.000_01,
            "stable_current_hard": 2.0,
            "stable_current_soft": 4.0,
            "stable_voltage_hard": 2.0,
            "stable_voltage_soft": 4.0,
            "stable_charge_hard": 0.001,
            "stable_charge_soft": 5.0,
            "ir_change": 0.00001,
        }

    @staticmethod
    def _find_odbc_driver(dbloader):
        """The Access driver to use: an installed one, else the one in the configuration."""
        if not _settings.arbin_search_for_odbc_driver():
            if check64bit(current_system="python"):
                return "{Microsoft Access Driver (*.mdb, *.accdb)}"
            return "Microsoft Access Driver (*.mdb)"

        logger.debug("Searching for odbc drivers")
        try:
            drivers = [driver for driver in dbloader.drivers() if "Microsoft Access Driver" in driver]
        except AttributeError as e:
            logger.warning("ODBC drivers not found: %s", e)
            drivers = []
        logger.debug(f"Found these: {drivers}")
        if drivers:
            return drivers[0]

        if _is_macos:
            return "/usr/local/lib/libmdbodbc.dylib"
        driver = getattr(config.instruments.Arbin, "odbc_driver", None)
        if driver:
            logger.debug("Using driver dll from config file")
        else:
            logger.warning(
                "Could not find any odbc-drivers suitable for .res-type "
                "files. Check out the homepage of pyodbc for info on "
                "installing drivers. One solution that might work is "
                "downloading the Microsoft Access database engine (in "
                "correct bytes (32 or 64)) from: "
                "https://www.microsoft.com/en-us/download/"
                "details.aspx?id=13255 . Or install mdbtools and set it "
                "up (check the cellpy docs for help)."
            )
        return driver

    def _get_res_connector(self, temp_filename):
        """Returns the ODBC connection string for the .res-file"""
        dbloader = _get_dbloader()
        if dbloader is None:
            search_for_odbc_drivers = _settings.arbin_search_for_odbc_driver()
            txt = f"odbc={_settings.arbin_odbc()!r}\n"
            txt += f"{search_for_odbc_drivers=}\n"
            txt += f"use_subprocess: {_use_subprocess()}\n"
            txt += f"detect_subprocess_need={config.instruments.Arbin.detect_subprocess_need}\n"
            txt += f"{current_platform=}\n"
            raise OptionalDependencyError(
                f"Reading Arbin .res over ODBC needs {_settings.arbin_odbc()}, which could not be imported. "
                f'pyodbc comes with:  pip install "cellpy[arbin]"\n{txt}'
            )

        constr = f"Driver={self._find_odbc_driver(dbloader)};Dbq={temp_filename};ExtendedAnsiSQL=1;"
        logger.debug(f"constr: {constr}")
        return constr

    def _get_connection_or_engine(self, temp_filename):
        """The sqlalchemy engine for the .res-file (needs sqlalchemy-access)."""
        sa = _sqlalchemy()
        connection_url = sa.engine.URL.create(
            "access+pyodbc", query={"odbc_connect": self._get_res_connector(temp_filename)}
        )
        try:
            return sa.create_engine(connection_url)
        except sa.exc.NoSuchModuleError as e:
            raise OptionalDependencyError(
                'Reading Arbin .res over ODBC needs sqlalchemy-access: pip install "cellpy[arbin]"'
            ) from e

    def _query_table(self, table_name, connection, test_ids=None):
        """The whole table, or the rows for the given tests."""
        sa = _sqlalchemy()

        logger.debug(f"reading {table_name}")
        sql = f"select * from {table_name}"
        if test_ids is not None:
            sql += f" where {self._is_one_of(test_ids)}"
        logger.debug(f"sql statement: {sql}")
        return pd.read_sql_query(sql=sa.text(sql), con=connection)

    def _make_name_from_frame(self, df, aux_index, data_type, dx_dt=False):
        df_names = df.loc[
            (df[self.arbin_headers_aux_global.aux_index_txt] == aux_index)
            & (df[self.arbin_headers_aux_global.data_type_txt] == data_type),
            :,
        ]
        unit = df_names[self.arbin_headers_aux_global.aux_unit_txt].values[0]
        nick = (
            df_names[self.arbin_headers_aux_global.aux_name_txt].values[0] or aux_index
        )
        if dx_dt:
            name = f"aux_d_{nick}_dt_u_d{unit}_dt"
        else:
            name = f"aux_{nick}_u_{unit}"
        return name

    def _loader_win(
        self,
        file_name,
        temp_filename,
        bad_steps=None,
        dataset_number=None,
        data_points=None,
        **kwargs,
    ):
        """Read the .res-file over ODBC. Options that the reader does not know are ignored."""
        engine = self._get_connection_or_engine(temp_filename)
        try:
            # One connection for all the tables: Access uses about half a second to open a file.
            with engine.connect() as connection:
                _keep_access_loaded()
                data = self._init_data(file_name, self._query_table(TABLE_NAMES["global"], connection), dataset_number)
                test_ids = data._internal_test_number
                normal_df = self._load_res_normal_table(connection, test_ids, bad_steps, data_points)
                number_of_rows = len(normal_df)
                aux_global_data_df = self._query_table(TABLE_NAMES["aux_global"], connection)
                if not aux_global_data_df.empty:
                    aux_df = self._query_table(TABLE_NAMES["aux"], connection, test_ids)
                    normal_df = self._add_aux_columns(normal_df, aux_df, aux_global_data_df)
        finally:
            engine.dispose()

        data.raw = self._in_measured_order(normal_df)
        data.raw_data_files_length.append(number_of_rows)
        return data

    def _in_measured_order(self, normal_df):
        """The rows by data point within each test, and the tests by when they started.

        ``DateTime`` cannot order the rows: it goes back when the clock does (in October).
        ``Test_ID`` cannot order the tests: a later test can have a lower number.
        """
        headers = self.arbin_headers_normal
        started = normal_df.groupby(headers.test_id_txt)[headers.datetime_txt].transform("min")
        return (
            normal_df.assign(_started=started)
            .sort_values(["_started", headers.test_id_txt, headers.data_point_txt])
            .drop(columns="_started")
        )

    def _loader_posix(
        self,
        file_name,
        temp_filename,
        temp_dir,
        bad_steps=None,
        dataset_number=None,
        data_points=None,
        **kwargs,
    ):
        """Read the .res-file with mdb-export. Options that the reader does not know are ignored.

        This is the main loader for posix systems (macos and linux), but is also used for windows
        if the parameter use_subprocess is set to True (e.g. mdbtools' mdb-export.exe).
        """
        tables = self._export_tables(temp_filename, temp_dir)
        data = self._init_data(file_name, pd.read_csv(tables["global"]), dataset_number)
        # A more efficient way could be to read the csv in chunks, and only keep
        # the parts that fulfill the filters.
        normal_df = pd.read_csv(tables["normal"])
        normal_df = self._select_rows(normal_df, data._internal_test_number, bad_steps, data_points)
        number_of_rows = len(normal_df)
        aux_global_data_df = pd.read_csv(tables["aux_global"])
        if not aux_global_data_df.empty:
            normal_df = self._add_aux_columns(normal_df, pd.read_csv(tables["aux"]), aux_global_data_df)

        data.raw = normal_df
        data.raw_data_files_length.append(number_of_rows)
        return data

    def _add_aux_columns(self, normal_df, aux_df, aux_global_data_df):
        """The normal table with one column more for each auxiliary channel."""
        aux_df, aux_global_data_df = self._aux_to_wide(aux_df, aux_global_data_df)
        aux_df = self._rename_aux_cols(aux_df, aux_global_data_df)
        if aux_df.empty:
            return normal_df
        return self._join_aux_to_normal(aux_df, normal_df)

    def _join_aux_to_normal(self, aux_df, normal_df):
        normal_df.set_index(self.arbin_headers_normal.data_point_txt, inplace=True)
        normal_df = normal_df.join(aux_df, how="left")
        normal_df.reset_index(inplace=True)
        return normal_df

    def _rename_aux_cols(self, aux_df, aux_global_data_df):
        aux_dfs = []
        for value_column, is_derivative in (
            (self.arbin_headers_aux.x_value_txt, False),
            (self.arbin_headers_aux.x_dt_value, True),
        ):
            if value_column in aux_df.columns:
                values = aux_df[value_column].copy()
                values.columns = [
                    self._make_name_from_frame(aux_global_data_df, aux_index, data_type, is_derivative)
                    for data_type, aux_index in values.columns
                ]
                aux_dfs.append(values)
        return pd.concat(aux_dfs, axis=1)

    def _aux_to_wide(self, aux_df, aux_global_data_df):
        aux_df = aux_df.drop(self.arbin_headers_aux.test_id_txt, axis=1)
        keys = [
            self.arbin_headers_aux.data_point_txt,
            self.arbin_headers_aux.aux_index_txt,
            self.arbin_headers_aux.data_type_txt,
        ]
        aux_df = aux_df.set_index(keys=keys)
        aux_df = aux_df.unstack(2).unstack(1).dropna(axis=1)
        aux_global_data_df = aux_global_data_df.fillna(0)
        return aux_df, aux_global_data_df

    def parse(self, source, **kwargs):
        """Vendor stage: read the .res into a frame with **Arbin** names.

        This is where the vendor part of arbin ends: reading the Access database (ODBC on Windows,
        mdbtools on posix) and assembling the normal data table. Everything
        after — the rename to native columns, the datetime conversion — is
        declared and handled by ``harmonize()``.

        A file with several tests gives the rows of all of them, unless
        ``dataset_number`` selects some.

        Args:
            source (str): path to .res file.
            bad_steps (list of tuples): (c, s) tuples of steps s (in cycle c)
                to skip loading.
            dataset_number (int): the data set number ('Test-ID') to select if you are dealing
                with arbin files with more than one data-set.
            data_points (tuple of ints): load only data from data_point[0] to
                    data_point[1] (use None for infinite).

        Returns:
            The normal table with Arbin column names — ``DateTime`` still an
            Excel serial, capacities as the file stores them.
        """
        import polars as pl

        self.name = source
        self.copy_to_temporary()

        start_time = time.time()
        use_mdbtools = _use_subprocess() or _is_posix
        try:
            if use_mdbtools:
                data = self._loader_posix(
                    self.name,
                    self.temp_file_path,
                    self.temp_file_path.parent,
                    **kwargs,
                )
            else:
                data = self._loader_win(self.name, self.temp_file_path, **kwargs)
        finally:
            self._remove_temp_dir()

        if DEBUG_MODE:
            memory_use = humanize_bytes(data.raw.memory_usage().sum())
            logger.debug(f"memory usage for loaded data: {memory_use}")
            logger.debug(f"time used: {(time.time() - start_time):2.4f} s")

        # ArbinResLoader.load takes the metadata from here.
        self._parsed_data = data
        frame = pl.from_pandas(data.raw.reset_index(drop=True))
        # Remember the vendor columns so declarations() can build aux_map /
        # dropped without re-reading the Access file.
        self._parsed_vendor_columns = tuple(frame.columns)
        self._parsed = True
        return frame

    def load_since(self, source, marker=None):
        """Rows with ``Data_Point`` above the marker (`SupportsIncrementalLoad`, #780).

        Seeks on ``LoadMarker.last_source_datapoint_num`` through the
        ``data_points`` filter the normal-table read already has. The
        returned marker is one below the first ``Data_Point`` of the last
        cycle read, so the next call re-reads that cycle whole (see
        ``cellpy.readers.instruments.incremental``). Scoped to a single test
        like ``parse()``.
        """
        import polars as pl

        from cellpy.readers.instruments.contract import IncrementalChunk, LoadMarker
        from cellpy.readers.instruments.harmonize import harmonize
        from cellpy.readers.instruments.incremental import last_cycle_start, vendor_column

        since = None if marker is None else marker.last_source_datapoint_num
        if marker is None:
            marker = LoadMarker()
        data_points = None if since is None else (int(since) + 1, None)

        vendor = self.parse(source, data_points=data_points)
        self._parsed_data = None
        if vendor.height == 0:
            return IncrementalChunk(new_raw=pl.DataFrame(), marker=marker)

        declarations = self.declarations()
        new_raw = harmonize(vendor, declarations, strict=False)
        rewind = last_cycle_start(vendor, vendor_column(declarations, "cycle_num"))
        datapoint_column = vendor_column(declarations, "datapoint_num")
        cycle_start = int(vendor.get_column(datapoint_column)[rewind])
        return IncrementalChunk(
            new_raw=new_raw,
            marker=LoadMarker(last_source_datapoint_num=cycle_start - 1),
        )

    def declarations(self):
        """Declarations for arbin's normal table.

        Derived, not hand-written: ``get_headers_normal()`` is already a
        ``{cellpy attr → Arbin column}`` map — the same shape the configuration
        loaders carry as ``normal_headers_renaming_dict`` — so inverting it and
        composing with cellpy-core's legacy→native map (via
        ``derive_column_maps``) gives Arbin → native and the provenance rule for
        free (``Test_ID`` is not mapped onto the framework ``test_id``).

        Wide-aux columns (``aux_<nick>_u_<unit>``) are already on the vendor
        frame after the Access read; they are declared via ``aux_map`` so
        ``harmonize()`` keeps them under the native
        ``aux_<quantity>_<name>`` scheme instead of warn-and-dropping them
        (Phase C).
        """
        from cellpycore.units import CellpyUnits

        from cellpy.readers.instruments._aux_map import aux_map_from_columns
        from cellpy.readers.instruments.config_declarations import derive_column_maps
        from cellpy.readers.instruments.declarations import LoaderDeclarations

        if not getattr(self, "_parsed", False):
            raise LoaderError(
                "arbin_res.declarations() was called before parse()."
            )

        # cellpy attr -> Arbin column is what get_headers_normal() returns;
        # derive_column_maps wants attr -> vendor, which is the same thing.
        renaming = dict(self.arbin_headers_normal)
        column_map, passthrough, _ = derive_column_maps(renaming)

        vendor_columns = list(getattr(self, "_parsed_vendor_columns", ()))
        claimed = set(column_map) | set(passthrough)
        aux_map = aux_map_from_columns(vendor_columns, already_declared=claimed)
        # Anything still unrecognised after aux_map is a deliberate discard
        # (Test_ID, PulseStage*, TC_Counter*, ACR, …) — list it, so that there
        # is no warning for every Arbin file with those columns. Test_ID goes first.
        dropped = sorted(
            (column for column in vendor_columns if column not in claimed and column not in aux_map),
            key=lambda column: column != "Test_ID",
        )

        raw_units = {
            key: value
            for key, value in self.get_raw_units().items()
            if hasattr(CellpyUnits(), key)
        }
        return LoaderDeclarations(
            column_map=column_map,
            raw_units=CellpyUnits(**raw_units),
            passthrough=passthrough,
            aux_map=aux_map,
            dropped=tuple(dropped),
            # Arbin stores DateTime as an Excel serial (days since 1899-12-30);
            # harmonize() derives epoch_time_utc from it.
            datetime_kind="excel_serial",
        )

    @staticmethod
    def _export_tables(temp_filename, temp_dir) -> dict:
        """Export the tables to csv files with mdb-export; returns their paths (keys as in ``TABLE_NAMES``)."""
        import subprocess

        sub_process_path = _sub_process_path()
        logger.debug(f"using {sub_process_path} on {current_platform}")
        require_mdb_export(sub_process_path)

        csv_files = {}
        for key, table_name in TABLE_NAMES.items():
            csv_files[key] = os.path.join(temp_dir, f"{key}_tmp.csv")
            with open(csv_files[key], "w") as f:
                try:
                    subprocess.call([sub_process_path, temp_filename, table_name], stdout=f)
                except FileNotFoundError:
                    require_mdb_export(sub_process_path)
                    logger.critical(f"Could not run {sub_process_path} on {temp_filename}")
                    raise
            logger.debug(f"ran mdb-export {csv_files[key]} {table_name}")
        return csv_files

    @staticmethod
    def _as_list_of_steps(bad_steps) -> list:
        """``bad_steps`` as (cycle, step) pairs. One pair on its own is allowed."""
        if bad_steps is None:
            return []
        if not isinstance(bad_steps, (list, tuple)):
            bad_steps = [bad_steps]
        if not isinstance(bad_steps[0], (list, tuple)):
            bad_steps = [bad_steps]
        return bad_steps

    def _select_rows(self, normal_df, test_ids, bad_steps, data_points):
        """The rows of the normal table that were asked for.

        ``_build_normal_table_query`` does the same in sql.
        """
        headers = self.arbin_headers_normal
        normal_df = normal_df[normal_df[headers.test_id_txt].isin(test_ids)]
        if _settings.arbin_sort_if_subprocess():
            normal_df = normal_df.sort_values(headers.data_point_txt)

        for bad_cycle, bad_step in self._as_list_of_steps(bad_steps):
            logger.debug(f"bad_step def: [c={bad_cycle}, s={bad_step}]")
            is_bad = (normal_df[headers.cycle_index_txt] == bad_cycle) & (normal_df[headers.step_index_txt] == bad_step)
            normal_df = normal_df.loc[~is_bad, :]

        if config.reader.limit_loaded_cycles:
            cycles = normal_df[headers.cycle_index_txt]
            if len(config.reader.limit_loaded_cycles) > 1:
                c1, c2 = config.reader.limit_loaded_cycles
                normal_df = normal_df.loc[(cycles > c1) & (cycles < c2), :]
            else:
                normal_df = normal_df.loc[cycles == config.reader.limit_loaded_cycles[0], :]

        if data_points is not None:
            d1, d2 = data_points
            if d1 is not None:
                normal_df = normal_df.loc[normal_df[headers.data_point_txt] >= d1, :]
            if d2 is not None:
                normal_df = normal_df.loc[normal_df[headers.data_point_txt] <= d2, :]
        return normal_df

    def _init_data(self, file_name, global_data_df, test_no=None):
        data = Data()
        data.loaded_from = file_name
        self.generate_fid()

        headers = self.arbin_headers_global
        available_tests = global_data_df[headers.test_id_txt]
        logger.debug(f"number of datasets: {len(available_tests)}")
        if test_no is None:
            selected_global_data_df = global_data_df
            data._internal_test_number = available_tests.values
        else:
            logger.info(f"Dataset number given: {test_no}")
            logger.info(f"Available dataset numbers: {available_tests}")
            if not isinstance(test_no, (tuple, list)):
                test_no = [test_no]

            selected_global_data_df = global_data_df.loc[available_tests.isin(test_no), :]
            if selected_global_data_df.empty:
                raise NoDataFound(f"Could not find any test with test-ID(s) {test_no}")
            data._internal_test_number = test_no

        # only picking the first entry (assuming only one cell pr file and channel)
        def first(header):
            return selected_global_data_df[header].values[0]

        data.channel_index = int(first(headers.channel_index_txt))
        data.creator = first(headers.creator_txt)
        data.test_ID = global_data_df[headers.item_id_txt].values[0]
        data.schedule_file_name = first(headers.schedule_file_name_txt)
        # TODO: convert to datetime:
        data.start_datetime = first(headers.start_datetime_txt)
        data.test_name = first(headers.test_name_txt)

        # vendor metadata mining (issue #508, V2-08): Comments -> comment,
        # only when non-empty and the box still holds its default.
        try:
            comments = first(headers.comments_txt)
        except (KeyError, IndexError):
            comments = None
        # empty values differ by platform (Windows ODBC: '', Linux mdbtools:
        # NaN) - only map a real, non-empty string
        if (
            isinstance(comments, str)
            and comments.strip()
            and data.meta_common.comment in (None, "")
        ):
            data.meta_common.comment = comments

        data.raw_data_files.append(self.fid)
        return data

    def _is_one_of(self, test_ids) -> str:
        """Sql condition that selects the tests."""
        return f"{self.arbin_headers_normal.test_id_txt} in ({','.join(str(test_id) for test_id in test_ids)})"

    def _build_normal_table_query(self, test_ids, bad_steps, data_points) -> str:
        """Sql that gives the rows of the normal table that were asked for.

        ``_select_rows`` does the same for the csv files.
        """
        headers = self.arbin_headers_normal
        conditions = [self._is_one_of(test_ids)]

        for bad_cycle, bad_step in self._as_list_of_steps(bad_steps):
            logger.debug(f"bad_step def: [c={bad_cycle}, s={bad_step}]")
            conditions.append(f"NOT ({headers.cycle_index_txt}={bad_cycle} AND {headers.step_index_txt}={bad_step})")

        limits = config.reader.limit_loaded_cycles
        if limits:
            if len(limits) > 1:
                conditions.append(f"{headers.cycle_index_txt}>{int(limits[0])}")
                conditions.append(f"{headers.cycle_index_txt}<{int(limits[-1])}")
            else:
                conditions.append(f"{headers.cycle_index_txt}={int(limits[0])}")

        if data_points is not None:
            d1, d2 = data_points
            if d1 is not None:
                conditions.append(f"{headers.data_point_txt}>={int(d1)}")
            if d2 is not None:
                conditions.append(f"{headers.data_point_txt}<={int(d2)}")

        columns = ", ".join([headers.test_id_txt, *MINIMUM_SELECTION]) if config.reader.select_minimal else "*"
        return (
            f"select {columns} from {TABLE_NAMES['normal']} "
            f"where {' AND '.join(conditions)} order by {headers.datetime_txt}"
        )

    def _load_res_normal_table(self, connection, test_ids, bad_steps, data_points):
        """The rows of the normal table that were asked for, read over ODBC."""
        sql = self._build_normal_table_query(test_ids, bad_steps, data_points)
        logger.debug(f"sql statement: {sql}")
        query = _sqlalchemy().text(sql)
        chunk_size = config.instruments.Arbin.chunk_size
        if not chunk_size:
            return pd.read_sql_query(sql=query, con=connection)
        logger.debug(f"chunk-size: {chunk_size}")
        return self._join_chunks(pd.read_sql_query(sql=query, con=connection, chunksize=chunk_size))

    @staticmethod
    def _join_chunks(chunks):
        """One frame from the chunks.

        Stops at ``max_chunks`` (if set), or when there is no memory for more.
        """
        max_chunks = config.instruments.Arbin.max_chunks
        joined = None
        for number, chunk in enumerate(chunks):
            if max_chunks and number >= max_chunks:
                logger.debug(f"stopped after {max_chunks} chunks (max_chunks)")
                break
            try:
                joined = pd.concat([joined, chunk], ignore_index=True)
            except MemoryError:
                logger.error(
                    f" - Could not read complete file (MemoryError). Chunks loaded: {number} "
                    f"(chunk size: {config.instruments.Arbin.chunk_size})"
                )
                break
        return joined


class ArbinResLoader:
    """Loader for Arbin .res files (Stage 6 P2, #1367).

    Reading needs mdbtools on posix and ODBC on Windows (see
    `require_mdb_export`). A file with several tests gives one frame with
    all of them, as the harmonized path did before the port.
    """

    name = "arbin_res"
    instrument = "arbin"
    supported_suffixes = (".res",)
    #: Framework-facing extras (not part of the contract).
    raw_units = ResReader.get_raw_units()
    raw_limits = ResReader.get_raw_limits()

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        """
        Args:
            keep_passthrough: keep columns ``harmonize`` passes through
                without a native name (``date_time``, ...). ``False`` gives
                native columns only; ``from_raw`` passes ``True``.
        """
        self.keep_passthrough = keep_passthrough
        self._reader = None

    def can_load(self, source) -> bool:
        return pathlib.Path(source).suffix.lower() in self.supported_suffixes

    def parse(self, source, **kwargs):
        """Vendor stage: the normal table (plus wide aux columns) with Arbin names (polars)."""
        self._reader = ResReader()
        return self._reader.parse(source, **kwargs)

    def declarations(self):
        """Declarations for the most recently parsed file (aux columns depend on it)."""
        if self._reader is None:
            raise LoaderError("arbin_res.declarations() was called before parse().")
        return self._reader.declarations()

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for ``source``.

        ``kwargs`` go to the reader (``data_points``, ``dataset_number``,
        ``bad_steps``).
        """
        from cellpy.readers.instruments.porting import harmonized_result
        from cellpy.readers.test_meta import draft_test_meta

        reader = ResReader()
        try:
            vendor = reader.parse(source, **kwargs)
            declarations = reader.declarations()
        except (LoaderError, NoDataFound, OptionalDependencyError):
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not read {source}: {exc}") from exc
        shell = reader._parsed_data
        reader._parsed_data = None
        test_meta = draft_test_meta(shell)
        # Keep Arbin's own test id and the file's comment, as the legacy
        # loader stored them.
        test_id = getattr(shell.meta_test_dependent, "test_ID", None)
        try:
            test_meta.test_id = 0 if test_id is None else int(test_id)
        except (TypeError, ValueError):
            test_meta.test_id = 0
        comment = getattr(shell.meta_common, "comment", None)
        if isinstance(comment, str) and comment.strip():
            test_meta.comment = comment
        return (
            harmonized_result(
                self.name,
                source,
                vendor,
                declarations,
                test_meta=test_meta,
                keep_passthrough=self.keep_passthrough,
            ),
        )

    def load_since(self, source, marker=None):
        """Rows with ``Data_Point`` above the marker (`SupportsIncrementalLoad`, #780)."""
        return ResReader().load_since(source, marker)


LOADER = ArbinResLoader
