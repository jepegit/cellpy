import logging
import warnings
from abc import ABC

import pytest
from cellpy.readers.instruments.configurations import register_configuration_from_module
from cellpy.readers.instruments.base import AutoLoader
from cellpy.readers import data_structures as core
from cellpy import config, log

from . import instrument_configuration_module


with warnings.catch_warnings():
    # AutoLoader is deprecated (removed in 2.6, #1369); this checks it still works.
    warnings.simplefilter("ignore", DeprecationWarning)

    class MockLoader(AutoLoader, ABC):
        """This is a minimal subclass of AutoLoader that
        reads its configuration from the 'instrument_configuration_module'
        located in the 'tests' directory.
        """

        def pre_init(self):
            self.supported_models = None
            self.default_model = None
            self.auto_register_config = False
            self.config_params = register_configuration_from_module(
                name="test",
                _m=instrument_configuration_module,
            )

        def parse_formatter_parameters(self):
            pass

        def parse_loader_parameters(self):
            pass

        def query_file(self):
            pass

        @staticmethod
        def return_42():
            return 42


log.setup_logging(default_level=logging.DEBUG, testing=True)


def test_set_db_instrument(cellpy_data_instance):
    cellpy_data_instance.set_instrument(instrument="arbin_sql")
    assert cellpy_data_instance.loader_class.is_db is True


def test_set_non_db_instrument(cellpy_data_instance):
    cellpy_data_instance.set_instrument(instrument="arbin_res")
    assert cellpy_data_instance.loader_class.is_db is not True


def test_set_non_db_and_db_instrument(cellpy_data_instance):
    instruments = [
        ("arbin_sql", True),
        ("arbin_res", False),
        ("arbin_sql", True),
        ("arbin_sql_7", True),
    ]
    for instrument, is_db in instruments:
        cellpy_data_instance.set_instrument(instrument=instrument)
        assert cellpy_data_instance.loader_class.is_db is is_db


def test_2_set_instrument(cellpy_data_instance):
    cellpy_data_instance.set_instrument(instrument="arbin_res")


@pytest.mark.xfail
def test_set_instrument_selecting_default_not_defined(cellpy_data_instance):
    # uses custom.py as loader
    config.instruments.custom_instrument_definitions_file = None
    cellpy_data_instance.set_instrument(instrument="custom")


def test_set_instrument_selecting_default(cellpy_data_instance, parameters):
    # uses custom.py as loader
    config.instruments.custom_instrument_definitions_file = (
        parameters.custom_instrument_definitions_file
    )
    cellpy_data_instance.set_instrument(instrument="custom")


def test_set_instrument_and_instrument_file(cellpy_data_instance, parameters):
    # uses custom.py as loader
    cellpy_data_instance.set_instrument(
        instrument="custom",
        instrument_file=parameters.custom_instrument_definitions_file,
    )


def test_set_instrument_and_instrument_file_using_sep(cellpy_data_instance, parameters):
    # uses custom.py as loader
    instrument = "custom" + "::" + parameters.custom_instrument_definitions_file
    cellpy_data_instance.set_instrument(instrument=instrument)


@pytest.mark.xfail
def test_set_instrument_missing_file(cellpy_data_instance, parameters):
    # uses custom.py as loader
    config.instruments.custom_instrument_definitions_file = (
        "a-file-that-should-not-exist.yml"
    )
    cellpy_data_instance.set_instrument(instrument="custom")


def test_set_instrument_by_filename(cellpy_data_instance, parameters):
    instrument = "maccor_txt"
    cellpy_data_instance.set_instrument(instrument=instrument)


def test_registering_module():
    mloader = MockLoader()
    assert mloader.config_params.unit_labels["resistance"] == "Ohms"
    assert mloader.return_42() == 42


def test_registering_module_post_processors():
    mloader = MockLoader()
    assert mloader.config_params.post_processors["replace"]["one"] == "two"


def test_list_available_instruments():
    pass


