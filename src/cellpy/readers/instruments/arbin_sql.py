"""Arbin MS SQL Server data.

Ported to the loader contract (Stage 6, P2, #1367): `ArbinSqlLoader` is a
plain `InstrumentLoader` (``LOADER`` below), with no cellpy 1 base class.
The source is a test name, not a file (``is_db = True``). The statistics
table is not carried (vendor summary tables are not part of the contract).
"""
import cellpy.config as config

import datetime
import logging
from pathlib import Path

import pandas as pd

from cellpy.exceptions import OptionalDependencyError
from cellpy.readers.instruments import _settings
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
    time_in_str = datetime_object.strftime(_settings.date_time_format())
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


def _declarations(loader_name: str = "arbin_sql"):
    """``datetime_kind="arbin_epoch"``: ``Date_Time`` is integer 100 ns ticks since the Unix epoch."""
    from cellpy.readers.instruments.config_declarations import declarations_from_renaming

    return declarations_from_renaming(RAW_UNITS, normal_headers_renaming_dict, "arbin_epoch", True, loader_name)


def _first(frame: pd.DataFrame, column: str):
    if column not in frame.columns or frame.empty:
        return None
    value = frame[column].iloc[0]
    if pd.isna(value):
        return None
    return value.item() if hasattr(value, "item") else value


def _start_datetime(ticks) -> str | None:
    """ISO text (naive UTC) for Arbin ``Date_Time`` ticks, as ``harmonize`` decodes them."""
    if ticks is None:
        return None
    return pd.Timestamp(int(ticks) * 100, unit="ns").isoformat()


