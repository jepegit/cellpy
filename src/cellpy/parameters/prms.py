"""cellpy parameters"""

from __future__ import annotations
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple, Union, Optional, TYPE_CHECKING

# Using TYPE_CHECKING to avoid circular imports
# (this will only work without from __future__ import annotations for python 3.11 and above)

from . import externals as externals
from cellpy.internals.connections import OtherPath

# When adding prms, please
#   1) check / update the internal_settings.py file as well to
#      ensure that copying / splitting cellpy objects
#      behaves properly.
#   2) check / update the .cellpy_prms_default.conf file

# locations etc. for reading custom parameters
script_dir = os.path.abspath(os.path.dirname(__file__))
cur_dir = os.path.abspath(os.path.dirname(sys.argv[0]))
user_dir = Path.home()
wdir = Path(cur_dir)
op_wdir = str(wdir)


@dataclass
class CellPyDataConfig:
    """Settings that can be unique for each CellpyCell instance."""

    ...


@dataclass
class CellPyConfig:
    """Session settings (global)."""

    def keys(self):
        return self.__dataclass_fields__.keys()


# If updating PathsClass, you will have to do a lot of tweaks.
#   .cellpy_prms_default.conf
#   cli.py (_update_paths)
#   test_cli_setup_interactive (NUMBER_OF_DIRS)
#   test_prms.py (config_file_txt)
#   _convert_paths_to_dict


# This can stay global:
@dataclass
class PathsClass(CellPyConfig):
    """Paths used in cellpy."""

    outdatadir: Union[Path, str] = wdir
    _rawdatadir: Union[OtherPath, str] = op_wdir
    _cellpydatadir: Union[OtherPath, str] = op_wdir
    db_path: Union[Path, str] = wdir  # used for simple excel db reader
    filelogdir: Union[Path, str] = wdir
    examplesdir: Union[Path, str] = wdir
    notebookdir: Union[Path, str] = wdir
    templatedir: Union[Path, str] = wdir
    batchfiledir: Union[Path, str] = wdir
    instrumentdir: Union[Path, str] = wdir
    db_filename: str = "cellpy_db.xlsx"  # used for simple excel db reader
    env_file: Union[Path, str] = user_dir / ".env_cellpy"
    uri_map: str = ""  # metadata-source URI prefix map (#1222)

    @property
    def rawdatadir(self) -> OtherPath:
        return OtherPath(self._rawdatadir)

    @rawdatadir.setter
    def rawdatadir(self, value: Union[OtherPath, Path, str]):
        self._rawdatadir = OtherPath(value)

    @property
    def cellpydatadir(self) -> OtherPath:
        return OtherPath(self._cellpydatadir)

    @cellpydatadir.setter
    def cellpydatadir(self, value: Union[OtherPath, Path, str]):
        self._cellpydatadir = OtherPath(value)


@dataclass
class BatchClass(CellPyConfig):
    """Settings for batch processing."""

    auto_use_file_list: bool = False
    template: str = "standard"
    fig_extension: str = "png"
    backend: str = "plotly"
    notebook: bool = True
    dpi: int = 300
    markersize: int = 4
    symbol_label: str = "simple"
    color_style_label: str = "seaborn-deep"
    figure_type: str = "unlimited"
    summary_plot_width: int = 900
    summary_plot_height: int = 800
    summary_plot_height_fractions: List[float] = field(
        default_factory=lambda: [0.2, 0.5, 0.3]
    )


@dataclass
class FileNamesClass(CellPyConfig):
    """Settings for file names and file handling."""

    file_name_format: str = "YYYYMMDD_[NAME]EEE_CC_TT_RR"
    raw_extension: str = "res"
    reg_exp: str = None
    sub_folders: bool = True
    file_list_location: str = None
    file_list_type: str = None
    file_list_name: str = None
    cellpy_file_extension: str = "cellpy"