@pytest.mark.parametrize(
    "parameter, loader, expected",
    [
        ("raw_ext", "arbin_res", "res"),
        ("instrument_name", "arbin_res", "arbin_res"),
        ("raw_ext", "arbin_sql", None),
        ("instrument_name", "arbin_sql", "arbin_sql"),
        ("raw_ext", "arbin_sql_csv", "csv"),
        ("instrument_name", "arbin_sql_csv", "arbin_sql_csv"),
        ("raw_ext", "arbin_sql_xlsx", "xlsx"),
        ("instrument_name", "arbin_sql_xlsx", "arbin_sql_xlsx"),
        # ("instrument_name", "custom", "custom"),  # requires an instrument file (not supported for .query yet)
        # ("raw_ext", "custom", "*"),  # requires an instrument file (not supported for .query yet)
        # ("instrument_name", "local_instrument", "custom"),  # requires an instrument file (not supported for .query yet)
        # ("raw_ext", "local_instrument", "*"),  # requires an instrument file (not supported for .query yet)
        ("instrument_name", "maccor_txt", "maccor_txt"),
        ("raw_ext", "maccor_txt", "txt"),
        ("instrument_name", "pec_csv", "pec_csv"),
        ("raw_ext", "pec_csv", "csv"),
        ("instrument_name", "biologics_mpr", "biologics_mpr"),
        ("raw_ext", "biologics_mpr", "mpr"),
        # ("instrument_name", "old_custom", "old_custom"),  # requires an instrument file (not supported for .query yet)
        # ("raw_ext", "old_custom", "*"),  # requires an instrument file (not supported for .query yet)
    ],
)
def test_query_instrument(parameter, loader, expected):
    instrument_factory = core.InstrumentFactory()
    instruments = core.find_all_instruments()
    for instrument_id, instrument in instruments.items():
        instrument_factory.register_builder(instrument_id, instrument)

    assert instrument_factory.query(loader, parameter) == expected


@pytest.mark.parametrize("instrument", ["custom", "local_instrument"])
def test_factory_loader_is_package_path_class(parameters, instrument):
    """A registry-created loader must be the *same class object* as the one
    imported by package path.

    Loading in-tree loaders by file path used to create a duplicate module
    (e.g. a bare ``custom`` alongside ``cellpy.readers.instruments.custom``),
    so ``isinstance`` checks failed, class-level state existed twice, and
    monkeypatching the package-path class silently missed the instantiated one.
    """
    import importlib

    module = importlib.import_module(f"cellpy.readers.instruments.{instrument}")

    factory = core.generate_default_factory()
    loader = factory.create(
        instrument,
        instrument_file=parameters.custom_instrument_definitions_file,
    )

    # A ported module (Stage 6, #1368) is reached through a binding around
    # its LOADER class; check the class the factory actually instantiated.
    from cellpy.readers.instruments.binding import ContractLoaderBinding

    if isinstance(loader, ContractLoaderBinding):
        loader = loader.loader
    expected = getattr(module, "LOADER", None) or module.DataLoader
    assert type(loader).__module__ == f"cellpy.readers.instruments.{instrument}"
    assert type(loader) is expected
    assert isinstance(loader, expected)


# ---- app-facing list_instruments (#786 / #938) --------------------------------


@pytest.mark.essential
def test_require_mdb_export_names_mdbtools(monkeypatch):
    from cellpy.exceptions import OptionalDependencyError
    from cellpy.readers.instruments import arbin_res

    monkeypatch.setattr(arbin_res.shutil, "which", lambda cmd: None)
    with pytest.raises(OptionalDependencyError, match="mdbtools"):
        arbin_res.require_mdb_export("mdb-export")


@pytest.mark.essential
def test_require_mdb_export_ignores_windows_path(monkeypatch):
    from cellpy.readers.instruments import arbin_res

    monkeypatch.setattr(arbin_res.shutil, "which", lambda cmd: None)
    arbin_res.require_mdb_export(r"C:\Program Files\mdb-export.exe")