class ArbinSqlLoader:
    """Loader for Arbin MS SQL Server (ArbinPro8) tests, by test name."""

    name = "arbin_sql"
    instrument = "arbin"
    supported_suffixes = ()
    #: The source is a database test name, not a file.
    is_db = True
    #: Framework-facing extras (not part of the contract).
    raw_units = RAW_UNITS
    raw_limits = RAW_LIMITS

    def __init__(self, *, keep_passthrough: bool = False) -> None:
        """
        Args:
            keep_passthrough: keep columns ``harmonize`` passes through
                without a native name (``date_time``, ...). ``False`` gives
                native columns only; ``from_raw`` passes ``True``.
        """
        self.keep_passthrough = keep_passthrough

    def can_load(self, source: Path) -> bool:
        """Never by suffix: a database loader is chosen by name."""
        return False

    def source_label(self, source, result) -> str:
        """``server:test_name:test_id``, as the legacy loader recorded ``loaded_from``."""
        return f"{arbin_sql_value('SQL_server')}:{source}:{result.test_meta.test_id}"

    def parse(self, source, **kwargs):
        """Vendor stage: the normal table for test ``source`` with Arbin names (polars)."""
        import polars as pl

        data_df, _ = self._query_sql(str(source), since_data_point=kwargs.pop("since_data_point", None))
        return pl.from_pandas(data_df.reset_index(drop=True))

    def declarations(self):
        """Column map and units from the module renaming dict."""
        return _declarations(self.name)

    def load(self, source, *, instrument_config=None, **kwargs):
        """One `LoaderResult` for test ``source``."""
        import polars as pl
        from cellpycore.metadata.models import TestMeta

        from cellpy.exceptions import LoaderError
        from cellpy.readers.instruments.porting import harmonized_result

        try:
            data_df, _ = self._query_sql(str(source))
        except OptionalDependencyError:
            raise
        except Exception as exc:  # noqa: BLE001 - the contract wraps vendor failures
            raise LoaderError(f"{self.name}: could not query {source}: {exc}") from exc
        data_df = data_df.reset_index(drop=True)
        test_id = _first(data_df, "Test_ID")
        test_meta = TestMeta(
            start_datetime=_start_datetime(_first(data_df, "Date_Time")),
            test_id=0 if test_id is None else int(test_id),
            channel=_first(data_df, "Channel_ID"),
        )
        result = harmonized_result(
            self.name,
            source,
            pl.from_pandas(data_df),
            _declarations(self.name),
            test_meta=test_meta,
            keep_passthrough=self.keep_passthrough,
        )
        return (result,)

    def load_since(self, source, marker=None):
        """Rows with ``Data_Point`` above the marker (`SupportsIncrementalLoad`, #780).

        Seeks on ``LoadMarker.last_source_datapoint_num`` with one extra
        ``WHERE`` clause on the normal-table query. The returned marker is one
        below the first ``Data_Point`` of the last cycle read, so the next
        call re-reads that cycle whole.
        """
        import polars as pl

        from cellpy.readers.instruments.contract import IncrementalChunk, LoadMarker
        from cellpy.readers.instruments.harmonize import harmonize
        from cellpy.readers.instruments.incremental import last_cycle_start, vendor_column

        since = None if marker is None else marker.last_source_datapoint_num
        if marker is None:
            marker = LoadMarker()

        vendor = self.parse(source, since_data_point=since)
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

    def _query_sql(self, name, since_data_point=None):
        """Query the normal and statistics tables for test ``name``.

        Args:
            name: the Arbin test name.
            since_data_point: when given, only normal-table rows with
                ``Data_Point`` strictly above this value are returned
                (incremental read, #780). The statistics table is unfiltered.
        """
        # TODO: refactor and include optional SQL arguments
        name_str = f"('{name}', '')"
        con_str = (
            f"Driver={{{arbin_sql_value('SQL_Driver')}}};"
            + f"Server={arbin_sql_value('SQL_server')};Trusted_Connection=yes;"
        )

        # TODO: use variable for the name of the main db (ArbinPro8....)
        # TODO: consider making a function that searches for correct ArbinPro version
        master_q = (
            "SELECT Database_Name, Test_Name FROM "
            "ArbinPro8MasterInfo.dbo.TestList_Table WHERE "
            f"ArbinPro8MasterInfo.dbo.TestList_Table.Test_Name IN {name_str}"
        )

        try:
            import pyodbc
        except ImportError as e:  # pyodbc, or the libodbc system library it needs
            raise OptionalDependencyError(
                "arbin_sql needs pyodbc and an ODBC driver manager "
                "(Windows: built in; Linux: apt install unixodbc). "
                'Install pyodbc with:  pip install "cellpy[arbin]"'
            ) from e
        conn = pyodbc.connect(con_str)
        sql_query = pd.read_sql_query(master_q, conn)

        datas_df = []
        stats_df = []

        for _, row in sql_query.iterrows():
            # TODO: use variables - see above
            # TODO: consider to use f-strings
            data_query = (
                "SELECT "
                + str(row["Database_Name"])
                + ".dbo.IV_Basic_Table.*, ArbinPro8MasterInfo.dbo.TestList_Table.Test_Name "
                "FROM " + str(row["Database_Name"]) + ".dbo.IV_Basic_Table "
                "JOIN ArbinPro8MasterInfo.dbo.TestList_Table "
                "ON "
                + str(row["Database_Name"])
                + ".dbo.IV_Basic_Table.Test_ID = ArbinPro8MasterInfo.dbo.TestList_Table.Test_ID "
                "WHERE ArbinPro8MasterInfo.dbo.TestList_Table.Test_Name IN "
                + str(name_str)
            )
            if since_data_point is not None:
                data_query += f" AND {row['Database_Name']}.dbo.IV_Basic_Table.Data_Point > {int(since_data_point)}"

            stat_query = (
                "SELECT "
                + str(row["Database_Name"])
                + ".dbo.StatisticData_Table.*, ArbinPro8MasterInfo.dbo.TestList_Table.Test_Name "
                "FROM " + str(row["Database_Name"]) + ".dbo.StatisticData_Table "
                "JOIN ArbinPro8MasterInfo.dbo.TestList_Table "
                "ON "
                + str(row["Database_Name"])
                + ".dbo.StatisticData_Table.Test_ID = ArbinPro8MasterInfo.dbo.TestList_Table.Test_ID "
                "WHERE ArbinPro8MasterInfo.dbo.TestList_Table.Test_Name IN "
                + str(name_str)
            )

            datas_df.append(pd.read_sql_query(data_query, conn))
            stats_df.append(pd.read_sql_query(stat_query, conn))

        data_df = pd.concat(datas_df, axis=0)
        stat_df = pd.concat(stats_df, axis=0)

        return data_df, stat_df


LOADER = ArbinSqlLoader