@dataclass
class ReaderClass(CellPyConfig):
    """Settings for reading data."""

    diagnostics: bool = False
    filestatuschecker: str = "size"
    force_step_table_creation: bool = True
    force_all: bool = False  # not used yet - should be used when saving
    sep: str = ";"
    cycle_mode: Optional[str] = None  # None: from the defaults profile (#1248)
    sorted_data: bool = True  # finding step-types assumes sorted data
    select_minimal: bool = False
    limit_loaded_cycles: Optional[int] = (
        None  # limit loading cycles to given cycle number
    )
    ensure_step_table: bool = False
    ensure_summary_table: bool = False
    voltage_interpolation_step: float = 0.01
    time_interpolation_step: float = 10.0
    capacity_interpolation_step: float = 2.0
    use_cellpy_stat_file: bool = False
    auto_dirs: bool = (
        True  # v2.0 search in prm-file for res and hdf5 dirs in cellpy.get()
    )
    max_raw_files_to_merge: int = 20  # guard against accidentally passing too many files
    jupyter_executable: str = "jupyter"
    # Phase B / #560 flag day: opt-in to producing the native raw from the
    # two-stage harmonize(parse()) pipeline instead of the legacy
    # loader()+to_native rename. Default OFF — see cellpy.config.models for why
    # it is not yet safe as the default. Single-file loads only; multi-file
    # merges and parse failures keep the legacy path regardless.
    use_harmonized_raw: bool = True
    # update() re-applies stored counter resets (#1297) to re-read rows.
    reapply_counter_resets: bool = True
    # chunk_rows reads of pec_csv (#1314): "stream" (default, #1321), "polars" spool or "pandas" chunks.
    chunk_engine: str = "stream"
    # pec_csv files >= auto_chunk_mib MiB are read auto_chunk_rows rows at a time (#1314).
    auto_chunk_mib: Optional[float] = 256.0
    auto_chunk_rows: int = 200_000
    # files a stream-engine campaign build_cellpy_file reads at the same time (#1321).
    build_read_workers: int = 1
    date_time_format: str = "%Y-%m-%d %H:%M:%S:%f"


@dataclass
class DbClass(CellPyConfig):
    """Settings for the handling the simple database."""

    db_type: str = "simple_excel_reader"
    db_table_name: str = "db_table"  # used for simple excel db reader
    db_header_row: int = 0  # used for simple excel db reader
    db_unit_row: int = 1  # used for simple excel db reader
    db_data_start_row: int = 2  # used for simple excel db reader
    db_search_start_row: int = 2  # used for simple excel db reader
    db_search_end_row: int = -1  # used for simple excel db reader
    db_file_sqlite: str = "excel.db"  # used when converting from Excel to sqlite
    # database connection string - used for more advanced db readers:
    db_connection: Optional[str] = None


@dataclass
class DbColsClass(CellPyConfig):  # used for simple excel db reader
    """Names of the columns in the simple database."""

    # Note to developers:
    #  1) This is ONLY for the excel-reader (dbreader.py)! More advanced
    #     readers should get their own way of handling the db-columns.
    #  2) If you would like to change the names of the attributes,
    #     you will have to change the names in the
    #        a .cellpy_prms_default.conf
    #        b. dbreader.py
    #        c. test_dbreader.py
    #        d. internal_settings.py (renaming when making sqlite from Excel)
    #     As well as the DbColsTypeClass below.

    id: str = "id"
    exists: str = "exists"
    project: str = "project"
    label: str = "label"
    group: str = "group"
    selected: str = "selected"
    cell_name: str = "cell"
    cell_type: str = "cell_type"
    experiment_type: str = "experiment_type"
    mass_active: str = "mass_active_material"
    area: str = "area"
    mass_total: str = "mass_total"
    loading: str = "loading_active_material"
    nom_cap: str = "nominal_capacity"
    nom_cap_specifics: str = "nominal_capacity_specifics"
    file_name_indicator: str = "file_name_indicator"
    instrument: str = "instrument"
    raw_file_names: str = "raw_file_names"
    cellpy_file_name: str = "cellpy_file_name"
    comment_slurry: str = "comment_slurry"
    comment_cell: str = "comment_cell"
    comment_general: str = "comment_general"
    freeze: str = "freeze"
    argument: str = "argument"

    batch: str = "batch"
    sub_batch_01: str = "b01"
    sub_batch_02: str = "b02"
    sub_batch_03: str = "b03"
    sub_batch_04: str = "b04"
    sub_batch_05: str = "b05"
    sub_batch_06: str = "b06"
    sub_batch_07: str = "b07"