@pytest.mark.essential
def test_list_instruments_shape_and_known_entry():
    import cellpy

    rows = cellpy.list_instruments()
    assert isinstance(rows, list) and rows
    for row in rows:
        assert set(row) == {
            "id",
            "label",
            "models",
            "suffixes",
            "available",
            "reason",
        }
        assert isinstance(row["models"], list)
        assert isinstance(row["suffixes"], list)
        assert isinstance(row["available"], bool)
        if row["available"]:
            assert row["reason"] is None
        else:
            assert isinstance(row["reason"], str) and row["reason"]

    by_id = {row["id"]: row for row in rows}
    assert "maccor_txt" in by_id
    maccor = by_id["maccor_txt"]
    assert maccor["label"] == "Maccor (text)"
    assert maccor["suffixes"] == [".txt"]
    assert maccor["models"]  # non-empty
    assert maccor["available"] is True
    # derived labels for a couple more (no per-instrument table)
    assert by_id["arbin_sql_csv"]["label"] == "Arbin SQL (CSV)"
    assert by_id["pec_csv"]["label"] == "PEC (CSV)"


@pytest.mark.essential
def test_list_instruments_includes_failed_sql_create(monkeypatch):
    import cellpy
    from cellpy.readers import data_structures as core

    original = core.InstrumentFactory.create_models

    def boom(self, key, **kwargs):
        if key in ("arbin_sql", "arbin_sql_7"):
            raise ImportError("libodbc.so.2: cannot open shared object file")
        return original(self, key, **kwargs)

    monkeypatch.setattr(core.InstrumentFactory, "create_models", boom)
    by_id = {row["id"]: row for row in cellpy.list_instruments()}
    row = by_id["arbin_sql"]
    assert row["available"] is False
    assert "libodbc.so.2" in row["reason"]
    assert row["models"] == []
    assert row["suffixes"] == []
    assert row["label"] == "Arbin SQL"


@pytest.mark.essential
def test_list_instruments_marks_arbin_res_when_mdb_export_missing(monkeypatch):
    import cellpy
    from cellpy.readers.instruments import arbin_res

    monkeypatch.setattr(
        arbin_res,
        "mdb_export_unavailable_reason",
        lambda sub_process_path=None: "needs mdbtools (test)",
    )
    by_id = {row["id"]: row for row in cellpy.list_instruments()}
    row = by_id["arbin_res"]
    assert row["available"] is False
    assert "mdbtools" in row["reason"]
    assert row["models"]
    assert ".res" in row["suffixes"]


@pytest.mark.essential
def test_list_instruments_is_quiet(caplog):
    """No per-non-loader-module warnings escape (the whole point, #786).

    Probe failures historically used bare ``logging.warning`` (root logger);
    silencing only ``logging.getLogger("cellpy")`` was not enough. Assert on
    logging WARNING records, not just Python ``warnings``.
    """
    import warnings

    import cellpy

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with caplog.at_level(logging.WARNING):
            cellpy.list_instruments()
    assert not caught, [str(w.message) for w in caught]
    probe_noise = [
        r
        for r in caplog.records
        if r.levelno >= logging.WARNING and "Could not create loader" in r.getMessage()
    ]
    assert not probe_noise, [r.getMessage() for r in probe_noise]


@pytest.mark.parametrize(
    "instrument, model",
    [("maccor_txt", "THREE"), ("neware_txt", "ONE"), ("batmo_bdf", "BDF")],
)
def test_instrument_configurations_shows_the_model_settings(instrument, model):
    """The ported loaders still show their configuration, as in 2.3 (tutorial 06)."""
    info = core.instrument_configurations(instrument)[instrument]

    assert model in info["__all__"]
    assert info[model]["config_params"].formatters
    assert info["default"]["config_params"] is not None


def test_instrument_configurations_describes_the_loader():
    info = core.instrument_configurations("pec_csv")["pec_csv"]["default"]

    assert info["config_params"] is None  # not configuration-driven
    assert "PEC" in info["doc"]
