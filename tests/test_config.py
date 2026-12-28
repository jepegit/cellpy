"""Tests for the parallel pydantic config stack (issue #452)."""

from __future__ import annotations

from pathlib import Path

import pytest
import tomllib
from cellpycore.units import CellpyUnits

from cellpy.config import LoadOptions, override, reload, reset_session, set_load_options, sources
from cellpy.config.loader import active_config_file, load_config, write_toml
from cellpy.config.migrate import convert_yaml_to_toml_dict
from cellpy.config.models import UnitsConfig
from cellpy.config.sources import SourceLayer
from tests.config_support import assert_config_inventory_parity, collect_config_inventory
from tests.prms_support import INVENTORY_ROOT


@pytest.fixture(autouse=True)
def _reset_config_session():
    reset_session()
    yield
    reset_session()


@pytest.fixture
def isolated_config():
    """Leak-free scoped config for tests."""

    with override():
        from cellpy.config import get_config

        yield get_config()


@pytest.mark.essential
def test_config_inventory_parity():
    actual = collect_config_inventory()
    assert_config_inventory_parity(actual)


@pytest.mark.essential
def test_units_defaults_match_cellpycore():
    expected = {key: getattr(CellpyUnits(), key) for key in CellpyUnits().keys()}
    actual = UnitsConfig().model_dump()
    assert actual == expected


@pytest.mark.essential
def test_config_override_fixture(isolated_config):
    assert isolated_config.reader.cycle_mode is None  # from the defaults profile (#1248)
    with override(reader={"cycle_mode": "cathode"}):
        from cellpy.config import reader

        assert reader.cycle_mode == "cathode"
    assert isolated_config.reader.cycle_mode is None


def test_config_override_nested_stack():
    with override(reader={"cycle_mode": "cathode"}):
        from cellpy.config import reader as reader_outer

        assert reader_outer.cycle_mode == "cathode"
        with override(reader={"cycle_mode": "lithium"}):
            from cellpy.config import reader as reader_inner

            assert reader_inner.cycle_mode == "lithium"
        assert reader_outer.cycle_mode == "cathode"


@pytest.mark.essential
def test_config_override_is_thread_isolated():
    """Concurrent override() blocks must not cross-talk (#850)."""

    import time
    from concurrent.futures import ThreadPoolExecutor

    from cellpy import config

    def worker(mode: str) -> tuple[str, str]:
        with config.override(reader={"cycle_mode": mode}):
            time.sleep(0.05)
            return mode, config.get_config().reader.cycle_mode

    with ThreadPoolExecutor(max_workers=2) as ex:
        results = list(ex.map(worker, ["anode", "cathode"]))

    assert sorted(results) == [("anode", "anode"), ("cathode", "cathode")]


def test_loader_user_file_overrides_default(tmp_path, monkeypatch):
    user_file = tmp_path / "cellpy.toml"
    write_toml(user_file, {"reader": {"cycle_mode": "cathode"}})
    result = load_config(
        options=LoadOptions(user_config_file=user_file, cwd=tmp_path, skip_env=True)
    )
    assert result.config.reader.cycle_mode == "cathode"
    assert result.provenance.get("reader.cycle_mode") == SourceLayer.USER_FILE


def test_loader_project_file_overrides_user(tmp_path):
    user_file = tmp_path / "user.toml"
    project_file = tmp_path / "project.toml"
    write_toml(user_file, {"reader": {"cycle_mode": "cathode"}})
    write_toml(project_file, {"reader": {"cycle_mode": "lithium"}})
    result = load_config(
        options=LoadOptions(
            user_config_file=user_file,
            project_config_file=project_file,
            cwd=tmp_path,
            skip_env=True,
        )
    )
    assert result.config.reader.cycle_mode == "lithium"
    assert result.provenance.get("reader.cycle_mode") == SourceLayer.PROJECT_FILE


def test_loader_env_overrides_file(tmp_path, monkeypatch):
    user_file = tmp_path / "cellpy.toml"
    write_toml(user_file, {"reader": {"cycle_mode": "cathode"}})
    monkeypatch.setenv("CELLPY_READER__CYCLE_MODE", "lithium")
    result = load_config(
        options=LoadOptions(
            user_config_file=user_file,
            cwd=tmp_path,
            env_file=tmp_path / "missing.env",
            skip_env=False,
        )
    )
    assert result.config.reader.cycle_mode == "lithium"
    assert result.provenance.get("reader.cycle_mode") == SourceLayer.ENV


