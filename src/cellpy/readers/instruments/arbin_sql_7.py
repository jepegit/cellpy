"""Arbin MS SQL Server data for MITS 7.0 (under development upstream).

Ported to the loader contract (Stage 6, P2, #1367): `ArbinSql7Loader` is a
plain `InstrumentLoader` (``LOADER`` below), with no cellpy 1 base class.
The source is a test name (``is_db = True``). The raw table is pivoted on
integer ``Data_Type`` codes that are not renamed yet, so the frame is
incomplete; loading warns, as the legacy loader did.
"""
import cellpy.config as config

import datetime
import logging
import urllib
import warnings
from pathlib import Path

import pandas as pd

from cellpy.exceptions import OptionalDependencyError
from cellpy.readers.instruments.arbin_sql_config import arbin_sql_value

logger = logging.getLogger(__name__)

# TODO: @muhammad - get more meta data from the SQL db
# TODO: @jepe - update the batch functionality (including filefinder)
# TODO: @muhammad - make routine for "setting up the SQL Server" so that it is accessible and document it

DEBUG_MODE = config.reader.diagnostics  # not used
ALLOW_MULTI_TEST_FILE = False  # not used

# Names of the tables in the SQL Server db that is used by cellpy

# Not used anymore - maybe use a similar dict for the SQL table names (they are hard-coded at the moment)
TABLE_NAMES = {
    "normal": "Channel_Normal_Table",
    "global": "Global_Table",
    "statistic": "Channel_Statistic_Table",
    "aux_global": "Aux_Global_Data_Table",
    "aux": "Auxiliary_Table",
}

# Contains several headers not encountered yet in the Arbin SQL Server tables
summary_headers_renaming_dict = {
    "test_id_txt": "Test_ID",
    "data_point_txt": "Data_Point",
    "vmax_on_cycle_txt": "Vmax_On_Cycle",
    "charge_time_txt": "Charge_Time",
    "discharge_time_txt": "Discharge_Time",
}

# Contains several headers not encountered yet in the Arbin SQL Server tables
normal_headers_renaming_dict = {
    "aci_phase_angle_txt": "ACI_Phase_Angle",
    "ref_aci_phase_angle_txt": "Reference_ACI_Phase_Angle",
    "ac_impedance_txt": "AC_Impedance",
    "ref_ac_impedance_txt": "Reference_AC_Impedance",
    "charge_capacity_txt": "Charge_Capacity",
    "charge_energy_txt": "Charge_Energy",
    "current_txt": "Current",
    "cycle_index_txt": "Cycle_ID",
    "data_point_txt": "Data_Point",
    "datetime_txt": "Date_Time",
    "discharge_capacity_txt": "Discharge_Capacity",
    "discharge_energy_txt": "Discharge_Energy",
    "internal_resistance_txt": "Internal_Resistance",
    "is_fc_data_txt": "Is_FC_Data",
    "step_index_txt": "Step_ID",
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
    "channel_id_txt": "Channel_ID",  # new Arbin SQL Server
    "data_flag_txt": "Data_Flags",  # new Arbin SQL Server
    "test_name_txt": "Test_Name",  # new Arbin SQL Server
}


# Arbin SQL Server table headers (for both data df and stats df)
# --------------------------------------------------------------
# Test_ID
# Channel_ID
# Date_Time
# Data_Point
# Test_Time
# Step_Time
# Cycle_ID
# Step_ID
# Current
# Voltage
# Charge_Capacity
# Discharge_Capacity
# Charge_Energy
# Discharge_Energy
# Data_Flags
# Test_Name
# (all these headers are now implemented in the internal_settings


def from_arbin_to_datetime(n):
    if isinstance(n, int):
        n = str(n)
    ms_component = n[-7:]
    date_time_component = n[:-7]
    temp = f"{date_time_component}.{ms_component}"
    datetime_object = datetime.datetime.fromtimestamp(float(temp))
    time_in_str = datetime_object.strftime("%y-%m-%d %H:%M:%S:%f")
    return time_in_str


RAW_UNITS = {"current": "A", "charge": "Ah", "mass": "g", "voltage": "V"}

