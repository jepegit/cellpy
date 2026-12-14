"""``cellpy serve`` finds Jupyter and reports when it cannot (#660)."""

from __future__ import annotations

import subprocess
import sys

import pytest

import cellpy.config as config
from cellpy import cli_api


@pytest.fixture(autouse=True)
def keep_cwd(monkeypatch):
    """start_jupyter changes directory; put it back for the tests that follow."""
    import os

    monkeypatch.chdir(os.getcwd())


@pytest.fixture
def no_jupyter_on_path(monkeypatch):
    import importlib.util
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: None)
    real_find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name, *a, **k: None if name == "jupyter_core" else real_find_spec(name, *a, **k),
    )


@pytest.fixture
def runs(monkeypatch):
    calls = []

    def fake_run(command, check):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


def test_the_configured_executable_is_used(tmp_path, monkeypatch, runs):
    jupyter = tmp_path / "jupyter.exe"
    jupyter.write_text("")
    monkeypatch.setattr(config.reader, "jupyter_executable", str(jupyter))
    assert cli_api._serve("lab") is True
    assert runs == [[str(jupyter), "lab"]]


def test_the_option_wins_over_the_config(tmp_path, monkeypatch, runs):
    jupyter = tmp_path / "my-jupyter"
    jupyter.write_text("")
    monkeypatch.setattr(config.reader, "jupyter_executable", "not-this-one")
    cli_api._serve("notebook", executable=str(jupyter))
    assert runs == [[str(jupyter), "notebook"]]


def test_falls_back_to_python_m_jupyter(monkeypatch, runs):
    import importlib.util
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a, **k: object())
    monkeypatch.setattr(config.reader, "jupyter_executable", "jupyter")
    cli_api._serve("lab")
    assert runs == [[sys.executable, "-m", "jupyter", "lab"]]


def test_missing_jupyter_fails_without_a_traceback(no_jupyter_on_path, monkeypatch, runs, capsys):
    monkeypatch.setattr(config.reader, "jupyter_executable", "jupyter")
    with cli_api._using_echo(print):
        assert cli_api._serve("lab") is False
    assert runs == []
    assert "could not find 'jupyter'" in capsys.readouterr().err


def test_a_file_that_cannot_start_is_reported(tmp_path, monkeypatch, capsys):
    jupyter = tmp_path / "jupyter"
    jupyter.write_text("")

    def fail(command, check):
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(subprocess, "run", fail)
    with cli_api._using_echo(print):
        assert cli_api._serve("lab", executable=str(jupyter)) is False
    assert "could not start" in capsys.readouterr().err


def test_cli_exits_with_1_when_jupyter_is_missing(no_jupyter_on_path, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from cellpy.cli import cli

    monkeypatch.setattr(config.reader, "jupyter_executable", "jupyter")
    result = CliRunner().invoke(cli, ["serve", "--directory", str(tmp_path)])
    assert result.exit_code == 1
    assert result.exception is None or isinstance(result.exception, SystemExit)
