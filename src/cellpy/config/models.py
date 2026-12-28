"""Pydantic models mirroring legacy prms sections."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cellpycore.units import CellpyUnits
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from cellpy.utils.rpt import BUILTIN_RPT_NAME, RPT_RATE_TOLERANCE

from cellpy.config.types import LimitLoadedCycles, OtherPathField, PathField


def is_instrument_credential_key(key: str) -> bool:
    """Return True for credential-ish keys under ``instruments.*``.

    Legacy Arbin SQL settings (``SQL_PWD``, ``SQL_UID``) and generic password
    keys must never persist in TOML. Host / driver / server names are not
    credentials.
    """
    upper = str(key).upper()
    if upper in {"SQL_PWD", "SQL_UID"}:
        return True
    if "PASSWORD" in upper:
        return True
    if upper.endswith("_PWD") or upper.endswith("PWD"):
        return True
    return False


def scrub_instrument_credentials(data: dict[str, Any]) -> dict[str, Any]:
    """Remove credential-ish keys from ``instruments`` sections in place.

    Args:
        data: A config dict (typically a ``model_dump`` result).

    Returns:
        The same dict, mutated.
    """
    instruments = data.get("instruments")
    if not isinstance(instruments, dict):
        return data
    for section in instruments.values():
        if not isinstance(section, dict):
            continue
        for key in list(section):
            if is_instrument_credential_key(key):
                section.pop(key, None)
    return data


class PathsConfig(BaseModel):
    """Paths used in cellpy."""

    # validate_assignment keeps the mutable-session ergonomics *validated*
    # (config plan §3.1): assigning a plain string re-runs the PathField /
    # OtherPathField coercion instead of storing a raw str that breaks
    # serialization later (seen via `cellpy info --params` after batch runs).
    model_config = ConfigDict(arbitrary_types_allowed=True, validate_assignment=True)

    outdatadir: PathField = Path.cwd()
    rawdatadir: OtherPathField = Path.cwd()
    cellpydatadir: OtherPathField = Path.cwd()
    db_path: PathField = Path.cwd()
    filelogdir: PathField = Path.cwd()
    examplesdir: PathField = Path.cwd()
    notebookdir: PathField = Path.cwd()
    templatedir: PathField = Path.cwd()
    batchfiledir: PathField = Path.cwd()
    instrumentdir: PathField = Path.cwd()
    db_filename: str = "cellpy_db.xlsx"
    env_file: PathField = Path.home() / ".env_cellpy"
    # "prefix=/local/folder;..." for metadata-source file URIs (#1222);
    # the CELLPY_URI_MAP environment variable wins
    uri_map: str = ""


class FileNamesConfig(BaseModel):
    """Settings for file names and file handling."""

    file_name_format: str = "YYYYMMDD_[NAME]EEE_CC_TT_RR"
    raw_extension: str = "res"
    reg_exp: str | None = None
    sub_folders: bool = True
    file_list_location: str | None = None
    file_list_type: str | None = None
    file_list_name: str | None = None
    cellpy_file_extension: str = "cellpy"


class ReaderConfig(BaseModel):
    """Settings for reading data."""

    diagnostics: bool = False
    filestatuschecker: str = "size"
    force_step_table_creation: bool = True
    force_all: bool = False
    sep: str = ";"
    # None: from the defaults profile (``config.defaults.profile``, or the
    # instrument's own; see cellpy.config.profiles). A value here wins (#1248).
    cycle_mode: str | None = None
    sorted_data: bool = True
    select_minimal: bool = False
    limit_loaded_cycles: LimitLoadedCycles = None
    ensure_step_table: bool = False
    ensure_summary_table: bool = False
    voltage_interpolation_step: float = 0.01
    time_interpolation_step: float = 10.0
    capacity_interpolation_step: float = 2.0
    use_cellpy_stat_file: bool = False
    auto_dirs: bool = True
    max_raw_files_to_merge: int = 20
    jupyter_executable: str = "jupyter"
    # Phase B / #560 flag day: opt-in to producing the native raw from the
    # two-stage harmonize(parse()) pipeline rather than the legacy
    # loader()+to_native rename. Default OFF: the flip currently drops aux
    # columns not in aux_map and renumbers data_point, and applies to loaders
    # whose two-stage path is unverified, so it is not yet safe as the default.
    # Turn on per session once a loader is hardened. Single-file loads only;
    # multi-file merges and parse failures keep the legacy path regardless.
    use_harmonized_raw: bool = True
    # update() re-applies the cell's stored counter resets (#1297) to the
    # rows it re-reads. Off: those cuts are dropped, with a warning.
    reapply_counter_resets: bool = True
    # chunk_rows reads of pec_csv (#1314): "stream" (default since 2.4.0b2,
    # #1321) reads the csv in blocks without a spool and folds the chunks as
    # polars frames, falling back to "polars" for a file it cannot type the same
    # way; "polars" parses the csv once into a temporary parquet spool;
    # "pandas" reads it chunk by chunk (old path).
    chunk_engine: str = "stream"
    # pec_csv files at least this many MiB are read in chunks of auto_chunk_rows
    # rows when no chunk_rows is given (#1314); None: always read whole files.
    auto_chunk_mib: float | None = 256.0
    auto_chunk_rows: int = 200_000
    # files a campaign build_cellpy_file with chunk_engine "stream" reads at the
    # same time, in threads (#1321). 1 keeps the peak memory of reading the
    # biggest file; more is faster (about 25% with 2) and takes more memory.
    build_read_workers: int = 1
    # strftime / to_datetime format for the date strings the Arbin SQL and
    # Neware xlsx loaders write and parse. Was ``prms._date_time_format`` (#1329).
    date_time_format: str = "%Y-%m-%d %H:%M:%S:%f"


class DbConfig(BaseModel):
    """Settings for the simple database."""

    db_type: str = "simple_excel_reader"
    db_table_name: str = "db_table"
    db_header_row: int = 0
    db_unit_row: int = 1
    db_data_start_row: int = 2
    db_search_start_row: int = 2
    db_search_end_row: int = -1
    db_file_sqlite: str = "excel.db"
    db_connection: str | None = None


class DbColsConfig(BaseModel):
    """Maps cellpy field names to Excel header strings for the simple reader."""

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


class BatchConfig(BaseModel):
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
    summary_plot_height_fractions: list[float] = Field(default_factory=lambda: [0.2, 0.5, 0.3])


class ArbinConfig(BaseModel):
    """Arbin instrument knobs (SQL credentials live in ``secrets``)."""

    model_config = ConfigDict(extra="allow")

    max_res_filesize: int = 150_000_000
    chunk_size: int | None = None
    max_chunks: int | None = None
    use_subprocess: bool = False
    detect_subprocess_need: bool = False
    # Path to mdb-export used on Windows when use_subprocess is on. None: the
    # bundled ``bin/mdbtools-win/mdb-export`` (see ``bundled_mdb_export_path``).
    # Posix always uses ``mdb-export`` from PATH.
    sub_process_path: str | None = None
    office_version: str = "64bit"
    # Python module used to open .res files over ODBC on Windows
    # ("pyodbc" or "pypyodbc"). Was ``prms._odbc`` before 2.3 (#1329).
    odbc: str = "pyodbc"
    # Look up the "Microsoft Access Driver" among the installed ODBC drivers.
    # Was ``prms._search_for_odbc_driver`` (#1329).
    search_for_odbc_driver: bool = True
    # Sort the mdb-export output on data point. Was ``prms._sort_if_subprocess``.
    sort_if_subprocess: bool = True


def bundled_mdb_export_path() -> Path:
    """Path of the mdb-export shipped for Windows (``ArbinConfig.sub_process_path`` None).

    Same path as the old ``prms._sub_process_path``.
    """
    import cellpy.parameters as _parameters

    return (Path(_parameters.__file__).parent / "../../bin/mdbtools-win/mdb-export").resolve()


class MaccorConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    default_model: str = "one"


class NewareConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    default_model: str = "one"
    # neware_nda: use the fastnda copy bundled with cellpy (cellpy.libs) instead
    # of the installed ``fastnda`` package. Was ``prms._use_local_fastnda`` (#1329).
    use_local_fastnda: bool = True


class BatmoConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    default_model: str = "bdf"


class InstrumentsConfig(BaseModel):
    """Instrument settings (legacy capitalized instrument keys preserved)."""

    # Same default as in ``.cellpy_prms_default.conf`` (#165).
    tester: str | None = "arbin_res"
    custom_instrument_definitions_file: str | None = None
    Arbin: ArbinConfig = Field(default_factory=ArbinConfig)
    Maccor: MaccorConfig = Field(default_factory=MaccorConfig)
    Neware: NewareConfig = Field(default_factory=NewareConfig)
    Batmo: BatmoConfig = Field(default_factory=BatmoConfig)


class CellInfoDefaults(BaseModel):
    """Default cell parameters (values in cellpy units by convention)."""

    # None: not known. Was 0.0 / 1.0 V (a silicon half-cell window) before 2.4 (#1248).
    voltage_lim_low: float | None = None
    voltage_lim_high: float | None = None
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


class MaterialsDefaults(BaseModel):
    """Default material-specific values (cellpy units by convention)."""

    cell_class: str = "Li-Ion"
    default_material: str = "unknown"
    # Placeholders used when a cell has no mass / nominal capacity; cellpy.get
    # warns (PlaceholderMetadataWarning) when the summary relies on them (#1248).
    default_mass: float = 1.0
    default_nom_cap: float = 1.0
    # None: from the defaults profile (see cellpy.config.profiles). A value
    # here wins for every instrument (#1248).
    default_nom_cap_specifics: str | None = None


class ScienceDefaults(BaseModel):
    """Merged CellInfo + Materials defaults for metadata construction."""

    # What is usually known about a cell, and so how cellpy normalises it:
    # "material" (active mass, gravimetric, anode half-cell), "electrode"
    # (area, areal, full cell) or "cell" (nominal capacity, absolute, full
    # cell). None: by instrument (PEC, Neware and Maccor are "cell", the rest
    # "material"); see cellpy.config.profiles (#1248).
    profile: str | None = None

    cell_info: CellInfoDefaults = Field(default_factory=CellInfoDefaults)
    materials: MaterialsDefaults = Field(default_factory=MaterialsDefaults)


class UnitsConfig(BaseModel):
    """Session unit policy; keys validated against ``cellpycore.units.CellpyUnits``."""

    current: str = "A"
    charge: str = "mAh"
    voltage: str = "V"
    time: str = "sec"
    resistance: str = "ohm"
    power: str = "W"
    energy: str = "Wh"
    frequency: str = "hz"
    mass: str = "mg"
    nominal_capacity: str = "mAh/g"
    specific_gravimetric: str = "g"
    specific_areal: str = "cm**2"
    specific_volumetric: str = "cm**3"
    length: str = "cm"
    area: str = "cm**2"
    volume: str = "cm**3"
    temperature: str = "C"
    pressure: str = "bar"

    def as_cellpy_units(self) -> CellpyUnits:
        return CellpyUnits(**self.model_dump())


class SecretsConfig(BaseModel):
    """Credentials — env / ``.env`` only; never read from or written to TOML.

    ``password`` is a `SecretStr`, so it does not leak through
    ``repr()``, logs, tracebacks or ``model_dump()``. Read the actual value with
    `get_password` at the point of use, never earlier.

    The other three are *not* secret material — a host, a user name and a path
    to a key file — so they stay plain strings. They live here because they
    arrive from the same env layer and the same consumers need them together
    (config plan decision 5).
    """

    model_config = ConfigDict(validate_assignment=True)

    password: SecretStr | None = None
    key_filename: str | None = None
    host: str | None = None
    user: str | None = None

    def get_password(self) -> str | None:
        """The plain password, or None. Call at the point of use."""
        return None if self.password is None else self.password.get_secret_value()


_RPT_BOOL_FIELDS = frozenset({"curves", "required", "isolate_cycles"})
_RPT_INT_FIELDS = frozenset({"schema", "schema_version", "version", "max_gap"})


def _reject_rpt_coercion(data: Any) -> Any:
    """Stop pydantic turning ``True`` into ``1.0`` or ``1.0`` into schema ``1``."""

    if not isinstance(data, dict):
        return data
    for key, value in data.items():
        if isinstance(value, bool) and key not in _RPT_BOOL_FIELDS:
            raise ValueError(f"RPT {key} must not be a bool")
        if key in _RPT_INT_FIELDS and value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"RPT {key} must be an int, got {value!r}")
    return data


class RptBandModel(BaseModel):
    """One summary setpoint inside an RPT role."""

    model_config = ConfigDict(extra="forbid")

    column: str
    value: float
    delta: float

    @model_validator(mode="before")
    @classmethod
    def _no_bool_coercion(cls, data: Any) -> Any:
        return _reject_rpt_coercion(data)


class RptRoleModel(BaseModel):
    """One sub-test. Unknown keys are errors."""

    model_config = ConfigDict(extra="forbid")

    name: str
    charge_rate: float | str | None = None
    discharge_rate: float | str | None = None
    rate_tolerance: float | None = None
    temperature: float | None = None
    temperature_delta: float | None = None
    curves: bool = False
    required: bool = True
    variables: list[str] = Field(default_factory=list)
    bands: list[RptBandModel] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _no_bool_coercion(cls, data: Any) -> Any:
        return _reject_rpt_coercion(data)


class RptDefinition(BaseModel):
    """One recipe body. The catalog key is the name when ``name`` is omitted.

    The document key is ``schema``. The attribute is ``schema_version`` so it
    does not shadow ``BaseModel.schema``.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str | None = None
    version: int = 1
    schema_version: int = Field(default=1, alias="schema")
    rate_tolerance: float = RPT_RATE_TOLERANCE
    temperature: float | None = 25.0
    temperature_delta: float = 1.0
    max_gap: int = 0
    isolate_cycles: bool = False
    roles: list[RptRoleModel] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _no_bool_coercion(cls, data: Any) -> Any:
        return _reject_rpt_coercion(data)