RAW_LIMITS = {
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


def _declarations():
    """``datetime_kind="arbin_epoch"``: ``Date_Time`` is integer 100 ns ticks."""
    from cellpy.readers.instruments.config_declarations import declarations_from_renaming

    return declarations_from_renaming(RAW_UNITS, normal_headers_renaming_dict, "arbin_epoch", True, "arbin_sql_7")


def _first(frame: pd.DataFrame, column: str):
    if column not in frame.columns or frame.empty:
        return None
    value = frame[column].iloc[0]
    if pd.isna(value):
        return None
    return value.item() if hasattr(value, "item") else value


class ArbinSql7Loader:
    """Loader for Arbin MITS 7.0 SQL Server tests, by test name."""

    name = "arbin_sql_7"
    instrument = "arbin"
    supported_suffixes = ()
    #: The source is a database test name, not a file.
    is_db = True
    #: Framework-facing extras (not part of the contract).
    raw_units = RAW_UNITS
    raw_limits = RAW_LIMITS

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        self.keep_passthrough = keep_passthrough

    def can_load(self, source: Path) -> bool:
        """Never by suffix: a database loader is chosen by name."""
        return False

    def source_label(self, source, result) -> str:
        """``server:test_name:test_id``, as the legacy loader recorded ``loaded_from``."""
        return f"{arbin_sql_value('SQL_server')}:{source}:{result.test_meta.test_id}"

    def parse(self, source, **kwargs):
        """Vendor stage: the pivoted raw table for test ``source`` (polars)."""
        import polars as pl

        data_df, _ = self._query_sql(str(source))
        return pl.from_pandas(data_df.reset_index(drop=True))

    def declarations(self):
        """Column map and units from the module renaming dict."""
        return _declarations()

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for test ``source``."""
        import polars as pl
        from cellpycore.metadata.models import TestMeta

        from cellpy.exceptions import LoaderError
        from cellpy.readers.instruments.porting import harmonized_result

        warnings.warn("This loader is under development and might be missing some features.", stacklevel=2)
        try:
            data_df, meta_data = self._query_sql(str(source))
        except OptionalDependencyError:
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not query {source}: {exc}") from exc
        test_id = _first(meta_data, "Test_ID")
        start = _first(meta_data, "First_Start_DateTime")
        test_meta = TestMeta(
            start_datetime=None if start is None else str(start),
            test_id=0 if test_id is None else int(test_id),
            channel=_first(meta_data, "IV_Ch_ID"),
            schedule_file_name=_first(meta_data, "Schedule_File_Name"),
            creator=_first(meta_data, "Creator"),
        )
        result = harmonized_result(
            self.name,
            source,
            pl.from_pandas(data_df.reset_index(drop=True)),
            _declarations(),
            test_meta=test_meta,
            keep_passthrough=self.keep_passthrough,
        )
        return (result,)

    def _query_sql(self, name):
        """Query the metadata and raw-data tables for test ``name`` (MITS 7.0)."""
        name_str = f"('{name}', '')"

        # prepare engine
        params = urllib.parse.quote_plus(
            f"DRIVER={arbin_sql_value('SQL_Driver')};"
            f"SERVER={arbin_sql_value('SQL_server')};"
            f"DATABASE=ArbinMasterData;"
            f"UID={arbin_sql_value('SQL_UID')};"
            f"PWD={arbin_sql_value('SQL_PWD')}"
        )

        # Create engine to SQL server using SQLAlchemy (mssql+pyodbc)
        con_url = "mssql+pyodbc:///?odbc_connect={}".format(params)
        try:
            import sqlalchemy

            engine = sqlalchemy.create_engine(con_url)
        except ImportError as e:  # sqlalchemy, or the pyodbc it connects with
            raise OptionalDependencyError(
                f"arbin_sql_7 needs sqlalchemy and pyodbc ({e}). "
                'Install them with:  pip install "cellpy[arbin]"'
            ) from e

        # Initial query to obtain metadata info on cell with 'name'

        master_q = (
            "SELECT ArbinMasterData.dbo.TestIVChList_Table.*, "
            "ArbinMasterData.dbo.TestList_Table.* FROM "
            "ArbinMasterData.dbo.TestIVChList_Table "
            "JOIN ArbinMasterData.dbo.TestList_Table "
            "ON ArbinMasterData.dbo.TestIVChList_Table.Test_ID = "
            "ArbinMasterData.dbo.TestList_Table.Test_ID "
            f"WHERE ArbinMasterData.dbo.TestList_Table.Test_Name IN {name_str}"
        )
        with engine.connect() as connection:
            meta_data = pd.read_sql(master_q, connection)

        # drop duplicate columns
        meta_data = meta_data.loc[:, ~meta_data.columns.duplicated()].copy()

        # query data
        datas_df = []

        for index, row in meta_data.iterrows():
            # TODO: use variables - see above
            # TODO: consider to use f-strings

            # MITS 7 organizes raw channel data by Channel_ID and Date_Time, so the
            # data query requires that we filter by these tables from the events table.
            # Also, Date_Time is 7 orders higher than standard datetime, hence the additional
            # zeroes in the query.
            data_query = (
                "SELECT " + str(row["Database_Name"]) + ".dbo.Channel_RawData_Table.* "
                "FROM " + str(row["Database_Name"]) + ".dbo.Channel_RawData_Table "
                " WHERE "
                + str(row["Database_Name"])
                + ".dbo.Channel_RawData_Table.Channel_ID = "
                + str(row["IV_Ch_ID"])
                + " AND "
                + str(row["Database_Name"])
                + ".dbo.Channel_RawData_Table.Date_Time >= "
                + str(row["First_Start_DateTime"])
                + str("0000000")
                + " AND "
                + str(row["Database_Name"])
                + ".dbo.Channel_RawData_Table.Date_Time <= "
                + str(row["Last_End_DateTime"])
                + str("0000000")
            )

            with engine.connect() as connection:
                raw_df = pd.read_sql(data_query, connection)

            # sort dataframe via pivot table:
            datas_df.append(
                raw_df.pivot(
                    index="Date_Time", columns="Data_Type", values="Data_Value"
                ).reset_index()
            )

            # convert column headers to strings
            datas_df[index].columns = datas_df[index].columns.astype(str)
            # TODO: rename columns
            #   21: PV_Voltage
            #   22: PV_Current
            #   23: PV_Charge_Capacity
            #   24: PV_Discharge_Capacity
            #   25: PV_Charge_Energy
            #   26: PV_Discharge_Energy
            #   27: PV_dVdt
            #   30: PV_InternalResistance
            # Full column key found in 'SQL Table IDs.txt' file.

        data_df = pd.concat(datas_df, axis=0)

        return data_df, meta_data


LOADER = ArbinSql7Loader
