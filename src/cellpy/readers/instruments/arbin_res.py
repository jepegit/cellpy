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
Test_ID                          raw ``test_id`` column during intra-file
                                 multi-test stitching (``_merge``); overwritten
                                 with the compact key after load
Applications_Path,               deliberately dropped (tester housekeeping,
Channel_Number, Channel_Type,    no metadata value)
DAQ_Index, Log_* flags,
Mapped_Aux_* columns
===============================  ==============================================
"""
import cellpy.config as config

import logging
import os
import pathlib
import platform
import shutil
import sys
import tempfile
import time
import warnings

import numpy as np
import pandas as pd

from cellpy.exceptions import (
    LoaderError,
    NoDataFound,
    NullData,
    OptionalDependencyError,
)
from cellpy.parameters.internal_settings import HeaderDict, get_headers_normal
from cellpy.readers.data_structures import (
    Data,
    FileID,
    check64bit,
    humanize_bytes,
    xldate_as_datetime,
)
from cellpy.readers.instruments import _settings
from cellpy.readers.instruments.base import MINIMUM_SELECTION

logger = logging.getLogger(__name__)

# TODO: use InstrumentSettings (dataclass) from internal_settings instead of HeaderDict.

DEBUG_MODE = config.reader.diagnostics
ALLOW_MULTI_TEST_FILE = False
USE_SQLALCHEMY_ACCESS_ENGINE = True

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
            "pip install cellpy[arbin]"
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
                warnings.warn("COULD NOT LOAD DBLOADER!", ImportWarning)
                module = None
        elif odbc == "pypyodbc":
            try:
                import pypyodbc as module
            except ImportError:
                warnings.warn("COULD NOT LOAD DBLOADER!", ImportWarning)
                module = None
        if DEBUG_MODE:
            logger.debug(f"dbloader: {module}")
        _DBLOADERS[odbc] = module
    return _DBLOADERS[odbc]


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
    "statistic": "Channel_Statistic_Table",
    "aux_global": "Aux_Global_Data_Table",
    "aux": "Auxiliary_Table",
}

SUMMARY_HEADERS_RENAMING_DICT = {
    "test_id_txt": "Test_ID",
    "data_point_txt": "Data_Point",
    "vmax_on_cycle_txt": "Vmax_On_Cycle",
    "charge_time_txt": "Charge_Time",
    "discharge_time_txt": "Discharge_Time",
}

NORMAL_HEADERS_RENAMING_DICT = {
    "aci_phase_angle_txt": "ACI_Phase_Angle",
    "ref_aci_phase_angle_txt": "Reference_ACI_Phase_Angle",
    "ac_impedance_txt": "AC_Impedance",
    "ref_ac_impedance_txt": "Reference_AC_Impedance",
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


class ResReader:
    """Reads Arbin .res files (the Access database); internal to `ArbinResLoader`.

    This was the cellpy 1 ``DataLoader``. Since the Stage 6 P2 port (#1367)
    it no longer subclasses ``BaseLoader``: it only reads the file
    (`parse`, `declarations`, `load_since`); `ArbinResLoader` turns that into
    a `LoaderResult`. The legacy ``loader()`` / ``_merge`` methods are kept
    for reference and direct use but are not on the framework path.

    Parameters from configuration (`config.instruments.Arbin`)::

        - max_res_filesize: break if file size exceeds this limit.
        - chunk_size: size of chunks to load.
        - max_chunks: max number of chunks to load.
        - use_subprocess: use mdbtools or not.
        - detect_subprocess_need: detect if mdbtools is needed.
        - sub_process_path: path to mdbtools (or similar).
        - office_version: version of office (32 or 64 bit).

    """

    instrument_name = "arbin_res"
    raw_ext = "res"

    is_db = False

    def __init__(self, *args, **kwargs):
        self._name = None
        self._temp_file_path = None
        self._fid = None
        self.refuse_copying = False
        # could use __init__(self, cellpydata_object) and
        # set self.logger = cellpydata_object.logger etc.
        # then remember to include that as prm in "out of class" functions
        # self.prms = prms
        self.raw_ext = "res"
        self.logger = logging.getLogger(__name__)
        # use the following prm to limit to loading only
        # one cycle or from cycle>x to cycle<x+n
        # config.reader.limit_loaded_cycles = [cycle from, cycle to]

        self.arbin_headers_normal = (
            self.get_headers_normal()
        )  # the column headers defined by Arbin
        self.cellpy_headers_normal = (
            get_headers_normal()
        )  # the column headers defined by cellpy
        self.arbin_headers_global = self.get_headers_global()
        self.arbin_headers_aux_global = self.get_headers_aux_global()
        self.arbin_headers_aux = self.get_headers_aux()
        self.current_chunk = 0  # use this to set chunks to load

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

        The read deletes its input file when it is done (``_load_from_tmp_files``
        and ``_clean_up_loadres``), so it must never be the user's file.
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
    def identify_last_data_point(data):
        from cellpy.readers import data_structures as core

        return core.identify_last_data_point(data)

    @staticmethod
    def get_raw_units():
        raw_units = dict()
        raw_units["current"] = "A"
        raw_units["charge"] = "Ah"
        raw_units["mass"] = "g"
        raw_units["voltage"] = "V"
        return raw_units

    @staticmethod
    def get_headers_normal():
        """Defines the so-called normal column headings for Arbin .res-files"""
        headers = HeaderDict()
        # - normal (raw-data) column headings (specific for Arbin)

        headers["aci_phase_angle_txt"] = "ACI_Phase_Angle"
        headers["ref_aci_phase_angle_txt"] = "Reference_ACI_Phase_Angle"

        headers["ac_impedance_txt"] = "AC_Impedance"
        headers["ref_ac_impedance_txt"] = "Reference_AC_Impedance"  # new

        headers["charge_capacity_txt"] = "Charge_Capacity"
        headers["charge_energy_txt"] = "Charge_Energy"
        headers["current_txt"] = "Current"
        headers["cycle_index_txt"] = "Cycle_Index"
        headers["data_point_txt"] = "Data_Point"
        headers["datetime_txt"] = "DateTime"
        headers["discharge_capacity_txt"] = "Discharge_Capacity"
        headers["discharge_energy_txt"] = "Discharge_Energy"
        headers["internal_resistance_txt"] = "Internal_Resistance"

        headers["is_fc_data_txt"] = "Is_FC_Data"
        headers["step_index_txt"] = "Step_Index"
        headers["sub_step_index_txt"] = "Sub_Step_Index"  # new

        headers["step_time_txt"] = "Step_Time"
        headers["sub_step_time_txt"] = "Sub_Step_Time"  # new

        headers["test_id_txt"] = "Test_ID"
        headers["test_time_txt"] = "Test_Time"

        headers["voltage_txt"] = "Voltage"
        headers["ref_voltage_txt"] = "Reference_Voltage"  # new

        headers["dv_dt_txt"] = "dV/dt"
        headers["frequency_txt"] = "Frequency"  # new
        headers["amplitude_txt"] = "Amplitude"  # new

        return headers

    @staticmethod
    def get_headers_aux():
        """Defines the so-called auxiliary table column headings for Arbin .res-files"""
        headers = HeaderDict()
        # - aux column headings (specific for Arbin)
        headers["test_id_txt"] = "Test_ID"
        headers["data_point_txt"] = "Data_Point"
        headers["aux_index_txt"] = "Auxiliary_Index"
        headers["data_type_txt"] = "Data_Type"
        headers["x_value_txt"] = "X"
        headers["x_dt_value"] = "dX_dt"
        return headers

    @staticmethod
    def get_headers_aux_global():
        """Defines the so-called auxiliary global column headings for Arbin .res-files"""
        headers = HeaderDict()
        # - aux global column headings (specific for Arbin)
        headers["channel_index_txt"] = "Channel_Index"
        headers["aux_index_txt"] = "Auxiliary_Index"
        headers["data_type_txt"] = "Data_Type"
        headers["aux_name_txt"] = "Nickname"
        headers["aux_unit_txt"] = "Unit"
        return headers

    @staticmethod
    def get_headers_global():
        """Defines the so-called global column headings for Arbin .res-files"""
        headers = HeaderDict()
        # - global column headings (specific for Arbin)
        headers["applications_path_txt"] = "Applications_Path"
        headers["channel_index_txt"] = "Channel_Index"
        headers["channel_number_txt"] = "Channel_Number"
        headers["channel_type_txt"] = "Channel_Type"
        headers["comments_txt"] = "Comments"
        headers["creator_txt"] = "Creator"
        headers["daq_index_txt"] = "DAQ_Index"
        headers["item_id_txt"] = "Item_ID"
        headers["log_aux_data_flag_txt"] = "Log_Aux_Data_Flag"
        headers["log_chanstat_data_flag_txt"] = "Log_ChanStat_Data_Flag"
        headers["log_event_data_flag_txt"] = "Log_Event_Data_Flag"
        headers["log_smart_battery_data_flag_txt"] = "Log_Smart_Battery_Data_Flag"
        headers["mapped_aux_conc_cnumber_txt"] = "Mapped_Aux_Conc_CNumber"
        headers["mapped_aux_di_cnumber_txt"] = "Mapped_Aux_DI_CNumber"
        headers["mapped_aux_do_cnumber_txt"] = "Mapped_Aux_DO_CNumber"
        headers["mapped_aux_flow_rate_cnumber_txt"] = "Mapped_Aux_Flow_Rate_CNumber"
        headers["mapped_aux_ph_number_txt"] = "Mapped_Aux_PH_Number"
        headers["mapped_aux_pressure_number_txt"] = "Mapped_Aux_Pressure_Number"
        headers["mapped_aux_temperature_number_txt"] = "Mapped_Aux_Temperature_Number"
        headers["mapped_aux_voltage_number_txt"] = "Mapped_Aux_Voltage_Number"
        headers["schedule_file_name_txt"] = (
            "Schedule_File_Name"  # KEEP FOR CELLPY FILE FORMAT
        )
        headers["start_datetime_txt"] = "Start_DateTime"
        headers["test_id_txt"] = "Test_ID"  # KEEP FOR CELLPY FILE FORMAT
        headers["test_name_txt"] = "Test_Name"  # KEEP FOR CELLPY FILE FORMAT
        return headers

    @staticmethod
    def get_raw_limits():
        raw_limits = dict()
        raw_limits["current_hard"] = 0.000_000_000_000_1
        raw_limits["current_soft"] = 0.000_01
        raw_limits["stable_current_hard"] = 2.0
        raw_limits["stable_current_soft"] = 4.0
        raw_limits["stable_voltage_hard"] = 2.0
        raw_limits["stable_voltage_soft"] = 4.0
        raw_limits["stable_charge_hard"] = 0.001
        raw_limits["stable_charge_soft"] = 5.0
        raw_limits["ir_change"] = 0.00001
        return raw_limits

    def _get_res_connector(self, temp_filename):
        """Returns a connection to the .res-file"""

        dbloader = _get_dbloader()
        search_for_odbc_drivers = _settings.arbin_search_for_odbc_driver()
        driver_dll = getattr(config.instruments.Arbin, "odbc_driver", None)
        if dbloader is None:
            txt = f"odbc={_settings.arbin_odbc()!r}\n"
            txt += f"{search_for_odbc_drivers=}\n"
            txt += f"use_subprocess: {_use_subprocess()}\n"
            txt += f"detect_subprocess_need={config.instruments.Arbin.detect_subprocess_need}\n"
            txt += f"{current_platform=}\n"
            raise ValueError(f"Something went seriously wrong.dbloader is None.\n{txt}")

        if search_for_odbc_drivers:
            logger.debug("Searching for odbc drivers")
            try:
                drivers = [
                    driver
                    for driver in dbloader.drivers()
                    if "Microsoft Access Driver" in driver
                ]
                logger.debug(f"Found these: {drivers}")
                driver = drivers[0]

            except AttributeError as e:
                logger.warning("ODBC drivers not found: %s", e)

            except IndexError as e:
                logger.debug("Unfortunately, it seems the list of drivers is emtpy.")
                logger.debug("Use driver-name from config (if existing).")
                driver = driver_dll
                if _is_macos:
                    driver = "/usr/local/lib/libmdbodbc.dylib"
                else:
                    if not driver:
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
                    else:
                        logger.debug("Using driver dll from config file")
                        logger.debug(f"driver dll: {driver}")

            self.logger.debug(f"odbc constr: {driver}")

        else:
            is64bit_python = check64bit(current_system="python")
            if is64bit_python:
                driver = "{Microsoft Access Driver (*.mdb, *.accdb)}"
            else:
                driver = "Microsoft Access Driver (*.mdb)"
            self.logger.debug(f"odbc constr: {driver}")

        constr = f"Driver={driver};Dbq={temp_filename};ExtendedAnsiSQL=1;"
        logger.debug(f"constr: {constr}")

        return constr

    def _get_connection_or_engine(self, temp_filename):
        sa = _sqlalchemy()
        # updated to use sqlalchemy - needs sqlalchemy-access
        constr = self._get_res_connector(temp_filename)
        self.logger.debug(f"constr str: {constr}")
        connection_url = sa.engine.URL.create(
            "access+pyodbc", query={"odbc_connect": constr}
        )
        engine = sa.create_engine(connection_url)
        return engine

    def _clean_up_loadres(self, cur, conn, filename):
        if cur is not None:
            cur.close()  # adodbapi
        if conn is not None:
            conn.close()  # adodbapi
        if os.path.isfile(filename):
            try:
                os.remove(filename)
            except WindowsError as e:
                self.logger.warning("could not remove tmp-file\n%s %s" % (filename, e))

    def _post_process(self, data):
        fix_datetime = True
        # Polars Phase A (#457): keys live in columns, never in an index —
        # the loader no longer promotes data_point to the raw index (the
        # cellpy-file v8 writer still sets it at the storage boundary).
        set_index = False
        rename_headers = True

        # TODO:  insert post-processing and div tests here
        #    - check dtypes

        # Remark that we also set index during saving the file to hdf5 if
        #   it is not set.

        if rename_headers:
            columns = {}
            for key in self.arbin_headers_normal:
                old_header = NORMAL_HEADERS_RENAMING_DICT[key]
                new_header = self.cellpy_headers_normal[key]
                columns[old_header] = new_header

            data.raw.rename(index=str, columns=columns, inplace=True)
            try:
                # TODO: check if summary df is existing (to only check if it is
                #  empty will give an error later!)
                columns = {}
                for key, old_header in SUMMARY_HEADERS_RENAMING_DICT.items():
                    try:
                        columns[old_header] = self.cellpy_headers_normal[key]
                    except KeyError:
                        columns[old_header] = old_header.lower()
                data.summary.rename(index=str, columns=columns, inplace=True)
            except Exception as e:
                txt = (
                    f"Exception raised ({e})\n"
                    f"key: {key} old_header: {old_header}"
                    f"cellpy headers normal type {type(self.cellpy_headers_normal)}"
                )
                raise Exception(txt)

        if fix_datetime:
            h_datetime = self.cellpy_headers_normal.datetime_txt
            logger.debug("converting to datetime format")
            # print(data.raw.columns)
            data.raw[h_datetime] = data.raw[h_datetime].apply(
                xldate_as_datetime, option="to_datetime"
            )

            h_datetime = h_datetime
            if h_datetime in data.summary:
                data.summary[h_datetime] = data.summary[h_datetime].apply(
                    xldate_as_datetime, option="to_datetime"
                )

        if set_index:
            hdr_data_point = self.cellpy_headers_normal.data_point_txt
            if data.raw.index.name != hdr_data_point:
                data.raw = data.raw.set_index(hdr_data_point, drop=False)

        return data

    def _inspect(self, run_data):
        """Inspect the file -> reports to log (debug)"""

        if not any([DEBUG_MODE]):
            return run_data

        if DEBUG_MODE:
            new_cols = run_data.raw.columns
            for col in self.arbin_headers_normal:
                if col not in new_cols:
                    logger.debug(f"Missing col: {col}")
                    # data.raw[col] = np.nan
            return run_data

    def repair(self, file_name):
        """try to repair a broken/corrupted file"""
        raise NotImplementedError("repairing .res files is not supported")

    def _query_table(self, table_name, conn, sql=None):
        sa = _sqlalchemy()

        self.logger.debug(f"reading {table_name}")
        if sql is None:
            sql = f"select * from {table_name}"
        self.logger.debug(f"sql statement: {sql}")
        with conn.connect() as connection:
            df = pd.read_sql_query(sql=sa.text(sql), con=connection)
        return df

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
        *args,
        bad_steps=None,
        dataset_number=None,
        data_points=None,
        **kwargs,
    ):
        conn = None

        table_name_global = TABLE_NAMES["global"]
        table_name_aux_global = TABLE_NAMES["aux_global"]
        table_name_aux = TABLE_NAMES["aux"]

        table_name_normal = TABLE_NAMES["normal"]

        if DEBUG_MODE:
            time_0 = time.time()

        conn = self._get_connection_or_engine(temp_filename)
        try:
            self.logger.debug("reading global data table")

            global_data_df = self._query_table(table_name=table_name_global, conn=conn)
            tests = global_data_df[self.arbin_headers_normal.test_id_txt]
            number_of_sets = len(tests)
            self.logger.debug(f"number of datasets: {number_of_sets}")

            if dataset_number is not None:
                self.logger.info(f"Dataset number given: {dataset_number}")
                self.logger.info(f"Available dataset numbers: {tests}")
                # check if dataset_number is valid
                #

            else:
                dataset_number = None

            data = self._init_data(file_name, global_data_df, dataset_number)
            self.logger.debug("reading raw-data")
            test_id = data._internal_test_number

            # --------- read stats-data (summary-data) ---------------------

            # --------- read raw-data (normal-data) ------------------------
            length_of_test, normal_df = self._load_res_normal_table(
                conn, test_id, bad_steps, data_points
            )
            # --------- read auxiliary data (aux-data) ---------------------
            normal_df = self._load_win_res_auxiliary_table(
                conn, normal_df, table_name_aux, table_name_aux_global, test_id
            )
            # FIX: error in order by since datetime is not accurate enough (also need sorting on test-time)
            #   sorting dataframe:
            normal_df = normal_df.sort_values(
                by=[
                    self.arbin_headers_normal.datetime_txt,
                    self.arbin_headers_normal.test_time_txt,
                ],
                ascending=True,
            )
            # TODO 216: add order by on test_time as well in sql query
            summary_df = self._load_res_summary_table(conn, test_id)
            if summary_df.empty and config.reader.use_cellpy_stat_file:
                txt = "\nCould not find any summary (stats-file)!"
                txt += "\n -> issue make_summary(use_cellpy_stat_file=False)"
                logger.debug(txt)
                # TODO: Enforce creating a summary df or modify renaming summary df (post process part)
            # normal_df = normal_df.set_index("Data_Point")

            data.summary = summary_df
            if DEBUG_MODE:
                mem_usage = normal_df.memory_usage()
                logger.debug(
                    f"memory usage for "
                    f"loaded data: \n{mem_usage}"
                    f"\ntotal: {humanize_bytes(mem_usage.sum())}"
                )
                logger.debug(f"time used: {(time.time() - time_0):2.4f} s")

            data.raw = normal_df
            data.raw_data_files_length.append(length_of_test)
            return data
        finally:
            if conn is not None:
                conn.dispose()

    def _load_win_res_auxiliary_table(
        self, conn, normal_df, table_name_aux, table_name_aux_global, test_id
    ):
        aux_global_data_df = self._query_table(table_name_aux_global, conn)
        if not aux_global_data_df.empty:
            aux_df = self._get_aux_df(conn, test_id, table_name_aux)
            aux_df, aux_global_data_df = self._aux_to_wide(aux_df, aux_global_data_df)
            aux_df = self._rename_aux_cols(aux_df, aux_global_data_df)

            if not aux_df.empty:
                normal_df = self._join_aux_to_normal(aux_df, normal_df)
        return normal_df

    def _load_posix_res_auxiliary_table(self, aux_global_data_df, aux_df, normal_df):
        if not aux_global_data_df.empty:
            aux_df, aux_global_data_df = self._aux_to_wide(aux_df, aux_global_data_df)
            aux_df = self._rename_aux_cols(aux_df, aux_global_data_df)

            if not aux_df.empty:
                normal_df = self._join_aux_to_normal(aux_df, normal_df)
        return normal_df

    def _join_aux_to_normal(self, aux_df, normal_df):
        # TODO: clean up setting index (Data_Point). This is currently done in _post_process after
        #    the column names are changed to cellpy-column names ("data_point").
        #    It also keeps a copy of the "data_point"
        #    column. And is that really necessary.
        normal_df.set_index(self.arbin_headers_normal.data_point_txt, inplace=True)
        normal_df = normal_df.join(aux_df, how="left")
        normal_df.reset_index(inplace=True)
        return normal_df

    def _rename_aux_cols(self, aux_df, aux_global_data_df):
        aux_dfs = []
        if self.arbin_headers_aux.x_value_txt in aux_df.columns:
            aux_df_x = aux_df[self.arbin_headers_aux.x_value_txt].copy()
            aux_df_x.columns = [
                self._make_name_from_frame(aux_global_data_df, z[1], z[0])
                for z in aux_df_x.columns
            ]
            aux_dfs.append(aux_df_x)
        if self.arbin_headers_aux.x_dt_value in aux_df.columns:
            aux_df_dx_dt = aux_df[self.arbin_headers_aux.x_dt_value].copy()
            aux_df_dx_dt.columns = [
                self._make_name_from_frame(aux_global_data_df, z[1], z[0], True)
                for z in aux_df_dx_dt.columns
            ]
            aux_dfs.append(aux_df_dx_dt)
        aux_df = pd.concat(aux_dfs, axis=1)
        return aux_df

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

    def _get_aux_df(self, conn, test_id, table_name_aux):
        columns_txt = "*"
        test_numbers = "(" + ",".join([str(tn) for tn in test_id]) + ")"
        sql_1 = "select %s " % columns_txt
        sql_2 = "from %s " % table_name_aux
        sql_3 = f"where {self.arbin_headers_normal.test_id_txt} in {test_numbers}"
        sql_4 = ""
        sql_aux = sql_1 + sql_2 + sql_3 + sql_4
        aux_df = self._query_table(table_name_aux, conn, sql=sql_aux)
        return aux_df

    def _loader_posix(
        self,
        file_name,
        temp_filename,
        temp_dir,
        *args,
        bad_steps=None,
        dataset_number=None,
        data_points=None,
        **kwargs,
    ):
        # NOTE: this is the main loader for posix systems (macos and linux), but is also used for windows
        #       if the parameter use_subprocess is set to True (e.g. mdbtools' mdb-export.exe).
        # TODO: auxiliary channels (table)

        table_name_global = TABLE_NAMES["global"]
        table_name_stats = TABLE_NAMES["statistic"]
        table_name_normal = TABLE_NAMES["normal"]
        table_name_aux_global = TABLE_NAMES["aux_global"]
        table_name_aux = TABLE_NAMES["aux"]

        if _is_posix:
            if _is_macos:
                self.logger.debug("MAC OSX USING MDBTOOLS")
            else:
                self.logger.debug("POSIX USING MDBTOOLS")
        else:
            self.logger.debug("WINDOWS USING SUBPROCESS (probably mdb-export.exe)")

        if DEBUG_MODE:
            time_0 = time.time()

        (
            tmp_name_global,
            tmp_name_raw,
            tmp_name_stats,
            tmp_name_aux_global,
            tmp_name_aux,
        ) = self._create_tmp_files(
            table_name_global,
            table_name_normal,
            table_name_stats,
            table_name_aux_global,
            table_name_aux,
            temp_dir,
            temp_filename,
        )

        # use pandas to load in the data
        global_data_df = pd.read_csv(tmp_name_global)
        tests = global_data_df[self.arbin_headers_normal.test_id_txt]
        number_of_sets = len(tests)
        self.logger.debug("number of datasets: %i" % number_of_sets)

        if dataset_number is not None:
            self.logger.info(f"Dataset number given: {dataset_number}")
            self.logger.info(f"Available dataset numbers: {tests}")
        else:
            dataset_number = None

        data = self._init_data(file_name, global_data_df, dataset_number)

        self.logger.debug("reading raw-data")

        (
            length_of_test,
            normal_df,
            summary_df,
            aux_global_data_df,
            aux_df,
        ) = self._load_from_tmp_files(
            data,
            tmp_name_global,
            tmp_name_raw,
            tmp_name_stats,
            tmp_name_aux_global,
            tmp_name_aux,
            temp_filename,
            bad_steps,
            data_points,
        )

        # --------- read auxiliary data (aux-data) ---------------------
        normal_df = self._load_posix_res_auxiliary_table(
            aux_global_data_df, aux_df, normal_df
        )

        if summary_df.empty and config.reader.use_cellpy_stat_file:
            txt = "\nCould not find any summary (stats-file)!"
            txt += "\n -> issue make_summary(use_cellpy_stat_file=False)"
            logger.debug(txt)
        # normal_df = normal_df.set_index("Data_Point")

        data.summary = summary_df
        if DEBUG_MODE:
            mem_usage = normal_df.memory_usage()
            logger.debug(
                f"memory usage for "
                f"loaded data: \n{mem_usage}"
                f"\ntotal: {humanize_bytes(mem_usage.sum())}"
            )
            logger.debug(f"time used: {(time.time() - time_0):2.4f} s")

        data.raw = normal_df
        data.raw_data_files_length.append(length_of_test)
        return data

    def _check_size(self):
        file_size = os.path.getsize(self.temp_file_path)
        hfilesize = humanize_bytes(file_size)
        txt = f"File size: {file_size} ({hfilesize})"
        self.logger.debug(txt)
        if file_size > config.instruments.Arbin.max_res_filesize:
            error_message = "\nERROR (loader):\n"
            error_message += (
                f"{hfilesize} > {humanize_bytes(config.instruments.Arbin.max_res_filesize)} "
                f"- File is too big!\n"
            )
            error_message += "(edit config.instruments.Arbin ['max_res_filesize'])\n"
            logger.critical(error_message)
            return False
        return True

    def parse(self, source, **kwargs):
        """Vendor stage: read the .res into a frame with **Arbin** names.

        The two-stage counterpart to `loader`, and the point where the
        vendor part of arbin ends: reading the Access database (ODBC on Windows,
        mdbtools on posix) and assembling the normal data table. Everything
        after — the rename to native columns, the datetime conversion — is
        declared and handled by ``harmonize()``.

        This is exactly what ``loader()`` produces before ``_post_process``, so
        the two share one read path and cannot drift. Scoped to a single test:
        multi-test ``.res`` files are the switchover's concern, not the vendor
        stage's (``loader()`` still splits and merges them).

        Returns:
            The normal table with Arbin column names — ``DateTime`` still an
            Excel serial, capacities as the file stores them.
        """
        import polars as pl

        self.name = source
        self.copy_to_temporary()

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

        # Keep the Data shell so loader() can finish post_process/merge without
        # opening the Access file a second time (#560 Phase C).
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
        # Provenance / tester housekeeping that the legacy path also drops
        # from the "keep" set when renaming — silence the unrecognised warning.
        dropped = tuple(
            column
            for column in ("Test_ID",)
            if column in vendor_columns and column not in claimed and column not in aux_map
        )
        # Anything still unrecognised after aux_map is a deliberate discard
        # (PulseStage*, TC_Counter*, ACR, …) — list it so the flip does not
        # spam warnings for every Arbin file with those columns.
        still_open = [
            column
            for column in vendor_columns
            if column not in claimed
            and column not in aux_map
            and column not in dropped
        ]
        dropped = dropped + tuple(still_open)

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
            dropped=dropped,
            # Arbin stores DateTime as an Excel serial (days since 1899-12-30);
            # harmonize() derives epoch_time_utc from it. This replaces the
            # xldate conversion the legacy _post_process ran on the same column.
            datetime_kind="excel_serial",
        )

    def loader(
        self,
        name,
        *args,
        bad_steps=None,
        dataset_number=None,
        data_points=None,
        increment_cycle_index=True,
        **kwargs,
    ):
        """Loads data from arbin .res files.

        Args:
            name (str): path to .res file.
            bad_steps (list of tuples): (c, s) tuples of steps s (in cycle c)
                to skip loading.
            dataset_number (int): the data set number ('Test-ID') to select if you are dealing
                with arbin files with more than one data-set.
                Defaults to selecting all data-sets and merging them.
            data_points (tuple of ints): load only data from data_point[0] to
                    data_point[1] (use None for infinite).
            increment_cycle_index (bool): increment the cycle index if merging several datasets (default True).

        Returns:
            new data (Data)
        """
        # TODO: @jepe - insert kwargs - current chunk, only normal data, etc
        if dataset_number is not None:
            self.logger.info(f"Dataset number given: {dataset_number}")
            merge = False
        else:
            merge = True

        cached = getattr(self, "_parsed_data", None)
        if cached is not None:
            # parse() already ran the Access/mdbtools read.
            new_data = cached
            self._parsed_data = None
        else:
            try:
                not_too_big = self._check_size()
                if not not_too_big:
                    return None
            except Exception as e:
                self.logger.debug(f"could not get file size: {e}")

            use_mdbtools = False
            if _use_subprocess():
                use_mdbtools = True
            if _is_posix:
                use_mdbtools = True

            if use_mdbtools:
                new_data = self._loader_posix(
                    self.name,
                    self.temp_file_path,
                    self.temp_file_path.parent,
                    *args,
                    bad_steps=bad_steps,
                    dataset_number=dataset_number,
                    data_points=data_points,
                    **kwargs,
                )
            else:
                new_data = self._loader_win(
                    self.name,
                    self.temp_file_path,
                    *args,
                    bad_steps=bad_steps,
                    dataset_number=dataset_number,
                    data_points=data_points,
                    **kwargs,
                )

        new_data = self._post_process(new_data)
        if merge:
            new_data = self._merge(
                new_data, increment_cycle_index=increment_cycle_index
            )

        new_data = self.identify_last_data_point(new_data)
        new_data = self._inspect(new_data)

        return new_data

    def _merge(self, data, increment_cycle_index=True):
        """Merge data from different data-sets (Test-ID) into one data-set."""
        test_ids = data._internal_test_number
        if len(test_ids) == 1:
            logger.debug("Only one data-set - no need to merge")
            return data
        if data.raw.empty:
            raise ValueError("No data to merge")

        logger.debug("Merging data (only the normal/raw data)")
        grouped = data.raw.groupby(self.cellpy_headers_normal.test_id_txt)
        groups = []
        last_data_point = 0
        last_test_time = 0.0
        last_cycle_index = 0
        for test_id, df in grouped:
            last = df.iloc[-1]
            df[self.cellpy_headers_normal.data_point_txt] += last_data_point
            df[self.cellpy_headers_normal.test_time_txt] += last_test_time
            if increment_cycle_index:
                df[self.cellpy_headers_normal.cycle_index_txt] += last_cycle_index
            last_data_point = last[self.cellpy_headers_normal.data_point_txt]
            last_test_time = last[self.cellpy_headers_normal.test_time_txt]
            last_cycle_index = last[self.cellpy_headers_normal.cycle_index_txt]
            groups.append(df)
        data.raw = pd.concat(groups, ignore_index=True)
        return data

    @staticmethod
    def _create_tmp_files(
        table_name_global,
        table_name_normal,
        table_name_stats,
        table_name_aux_global,
        table_name_aux,
        temp_dir,
        temp_filename,
    ):
        import subprocess

        sub_process_path = _sub_process_path()
        require_mdb_export(sub_process_path)
        # creating tmp-filenames
        temp_csv_filename_global = os.path.join(temp_dir, "global_tmp.csv")
        temp_csv_filename_normal = os.path.join(temp_dir, "normal_tmp.csv")
        temp_csv_filename_stats = os.path.join(temp_dir, "stats_tmp.csv")
        temp_csv_filename_aux_global = os.path.join(temp_dir, "aux_global_tmp.csv")
        temp_csv_filename_aux = os.path.join(temp_dir, "aux_tmp.csv")
        # making the cmds
        mdb_prms = [
            (table_name_global, temp_csv_filename_global),
            (table_name_normal, temp_csv_filename_normal),
            (table_name_stats, temp_csv_filename_stats),
            (table_name_aux_global, temp_csv_filename_aux_global),
            (table_name_aux, temp_csv_filename_aux),
        ]
        # executing cmds
        for table_name, tmp_file in mdb_prms:
            with open(tmp_file, "w") as f:
                try:
                    subprocess.call(
                        [sub_process_path, temp_filename, table_name], stdout=f
                    )
                    logger.debug(f"ran mdb-export {str(f)} {table_name}")
                except FileNotFoundError:
                    require_mdb_export(sub_process_path)
                    logger.critical(
                        f"Could not run {sub_process_path} on {temp_filename}"
                    )
                    raise
        return (
            temp_csv_filename_global,
            temp_csv_filename_normal,
            temp_csv_filename_stats,
            temp_csv_filename_aux_global,
            temp_csv_filename_aux,
        )

    def _load_from_tmp_files(
        self,
        data,
        temp_csv_filename_global,
        temp_csv_filename_normal,
        temp_csv_filename_stats,
        temp_csv_filename_aux_global,
        temp_csv_filename_aux,
        temp_filename,
        bad_steps,
        data_points,
    ):
        """
        if bad_steps is not None:
            if not isinstance(bad_steps, (list, tuple)):
                bad_steps = [bad_steps]
            for bad_cycle, bad_step in bad_steps:
                self.logger.debug(f"bad_step def: [c={bad_cycle}, s={bad_step}]")
                sql_4 += "AND NOT (%s=%i " % (
                    self.headers_normal.cycle_index_txt,
                    bad_cycle,
                )
                sql_4 += "AND %s=%i) " % (self.headers_normal.step_index_txt, bad_step)

        """
        # should include a more efficient to load the csv (maybe a loop where
        #   we load only chunks and only keep the parts that fulfill the
        #   filters (e.g. bad_steps, data_points,...)
        normal_df = pd.read_csv(temp_csv_filename_normal)
        # filter on test ID
        if data._internal_test_number is not None:
            normal_df = normal_df[
                normal_df[self.arbin_headers_normal.test_id_txt].isin(
                    data._internal_test_number
                )
            ]
        # sort on data point
        if _settings.arbin_sort_if_subprocess():
            normal_df = normal_df.sort_values(self.arbin_headers_normal.data_point_txt)

        if bad_steps is not None:
            logger.debug("removing bad steps")
            if not isinstance(bad_steps, (list, tuple)):
                bad_steps = [bad_steps]
            if not isinstance(bad_steps[0], (list, tuple)):
                bad_steps = [bad_steps]
            for bad_cycle, bad_step in bad_steps:
                self.logger.debug(f"bad_step def: [c={bad_cycle}, s={bad_step}]")

                selector = (
                    normal_df[self.arbin_headers_normal.cycle_index_txt] == bad_cycle
                ) & (normal_df[self.arbin_headers_normal.step_index_txt] == bad_step)

                normal_df = normal_df.loc[~selector, :]

        if config.reader.limit_loaded_cycles:
            logger.debug("Not yet tested for aux data")
            if len(config.reader.limit_loaded_cycles) > 1:
                c1, c2 = config.reader.limit_loaded_cycles
                selector = (
                    normal_df[self.arbin_headers_normal.cycle_index_txt] > c1
                ) & (normal_df[self.arbin_headers_normal.cycle_index_txt] < c2)

            else:
                c1 = config.reader.limit_loaded_cycles[0]
                selector = normal_df[self.arbin_headers_normal.cycle_index_txt] == c1

            normal_df = normal_df.loc[selector, :]

        if data_points is not None:
            logger.debug("selecting data-point range")
            logger.debug("Not yet tested for aux data")
            d1, d2 = data_points

            if d1 is not None:
                selector = normal_df[self.arbin_headers_normal.data_point_txt] >= d1
                normal_df = normal_df.loc[selector, :]

            if d2 is not None:
                selector = normal_df[self.arbin_headers_normal.data_point_txt] <= d2
                normal_df = normal_df.loc[selector, :]

        length_of_test = normal_df.shape[0]
        summary_df = pd.read_csv(temp_csv_filename_stats)
        aux_global_df = pd.read_csv(temp_csv_filename_aux_global)
        aux_df = pd.read_csv(temp_csv_filename_aux)

        # clean up
        for f in [
            temp_filename,
            temp_csv_filename_stats,
            temp_csv_filename_normal,
            temp_csv_filename_global,
            temp_csv_filename_aux_global,
            temp_csv_filename_aux,
        ]:
            if os.path.isfile(f):
                try:
                    os.remove(f)
                except WindowsError as e:
                    logger.warning(f"could not remove tmp-file\n{f} {e}")
        return length_of_test, normal_df, summary_df, aux_global_df, aux_df

    def _init_data(self, file_name, global_data_df, test_no=None):
        data = Data()
        data.loaded_from = file_name
        self.generate_fid()
        # name of the .res file it is loaded from:
        # data.parent_filename = os.path.basename(file_name)

        if test_no is None:
            selected_global_data_df = global_data_df
            data._internal_test_number = selected_global_data_df[
                self.arbin_headers_global.test_id_txt
            ].values
        else:
            if not isinstance(test_no, (tuple, list)):
                test_no = [test_no]

            selector = global_data_df[self.arbin_headers_global.test_id_txt].isin(
                test_no
            )
            selected_global_data_df = global_data_df.loc[selector, :]
            if selected_global_data_df.empty:
                raise NoDataFound(f"Could not find any test with test-ID(s) {test_no}")
            data._internal_test_number = test_no

        # only picking the first entry (assuming only one cell pr file and channel)
        data.channel_index = int(
            selected_global_data_df[self.arbin_headers_global.channel_index_txt].values[
                0
            ]
        )
        data.creator = selected_global_data_df[
            self.arbin_headers_global.creator_txt
        ].values[0]
        data.test_ID = global_data_df[self.arbin_headers_global.item_id_txt].values[0]
        data.schedule_file_name = selected_global_data_df[
            self.arbin_headers_global.schedule_file_name_txt
        ].values[0]
        # TODO: convert to datetime:
        data.start_datetime = selected_global_data_df[
            self.arbin_headers_global.start_datetime_txt
        ].values[0]
        data.test_name = selected_global_data_df[
            self.arbin_headers_global.test_name_txt
        ].values[0]

        # vendor metadata mining (issue #508, V2-08): Comments -> comment,
        # only when non-empty and the box still holds its default.
        try:
            comments = selected_global_data_df[
                self.arbin_headers_global.comments_txt
            ].values[0]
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

    def _normal_table_generator(self, **kwargs):
        pass

    def _load_res_summary_table(self, conn, test_ids):
        table_name_stats = TABLE_NAMES["statistic"]
        test_numbers = "(" + ",".join([str(tn) for tn in test_ids]) + ")"
        sql = (
            f"select * from {table_name_stats} "
            f"where {self.arbin_headers_normal.test_id_txt} in {test_numbers} "
            f"order by {self.arbin_headers_normal.test_id_txt}, {self.arbin_headers_normal.data_point_txt}"
        )
        summary_df = self._query_table(table_name_stats, conn, sql=sql)
        return summary_df

    def _load_res_normal_table(self, conn, test_ids, bad_steps, data_points):
        sa = _sqlalchemy()
        self.logger.debug("starting loading raw-data")
        self.logger.debug(f"connection: {conn} internal test-ID: {test_ids}")
        self.logger.debug(f"bad steps:  {bad_steps}")

        table_name_normal = TABLE_NAMES["normal"]

        if config.reader.select_minimal:  # SETTING
            columns = MINIMUM_SELECTION
            columns_txt = ", ".join(["%s"] * len(columns)) % tuple(columns)
        else:
            columns_txt = "*"

        sql_1 = f"select {columns_txt} "
        sql_2 = f"from {table_name_normal} "
        test_numbers = "(" + ",".join([str(tn) for tn in test_ids]) + ")"
        sql_3 = f"where {self.arbin_headers_normal.test_id_txt} in {test_numbers}"
        sql_4 = " "

        if bad_steps is not None:
            if not isinstance(bad_steps, (list, tuple)):
                bad_steps = [bad_steps]
            if not isinstance(bad_steps[0], (list, tuple)):
                bad_steps = [bad_steps]
            for bad_cycle, bad_step in bad_steps:
                self.logger.debug(f"bad_step def: [c={bad_cycle}, s={bad_step}]")
                sql_4 += (
                    f"AND NOT ({self.arbin_headers_normal.cycle_index_txt}={bad_cycle} "
                )
                sql_4 += f"AND {self.arbin_headers_normal.step_index_txt}={bad_step}) "

        if config.reader.limit_loaded_cycles:
            if len(config.reader.limit_loaded_cycles) > 1:
                sql_4 += "AND %s>%i " % (
                    self.arbin_headers_normal.cycle_index_txt,
                    config.reader.limit_loaded_cycles[0],
                )
                sql_4 += "AND %s<%i " % (
                    self.arbin_headers_normal.cycle_index_txt,
                    config.reader.limit_loaded_cycles[-1],
                )
            else:
                sql_4 = "AND %s=%i " % (
                    self.arbin_headers_normal.cycle_index_txt,
                    config.reader.limit_loaded_cycles[0],
                )

        if data_points is not None:
            d1, d2 = data_points
            if d1 is not None:
                sql_4 += "AND %s>=%i " % (self.arbin_headers_normal.data_point_txt, d1)
            if d2 is not None:
                sql_4 += "AND %s<=%i " % (self.arbin_headers_normal.data_point_txt, d2)

        sql_5 = f"order by {self.arbin_headers_normal.datetime_txt}"
        sql = sql_1 + sql_2 + sql_3 + sql_4 + sql_5

        self.logger.debug("INFO ABOUT LOAD RES NORMAL")
        self.logger.debug("sql statement: %s" % sql)

        if DEBUG_MODE:
            current_memory_usage = sys.getsizeof(self)
            self.logger.debug(f"current memory usage: {current_memory_usage}")

        if not config.instruments.Arbin.chunk_size:
            self.logger.debug("no chunk-size given")
            # memory here
            normal_df = pd.read_sql_query(sql=sa.text(sql), con=conn.connect())
            # memory here
            length_of_test = normal_df.shape[0]
        else:
            self.logger.debug(f"chunk-size: {config.instruments.Arbin.chunk_size}")
            self.logger.debug("creating a pd.read_sql_query generator")

            normal_df_reader = pd.read_sql_query(
                sql=sa.text(sql),
                con=conn.connect(),
                chunksize=config.instruments.Arbin.chunk_size,
            )
            normal_df = None
            chunk_number = 0
            self.logger.debug("created pandas sql reader")
            self.logger.debug("iterating chunk-wise")
            for i, chunk in enumerate(normal_df_reader):
                self.logger.debug(f"iteration number {i}")
                if config.instruments.Arbin.max_chunks:
                    self.logger.debug(
                        f"max number of chunks mode "
                        f"({config.instruments.Arbin.max_chunks})"
                    )
                    if chunk_number < config.instruments.Arbin.max_chunks:
                        normal_df = pd.concat([normal_df, chunk], ignore_index=True)
                        self.logger.debug(
                            f"chunk {i} of {config.instruments.Arbin.max_chunks}"
                        )
                    else:
                        break
                else:
                    try:
                        normal_df = pd.concat([normal_df, chunk], ignore_index=True)
                        self.logger.debug("concatenated new chunk")
                    except MemoryError:
                        self.logger.error(
                            " - Could not read complete file (MemoryError)."
                        )
                        self.logger.error(
                            f"Last successfully loaded chunk number: {chunk_number}"
                        )
                        self.logger.error(
                            f"Chunk size: {config.instruments.Arbin.chunk_size}"
                        )
                        break
                chunk_number += 1
            length_of_test = normal_df.shape[0]
            self.logger.debug(f"finished iterating (#rows: {length_of_test})")

        self.logger.debug(f"loaded to normal_df (length =  {length_of_test})")
        self.logger.debug(f"Headers:\n{normal_df.columns}")
        if normal_df is None:
            default_headers = [v for v in self.arbin_headers_normal.values()]
            normal_df = pd.DataFrame(columns=default_headers)
        return length_of_test, normal_df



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
        except (LoaderError, NoDataFound):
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