@dataclass
class DbColsUnitClass(CellPyConfig):
    """Unit of the columns in the simple database."""

    # Note to developers:
    #  1) This is ONLY for the excel-reader (dbreader.py)! More advanced
    #     readers should get their own way of handling the db-columns.

    id: str = "str"
    exists: str = "int"
    project: str = "str"
    label: str = "str"
    group: str = "str"
    selected: str = "int"
    cell_name: str = "str"
    cell_type: str = "str"
    experiment_type: str = "str"
    mass_active: str = "float"
    area: str = "float"
    mass_total: str = "float"
    loading: str = "float"
    nom_cap: str = "float"
    file_name_indicator: str = "str"
    instrument: str = "str"
    raw_file_names: str = "str"
    cellpy_file_name: str = "str"
    comment_slurry: str = "str"
    comment_cell: str = "str"
    comment_general: str = "str"
    freeze: str = "int"
    argument: str = "str"

    batch: str = "str"
    sub_batch_01: str = "str"
    sub_batch_02: str = "str"
    sub_batch_03: str = "str"
    sub_batch_04: str = "str"
    sub_batch_05: str = "str"
    sub_batch_06: str = "str"
    sub_batch_07: str = "str"


@dataclass
class CellInfoClass(CellPyDataConfig):
    """Values used for setting the parameters related to the cell and the cycling"""

    voltage_lim_low: Optional[float] = None
    voltage_lim_high: Optional[float] = None
    active_electrode_area: float = 1.0
    active_electrode_thickness: float = 1.0
    active_electrode_loading: float = 1.0
    electrolyte_volume: float = 1.0

    electrolyte_type: str = "standard"
    active_electrode_type: str = "standard"
    counter_electrode_type: str = "standard"
    reference_electrode_type: str = "standard"
    experiment_type: str = "cycling"
    cell_type: str = "standard"
    separator_type: str = "standard"
    active_electrode_current_collector: str = "standard"
    reference_electrode_current_collector: str = "standard"
    comment: str = ""


@dataclass
class MaterialsClass(CellPyDataConfig):
    """Default material-specific values used in processing the data."""

    cell_class: str = "Li-Ion"
    default_material: str = "unknown"
    default_mass: float = 1.0
    default_nom_cap: float = 1.0
    default_nom_cap_specifics: Optional[str] = None  # None: from the defaults profile (#1248)




# Section singletons removed — access via deprecated shim (``__getattr__`` → config).


# ------------------------------------------------------------------------------
# Instruments
#
#  This should be updated - currently using dicts instead of subclasses of
#  dataclasses. I guess I could update this but is a bit challenging
#  so maybe replace later  using e.g. pydantic
# ------------------------------------------------------------------------------


# This can stay global:
class AttrDict(dict):
    """A dict whose keys are also attributes.

    Replaces ``python-box``: the four instrument-settings objects below
    were the package's only remaining use, and the only Box features they
    leaned on were attribute access and ``.to_dict()``.
    """

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        self[name] = value

    def to_dict(self) -> dict:
        return dict(self)


# remark! using AttrDict for each instrument
@dataclass
class InstrumentsClass(CellPyConfig):
    """Settings for the instruments."""

    tester: Union[str, None]
    custom_instrument_definitions_file: Union[str, None]
    Arbin: AttrDict
    Maccor: AttrDict
    Neware: AttrDict
    Batmo: AttrDict


# Pre-defined instruments:
# These can stay global:
_Arbin = {
    "max_res_filesize": 150_000_000,
    "chunk_size": None,
    "max_chunks": None,
    "use_subprocess": False,
    "detect_subprocess_need": False,
    "sub_process_path": None,
    "office_version": "64bit",
    "odbc": "pyodbc",
    "search_for_odbc_driver": True,
    "sort_if_subprocess": True,
    "SQL_server": r"localhost\SQLEXPRESS",
    "SQL_UID": "sa",
    "SQL_PWD": "ChangeMe123",
    "SQL_Driver": "SQL Server",
}