def test_sources_reports_layers(tmp_path, monkeypatch):
    user_file = tmp_path / "cellpy.toml"
    write_toml(user_file, {"batch": {"backend": "bokeh"}})
    monkeypatch.setenv("CELLPY_READER__CYCLE_MODE", "cathode")
    set_load_options(
        LoadOptions(
            user_config_file=user_file,
            cwd=tmp_path,
            env_file=tmp_path / "x.env",
            skip_env=False,
        )
    )
    reload()
    provenance = sources()
    assert provenance.get("reader.cycle_mode") == SourceLayer.ENV.value
    assert provenance.get("batch.backend") == SourceLayer.USER_FILE.value
    assert provenance.get("paths.outdatadir") == SourceLayer.DEFAULT.value


@pytest.mark.essential
def test_secrets_read_legacy_env(monkeypatch):
    monkeypatch.setenv("CELLPY_PASSWORD", "secret-pass")
    monkeypatch.setenv("CELLPY_USER", "alice")
    result = load_config(options=LoadOptions(skip_files=True, skip_env=False))
    # password is a SecretStr as of #565 — the value only comes out on request
    assert result.config.secrets.get_password() == "secret-pass"
    assert "secret-pass" not in repr(result.config.secrets)
    assert result.config.secrets.user == "alice"


def test_toml_roundtrip_smoke(tmp_path):
    path = tmp_path / "cellpy.toml"
    write_toml(path, {"reader": {"cycle_mode": "cathode", "auto_dirs": False}})
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["reader"]["cycle_mode"] == "cathode"
    assert data["reader"]["auto_dirs"] is False


LEGACY_YAML = """
Reader:
  cycle_mode: cathode
"""


def _legacy_file(tmp_path: Path) -> Path:
    path = tmp_path / ".cellpy_prms_tester.conf"
    path.write_text(LEGACY_YAML, encoding="utf-8")
    return path


@pytest.mark.essential
def test_active_config_file_prefers_toml(tmp_path):
    user_file = tmp_path / "cellpy.toml"
    write_toml(user_file, {"reader": {"cycle_mode": "lithium"}})
    active = active_config_file(
        LoadOptions(
            user_config_file=user_file,
            legacy_yaml_file=tmp_path / "nothing-here.conf",
        )
    )
    assert active.kind == "toml"
    assert active.path == user_file
    assert active.shadowed_legacy is None


@pytest.mark.essential
def test_active_config_file_falls_back_to_legacy(tmp_path):
    legacy = _legacy_file(tmp_path)
    active = active_config_file(
        LoadOptions(
            user_config_file=tmp_path / "cellpy.toml",
            legacy_yaml_file=legacy,
        )
    )
    assert active.kind == "legacy"
    assert active.path == legacy
    assert active.shadowed_legacy is None


@pytest.mark.essential
def test_active_config_file_flags_shadowed_legacy(tmp_path):
    """A migrated user keeps the old .conf; it must be named as ignored (#851)."""

    user_file = tmp_path / "cellpy.toml"
    write_toml(user_file, {"reader": {"cycle_mode": "lithium"}})
    legacy = _legacy_file(tmp_path)
    active = active_config_file(LoadOptions(user_config_file=user_file, legacy_yaml_file=legacy))
    assert active.kind == "toml"
    assert active.path == user_file
    assert active.shadowed_legacy == legacy


def test_active_config_file_without_any_file(tmp_path):
    active = active_config_file(
        LoadOptions(
            user_config_file=tmp_path / "cellpy.toml",
            legacy_yaml_file=tmp_path / "nothing-here.conf",
        )
    )
    assert active.kind == "none"
    assert active.path is None
    assert active.project_path is None


