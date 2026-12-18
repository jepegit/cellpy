"""Loaders read their settings from ``cellpy.config``, not ``prms`` (#1329)."""

from __future__ import annotations

import ast
import pathlib
import warnings

import pytest

import cellpy.config as config
from cellpy import _deprecation
from cellpy.config.models import bundled_mdb_export_path
from cellpy.parameters import prms
from cellpy.readers.instruments import _settings

INSTRUMENTS_DIR = pathlib.Path(_settings.__file__).parent
RES_SOURCE = "testdata/data/20160805_test001_45_cc_01.res"


@pytest.fixture(autouse=True)
def _fresh_deprecation_sites(monkeypatch):
    # warn_once warns once per call site; each test should see its own warning.
    monkeypatch.setattr(_deprecation, "_WARNED_SITES", set())


def _arbin(**fields):
    return config.override(instruments={"Arbin": fields})


def test_no_loader_reads_prms_attributes():
    offenders = []
    for path in sorted(INSTRUMENTS_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "prms":
                offenders.append(f"{path.name}:{node.lineno} prms.{node.attr}")
            if isinstance(node, ast.ImportFrom) and any(alias.name == "prms" for alias in node.names):
                offenders.append(f"{path.name}:{node.lineno} imports prms")
    assert offenders == []


@pytest.mark.parametrize(
    "accessor, section, field, value",
    [
        (_settings.arbin_odbc, "Arbin", "odbc", "pypyodbc"),
        (_settings.arbin_search_for_odbc_driver, "Arbin", "search_for_odbc_driver", False),
        (_settings.arbin_sort_if_subprocess, "Arbin", "sort_if_subprocess", False),
        (_settings.neware_use_local_fastnda, "Neware", "use_local_fastnda", False),
    ],
)
def test_instrument_settings_follow_config_override(accessor, section, field, value):
    default = accessor()
    assert default == getattr(getattr(config.instruments, section), field)
    with config.override(instruments={section: {field: value}}):
        assert accessor() == value
    assert accessor() == default


def test_date_time_format_follows_config_override():
    assert _settings.date_time_format() == "%Y-%m-%d %H:%M:%S:%f"
    with config.override(reader={"date_time_format": "%Y/%m/%d"}):
        assert _settings.date_time_format() == "%Y/%m/%d"


def test_defaults_match_old_prms_defaults():
    for name, (_target, default) in _settings.LEGACY_PRMS_GLOBALS.items():
        if name == "_sub_process_path":
            assert prms._sub_process_path == bundled_mdb_export_path()
        else:
            assert getattr(prms, name) == default


def test_sub_process_path_defaults_to_bundled_mdb_export():
    assert config.instruments.Arbin.sub_process_path is None
    assert _settings.arbin_sub_process_path() == str(bundled_mdb_export_path())
    assert _settings.arbin_sub_process_path() == str(prms._sub_process_path)
    with _arbin(sub_process_path="C:/tools/mdb-export.exe"):
        assert _settings.arbin_sub_process_path() == "C:/tools/mdb-export.exe"


def test_changed_prms_global_is_honoured_with_deprecation_warning(monkeypatch):
    monkeypatch.setattr(prms, "_odbc", "pypyodbc")
    with pytest.warns(DeprecationWarning, match=r"prms\._odbc.*config\.instruments\.Arbin\.odbc.*2\.5"):
        assert _settings.arbin_odbc() == "pypyodbc"


def test_changed_prms_sub_process_path_is_honoured(monkeypatch):
    monkeypatch.setattr(prms, "_sub_process_path", pathlib.Path("C:/old/mdb-export"))
    with pytest.warns(DeprecationWarning, match="sub_process_path"):
        assert _settings.arbin_sub_process_path() == str(pathlib.Path("C:/old/mdb-export"))


def test_explicit_config_value_beats_changed_prms_global(monkeypatch):
    monkeypatch.setattr(prms, "_date_time_format", "%d.%m.%Y")
    with config.override(reader={"date_time_format": "%Y"}):
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            assert _settings.date_time_format() == "%Y"


def test_untouched_prms_globals_do_not_warn():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        _settings.arbin_odbc()
        _settings.arbin_search_for_odbc_driver()
        _settings.arbin_sort_if_subprocess()
        _settings.arbin_sub_process_path()
        _settings.date_time_format()
        _settings.neware_use_local_fastnda()


def test_arbin_res_subprocess_settings_are_read_at_call_time(monkeypatch):
    from cellpy.readers.instruments import arbin_res

    monkeypatch.setattr(arbin_res, "_is_posix", False)
    assert arbin_res._use_subprocess() is False
    with _arbin(use_subprocess=True, sub_process_path="D:/mdb/mdb-export.exe"):
        assert arbin_res._use_subprocess() is True
        assert arbin_res._sub_process_path() == "D:/mdb/mdb-export.exe"
    assert arbin_res._sub_process_path() == str(bundled_mdb_export_path())

    monkeypatch.setattr(arbin_res.platform, "architecture", lambda: ("64bit", ""))
    with _arbin(detect_subprocess_need=True, office_version="32bit"):
        assert arbin_res._use_subprocess() is True
    with _arbin(detect_subprocess_need=True, office_version="64bit"):
        assert arbin_res._use_subprocess() is False

    monkeypatch.setattr(arbin_res, "_is_posix", True)
    with _arbin(sub_process_path="D:/mdb/mdb-export.exe"):
        assert arbin_res._sub_process_path() == "mdb-export"


def test_arbin_res_odbc_module_follows_config(monkeypatch):
    from cellpy.readers.instruments import arbin_res

    sentinel = object()
    monkeypatch.setattr(arbin_res, "_DBLOADERS", {"pypyodbc": sentinel})
    with _arbin(odbc="pypyodbc"):
        assert arbin_res._get_dbloader() is sentinel
    with _arbin(odbc="no-such-module"):
        assert arbin_res._get_dbloader() is None


def test_arbin_sql_h5_date_format_follows_config():
    from cellpy.readers.instruments import arbin_sql_h5

    ticks = "16000000000000000"  # 1.6e9 s in 100 ns ticks
    with config.override(reader={"date_time_format": "%Y"}):
        assert arbin_sql_h5.from_arbin_to_datetime(ticks) == "2020"


def _reverse_mdb_normal_table(monkeypatch):
    """Make mdb-export's normal table come back in reverse data-point order."""
    from cellpy.readers.instruments import arbin_res

    real_read_csv = arbin_res.pd.read_csv

    def reversed_normal(path, *args, **kwargs):
        frame = real_read_csv(path, *args, **kwargs)
        if str(path).endswith("normal_tmp.csv"):
            frame = frame.iloc[::-1].reset_index(drop=True)
        return frame

    monkeypatch.setattr(arbin_res.pd, "read_csv", reversed_normal)


def _parse_res_data_points():
    from cellpy.readers import data_structures as ds

    loader = ds.generate_default_factory().create("arbin_res")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            vendor = loader.parse(RES_SOURCE)
    except Exception as exc:  # noqa: BLE001 - backend (mdbtools) missing here
        pytest.skip(f"arbin_res backend unavailable here: {exc}")
    return list(vendor["Data_Point"])


def test_arbin_res_sort_if_subprocess_is_read_from_config(monkeypatch):
    _reverse_mdb_normal_table(monkeypatch)
    points = _parse_res_data_points()
    assert points == sorted(points)
    with _arbin(sort_if_subprocess=False):
        unsorted = _parse_res_data_points()
    assert unsorted == sorted(unsorted, reverse=True)