Arbin = AttrDict(_Arbin)

_Maccor = {"default_model": "one"}
Maccor = AttrDict(_Maccor)

_Neware = {"default_model": "one", "use_local_fastnda": True}
Neware = AttrDict(_Neware)

_Batmo = {"default_model": "bdf"}
Batmo = AttrDict(_Batmo)

# ------------------------------------------------------------------------------
# Other secret- or non-config (only for developers and super-users)
# ------------------------------------------------------------------------------

_github_repo_parent = "jepegit"
_github_repo = "cellpy"

# The loader settings below moved to cellpy.config in 2.3 (#1329). Loaders read
# the config fields; a changed value here is still honoured (with a
# DeprecationWarning) while the config field is left at its default, until 2.5:
#   _use_local_fastnda      -> config.instruments.Neware.use_local_fastnda
#   _odbc                   -> config.instruments.Arbin.odbc
#   _search_for_odbc_driver -> config.instruments.Arbin.search_for_odbc_driver
#   _sub_process_path       -> config.instruments.Arbin.sub_process_path
#   _sort_if_subprocess     -> config.instruments.Arbin.sort_if_subprocess
#   _date_time_format       -> config.reader.date_time_format
#   _allow_multi_test_file  -> (no loader reads it)
_use_local_fastnda = True

_db_cols_unit = DbColsUnitClass()
_debug = False
_variable_that_is_not_saved_to_config = "Hei"
_prm_default_name = ".cellpy_prms_default.conf"
_prm_globtxt = ".cellpy_prms*.conf"
_odbcs = ["pyodbc", "ado", "pypyodbc"]
_odbc = "pyodbc"
_search_for_odbc_driver = True
_allow_multi_test_file = False
_use_filename_cache = True
_sub_process_path = Path(__file__) / "../../../bin/mdbtools-win/mdb-export"
_sub_process_path = _sub_process_path.resolve()
_sort_if_subprocess = True

from cellpy.readers.cellpy_file.format import FORMAT_V8 as _cellpyfile_format

_cellpyfile_root = _cellpyfile_format.root
_cellpyfile_raw = _cellpyfile_format.raw_dir
_cellpyfile_step = _cellpyfile_format.step_dir
_cellpyfile_summary = _cellpyfile_format.summary_dir
_cellpyfile_fid = _cellpyfile_format.fid_dir
_cellpyfile_common_meta = _cellpyfile_format.common_meta_dir
_cellpyfile_test_dependent_meta = _cellpyfile_format.test_dependent_meta_dir
_cellpyfile_raw_unit_pre_id = _cellpyfile_format.raw_unit_prefix
_cellpyfile_raw_limit_pre_id = _cellpyfile_format.raw_limit_prefix
_cellpyfile_complevel = _cellpyfile_format.complevel
_cellpyfile_complib = _cellpyfile_format.complib
_cellpyfile_raw_format = _cellpyfile_format.raw_format
_cellpyfile_summary_format = _cellpyfile_format.summary_format
_cellpyfile_stepdata_format = _cellpyfile_format.stepdata_format
_cellpyfile_infotable_format = _cellpyfile_format.infotable_format
_cellpyfile_fidtable_format = _cellpyfile_format.fidtable_format

_date_time_format = "%Y-%m-%d %H:%M:%S:%f"


# general settings for loaders
_minimum_columns_to_keep_for_raw_if_exists = [
    "data_point_txt",
    "datetime_txt",
    "test_time_txt",
    "step_time_txt",
    "cycle_index_txt",
    "step_time_txt",
    "step_index_txt",
    "current_txt",
    "voltage_txt",
    "charge_capacity_txt",
    "discharge_capacity_txt",
    "power_txt",
]

# used during development for testing new features

_res_chunk = 0


# The legacy ``prms.Paths`` / ``prms.Reader`` / ... global-mutation shim
# (forwarded capitalized section access to ``cellpy.config`` with a
# DeprecationWarning) was removed in 2.1 (E5, #717). Use ``cellpy.config``
# directly -- e.g. ``config.paths.rawdatadir = ...`` -- or the scoped
# ``cellpy.config.override(...)`` context manager.
