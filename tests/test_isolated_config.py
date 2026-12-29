"""The test run must not read the settings of the user who starts it (#242)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests import _isolated_config

REPO_ROOT = Path(__file__).resolve().parents[1]

SHOW_SETTINGS = """
import json
from tests import _isolated_config
from cellpy import config
print(json.dumps({
    "raw_extension": config.file_names.raw_extension,
    "sep": config.reader.sep,
    "host": config.secrets.host,
    "test_home": str(_isolated_config.TEST_HOME),
}))
"""


@pytest.fixture
def user_environment(tmp_path) -> dict[str, str]:
    """Environment of a user with a config file, an env file and CELLPY_* variables."""
    home = tmp_path / "home"
    local_app_data = home / "AppData" / "Local"
    environment = os.environ | {
        "HOME": str(home),
        "USERPROFILE": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "WIN_PD_OVERRIDE_LOCAL_APPDATA": str(local_app_data),
        "CELLPY_READER__SEP": "|",
    }
    environment.pop(_isolated_config.CONFIG_VARIABLE, None)

    config_folders = [
        home / ".config" / "cellpy",  # Linux
        home / "Library" / "Application Support" / "cellpy",  # macOS
        local_app_data / "cellpy" / "cellpy",  # Windows
    ]
    for folder in config_folders:
        folder.mkdir(parents=True)
        (folder / "cellpy.toml").write_text('[file_names]\nraw_extension = "users_own"\n', encoding="utf-8")
    (home / ".cellpy_prms_me.conf").write_text("---\nFileNames:\n  raw_extension: users_old\n...\n", encoding="utf-8")
    (home / ".env_cellpy").write_text("CELLPY_HOST=users.host\n", encoding="utf-8")
    return environment


def _run(code: str, environment: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT, env=environment, capture_output=True, text=True)


def _settings(environment: dict[str, str]) -> dict[str, str]:
    completed = _run(SHOW_SETTINGS, environment)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.splitlines()[-1])


@pytest.mark.essential
def test_users_settings_are_not_read(user_environment):
    not_isolated = SHOW_SETTINGS.replace("from tests import _isolated_config", "").replace(
        "_isolated_config.TEST_HOME", "None"
    )
    completed = _run(not_isolated, user_environment)
    assert json.loads(completed.stdout.splitlines()[-1])["raw_extension"] == "users_own"

    settings = _settings(user_environment)

    assert settings["raw_extension"] == "res"
    assert settings["sep"] == ";"
    assert settings["host"] is None
    assert not Path(settings["test_home"]).exists()  # deleted when the process ended


def test_this_test_run_is_isolated():
    assert Path.home() == _isolated_config.TEST_HOME


@pytest.mark.parametrize(
    "file_name, content",
    [
        ("chosen.toml", '[file_names]\nraw_extension = "chosen"\n'),
        ("chosen.conf", "---\nFileNames:\n  raw_extension: chosen\n...\n"),
    ],
)
def test_run_with_a_chosen_config_file(user_environment, tmp_path, file_name, content):
    config_file = tmp_path / file_name
    config_file.write_text(content, encoding="utf-8")
    user_environment[_isolated_config.CONFIG_VARIABLE] = str(config_file)

    assert _settings(user_environment)["raw_extension"] == "chosen"


@pytest.mark.parametrize("file_name", ["missing.toml", "settings.yaml"])
def test_bad_chosen_config_file_stops_the_run(user_environment, tmp_path, file_name):
    (tmp_path / "settings.yaml").write_text("", encoding="utf-8")
    user_environment[_isolated_config.CONFIG_VARIABLE] = str(tmp_path / file_name)

    completed = _run(SHOW_SETTINGS, user_environment)

    assert completed.returncode != 0
    assert _isolated_config.CONFIG_VARIABLE in completed.stderr