@pytest.mark.essential
def test_active_config_file_reports_project_toml(tmp_path):
    """Project cellpy.toml is named alongside the user file (#853)."""

    user = tmp_path / "user" / "cellpy.toml"
    user.parent.mkdir()
    write_toml(user, {"reader": {"cycle_mode": "anode"}})
    project = tmp_path / "proj" / "cellpy.toml"
    project.parent.mkdir()
    write_toml(project, {"reader": {"cycle_mode": "cathode"}})
    active = active_config_file(
        LoadOptions(user_config_file=user, project_config_file=project, cwd=tmp_path)
    )
    assert active.path == user
    assert active.project_path == project


def test_active_config_file_no_project_when_absent(tmp_path):
    user = tmp_path / "cellpy.toml"
    write_toml(user, {"reader": {"cycle_mode": "anode"}})
    active = active_config_file(
        LoadOptions(
            user_config_file=user,
            project_config_file=tmp_path / "missing.toml",
            cwd=tmp_path,
        )
    )
    assert active.path == user
    assert active.project_path is None


def test_active_config_file_skips_duplicate_project_path(tmp_path):
    """Do not report the same path twice when user == project (#853)."""

    user = tmp_path / "cellpy.toml"
    write_toml(user, {"reader": {"cycle_mode": "anode"}})
    active = active_config_file(
        LoadOptions(user_config_file=user, project_config_file=user, cwd=tmp_path)
    )
    assert active.path == user
    assert active.project_path is None


def test_active_config_file_agrees_with_load_config(tmp_path):
    """Guard against the helper and the loader drifting apart again (#851)."""

    user_file = tmp_path / "cellpy.toml"
    write_toml(user_file, {"reader": {"cycle_mode": "lithium"}})
    legacy = _legacy_file(tmp_path)
    options = LoadOptions(
        user_config_file=user_file,
        legacy_yaml_file=legacy,
        cwd=tmp_path,
        skip_env=True,
    )
    assert active_config_file(options).path == user_file
    # ``lithium`` lives only in the TOML, ``cathode`` only in the legacy YAML.
    assert load_config(options=options).config.reader.cycle_mode == "lithium"


def test_legacy_config_logs_one_warning(tmp_path, caplog):
    """A legacy .conf still loads, with one migrate hint per process (#1372)."""
    import logging

    legacy = _legacy_file(tmp_path)
    options = LoadOptions(
        user_config_file=tmp_path / "cellpy.toml",
        legacy_yaml_file=legacy,
        cwd=tmp_path,
        skip_env=True,
    )
    with caplog.at_level(logging.WARNING, logger="cellpy.config.loader"):
        assert load_config(options=options).config.reader.cycle_mode == "cathode"
        load_config(options=options)
    hints = [r for r in caplog.records if "cellpy setup migrate" in r.getMessage()]
    assert len(hints) == 1
    assert str(legacy) in hints[0].getMessage()


def test_yaml_to_toml_converter_minimal():
    yaml_text = """
Paths:
  outdatadir: /tmp/out
Reader:
  cycle_mode: cathode
CellInfo:
  comment: hello
Materials:
  default_material: graphite
"""
    data = convert_yaml_to_toml_dict(yaml_text)
    assert data["paths"]["outdatadir"] == "/tmp/out"
    assert data["reader"]["cycle_mode"] == "cathode"
    assert data["defaults"]["cell_info"]["comment"] == "hello"
    assert data["defaults"]["materials"]["default_material"] == "graphite"


@pytest.mark.essential
def test_default_tester_without_config_files():
    """cellpy can be used as a library, with no user config file (#165)."""
    from cellpy.readers.cellreader import CellpyCell

    reload(options=LoadOptions(skip_files=True, skip_env=True))

    assert CellpyCell().tester == "arbin_res"


def test_default_tester_when_config_file_does_not_name_one(tmp_path):
    from cellpy.readers.cellreader import CellpyCell

    config_file = tmp_path / "config.toml"
    config_file.write_text('[paths]\nrawdatadir = "raw"\n')
    reload(options=LoadOptions(user_config_file=config_file, skip_env=True))

    assert CellpyCell().tester == "arbin_res"


def test_unknown_instrument_error_names_the_instrument():
    from cellpy.readers.cellreader import CellpyCell

    with pytest.raises(ValueError, match="unknown instrument: 'no_such_tester'"):
        CellpyCell(tester="no_such_tester")