class RptConfig(BaseModel):
    """Named reference-performance recipes. The builtin catalog is applied at lookup.

    ``definitions`` replaces a builtin of the same name. Omitted fields take
    the recipe defaults, not the rest of the builtin. ``definitions`` defaults
    to empty so the builtin ``c20_25c`` stays in code, not in this model.
    """

    model_config = ConfigDict(extra="forbid")

    default: str = BUILTIN_RPT_NAME
    definitions: dict[str, RptDefinition] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _no_bool_coercion(cls, data: Any) -> Any:
        return _reject_rpt_coercion(data)

    @model_validator(mode="after")
    def _recipes_are_valid(self) -> RptConfig:
        from cellpy.utils.rpt import _recipes_for

        if not isinstance(self.default, str) or self.default.strip() == "" or self.default != self.default.strip():
            raise ValueError("RPT default name is empty")
        _recipes_for(self)
        return self


class CellpyConfig(BaseModel):
    """Root configuration object (parallel to legacy prms)."""

    model_config = ConfigDict(validate_assignment=True)

    paths: PathsConfig = Field(default_factory=PathsConfig)
    file_names: FileNamesConfig = Field(default_factory=FileNamesConfig)
    reader: ReaderConfig = Field(default_factory=ReaderConfig)
    db: DbConfig = Field(default_factory=DbConfig)
    db_cols: DbColsConfig = Field(default_factory=DbColsConfig)
    batch: BatchConfig = Field(default_factory=BatchConfig)
    instruments: InstrumentsConfig = Field(default_factory=InstrumentsConfig)
    defaults: ScienceDefaults = Field(default_factory=ScienceDefaults)
    units: UnitsConfig = Field(default_factory=UnitsConfig)
    rpt: RptConfig = Field(default_factory=RptConfig)
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)

    def model_dump_for_file(self) -> dict[str, Any]:
        """Dump config suitable for TOML persistence (secrets excluded).

        Drops the ``[secrets]`` section and strips credential-ish keys from
        ``instruments.*`` (legacy Arbin ``SQL_PWD`` / ``SQL_UID``, etc.) so a
        Settings → Save path cannot write plaintext database credentials.
        """

        data = self.model_dump(mode="json", by_alias=True)
        data.pop("secrets", None)
        scrub_instrument_credentials(data)
        return data


def inventory_paths_config(root: Path) -> PathsConfig:
    """Build ``PathsConfig`` with every directory rooted at ``root`` (parity tests)."""

    return PathsConfig(
        outdatadir=root,
        rawdatadir=root,
        cellpydatadir=root,
        db_path=root,
        filelogdir=root,
        examplesdir=root,
        notebookdir=root,
        templatedir=root,
        batchfiledir=root,
        instrumentdir=root,
        db_filename="cellpy_db.xlsx",
        env_file=root / ".env_cellpy",
    )


def default_inventory_config(root: Path) -> CellpyConfig:
    """Fresh config for inventory parity (fixed path root, otherwise model defaults)."""

    return CellpyConfig(paths=inventory_paths_config(root))
