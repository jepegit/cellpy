import contextlib
import logging
import os
import tempfile

import pytest
from typer.testing import CliRunner

import cellpy
from cellpy import config, cli, prmreader
from cellpy import prms, log

NUMBER_OF_DIRS = 11

log.setup_logging(default_level="DEBUG", testing=True)


@pytest.fixture(autouse=True)
def _plain_help_output(monkeypatch):
    """Render help without ANSI colour, so substring assertions mean something.

    Typer formats help through rich. When colour is on, ``--help`` comes back
    as ``\\x1b[1;36m-\\x1b[0m\\x1b[1;36m-help\\x1b[0m`` and a plain
    ``"--help" in result.output`` fails — which it did on CI while passing
    locally, because rich decides by terminal detection. Pinning it here makes
    these tests independent of where they run; it is also what a user piping
    the output to a file gets.
    """
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")


@contextlib.contextmanager
def isolated_filesystem():
    """Run the block in a scratch working directory.

    ``typer.testing.CliRunner`` does not subclass Click's, so it has no
    ``isolated_filesystem()``. These tests need a throwaway cwd — ``cellpy
    setup`` writes into it — and that is all this provides.

    Note what it does **not** provide: a throwaway *user* directory. ``cellpy
    setup`` writes ``cellpy.toml`` (and ``.env_cellpy``) into the user config
    location, not the cwd, so a test that asserts on setup's output also needs
    ``isolated_user_dir``.
    """
    previous = os.getcwd()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.chdir(tmp)
        try:
            yield tmp
        finally:
            os.chdir(previous)


@pytest.fixture
def isolated_user_dir(tmp_path, monkeypatch, config_guard):
    """Point ``cellpy setup`` at a throwaway user directory.

    Without this, setup finds (or does not find) the *developer's* real config
    and behaves differently: with one present it writes toml + env, with none
    it also resets the paths and reports ten directories it would create. A
    test counting those lines therefore passes on one machine and fails on the
    next — which is how ``test_cli_setup`` came to pass locally and fail on CI
    (#891).
    """
    config_guard("paths")
    monkeypatch.setattr(prmreader, "get_user_dir", lambda: tmp_path)
    monkeypatch.setattr(config.paths, "env_file", tmp_path / ".env_cellpy")
    return tmp_path


def test_get_user_name():
    u = prmreader.get_user_name()
    print(f"\ncurrent username: {u}")


def test_get_user_dir_and_dst():
    user_dir, dst_file = prmreader.get_user_dir_and_dst("filename.conf")
    print(f"\nuserdir: {user_dir}")


def test_create_custom_init_filename():
    u = prmreader.create_custom_init_filename()
    print(f"\ncustom config-file-name: {u}")


def test_get_package_prm_dir():
    u = cli.get_package_prm_dir()
    print(f"\npackage directory: {u}")


def test_info_version():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info", "--version"])
    print(result.output)
    assert result.exit_code == 0
    assert f"cellpy {cellpy.__version__}" in result.output


def test_info_configloc():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info", "--configloc"])
    print()
    print(result.output)
    assert result.exit_code == 0
    # Format-agnostic: the reported file may be cellpy.toml or a legacy .conf,
    # depending on what the machine running the tests has (#851).
    assert "config" in result.output


def _fake_active_config_file(monkeypatch, active):
    from cellpy.config import loader

    monkeypatch.setattr(loader, "active_config_file", lambda *a, **kw: active)


@pytest.mark.essential
def test_info_configloc_reports_the_toml(monkeypatch, tmp_path):
    from cellpy.config.loader import ActiveConfigFile

    toml_file = tmp_path / "cellpy.toml"
    toml_file.write_text("", encoding="utf-8")
    _fake_active_config_file(monkeypatch, ActiveConfigFile(path=toml_file, kind="toml"))
    result = CliRunner().invoke(cli.cli, ["info", "--configloc"])
    assert result.exit_code == 0
    assert str(toml_file) in result.output
    assert "is ignored" not in result.output


@pytest.mark.essential
def test_info_configloc_flags_shadowed_legacy_file(monkeypatch, tmp_path):
    """After migration, `cellpy info` must not name the dead .conf (#851)."""
    from cellpy.config.loader import ActiveConfigFile

    toml_file = tmp_path / "cellpy.toml"
    toml_file.write_text("", encoding="utf-8")
    legacy = tmp_path / ".cellpy_prms_tester.conf"
    legacy.write_text("", encoding="utf-8")
    _fake_active_config_file(
        monkeypatch,
        ActiveConfigFile(path=toml_file, kind="toml", shadowed_legacy=legacy),
    )
    result = CliRunner().invoke(cli.cli, ["info", "--configloc"])
    assert result.exit_code == 0
    assert str(toml_file) in result.output
    assert str(legacy) in result.output
    assert "ignored" in result.output
    assert "cellpy.toml wins" in result.output


@pytest.mark.essential
def test_info_configloc_reports_project_toml(monkeypatch, tmp_path):
    """Project cellpy.toml is disclosed by --configloc (#853)."""
    from cellpy.config.loader import ActiveConfigFile

    user = tmp_path / "user.toml"
    user.write_text("", encoding="utf-8")
    project = tmp_path / "proj" / "cellpy.toml"
    project.parent.mkdir()
    project.write_text("", encoding="utf-8")
    _fake_active_config_file(
        monkeypatch,
        ActiveConfigFile(path=user, kind="toml", project_path=project),
    )
    result = CliRunner().invoke(cli.cli, ["info", "--configloc"])
    assert result.exit_code == 0
    assert str(user) in result.output
    assert str(project) in result.output
    assert "takes precedence" in result.output


def test_info_no_option():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info"])
    print()
    print(result.output)
    assert result.exit_code == 0


def test_info_help():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info", "--help"])
    print()
    print(result.output)
    assert result.exit_code == 0
    assert "--help" in result.output


def test_info_params():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info", "--params"])
    print("\n", result.output)
    assert result.exit_code == 0
    assert "cellpydatadir" in result.output


def test_info_check():
    """The exit code must agree with the verdict (#891).

    Not `exit_code == 0`: whether every check passes depends on the machine -
    and on earlier tests, since some fixtures point `config.paths` at
    directories that do not exist and never restore it. What must always hold
    is that a reported failure is also reported to the shell.
    """
    import re

    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info", "--check"])
    print("\n", result.output)

    verdict = re.search(r"(\d+) of (\d+) checks passed", result.output)
    assert verdict, result.output
    passed, total = int(verdict.group(1)), int(verdict.group(2))
    assert result.exit_code == (0 if passed == total else 1)


@pytest.mark.slowtest
def test_pull_tests(tmp_path):
    runner = CliRunner()
    opts = list()
    opts.append("pull")
    opts.append("--tests")
    opts.append("--directory")
    opts.append(tmp_path)
    opts.append("--password")
    opts.append("env")
    result = runner.invoke(cli.cli, opts)
    print("\n", result.output)

    if result.exception:
        print(result.exception)
        assert result.exception.status == 403
    else:
        assert result.exit_code == 0


@pytest.mark.slowtest
def test_pull_examples(tmp_path):

    runner = CliRunner()
    opts = list()
    opts.append("pull")
    opts.append("--examples")
    opts.append("--directory")
    opts.append(tmp_path)
    opts.append("--password")
    opts.append("env")
    result = runner.invoke(cli.cli, ["pull", "--examples"])
    print("\n", result.output)

    if result.exception:
        print(result.exception)
        assert result.exception.status == 403
    else:
        assert result.exit_code == 0


@pytest.mark.slowtest
def test_pull_clone():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["pull", "--clone"])
    print("\n", result.output)
    assert result.exit_code == 0


@pytest.mark.slowtest
def test_pull_custom_dir():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["pull", "--clone", "--directory", "MyDir"])
    print("\n", result.output)
    assert result.exit_code == 0


@pytest.mark.slowtest
def test_pull_help():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["pull", "--help"])
    print("\n", result.output)
    assert result.exit_code == 0


def test_run_help():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run", "--help"])
    print("\n", result.output)
    assert result.exit_code == 0


def test_run_empty():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run"])
    print("\n", result.output)
    assert result.exit_code != 0


def test_run():
    """A NAME with no mode is a usage error, not a successful no-op (#891).

    This used to print the flags back plus "sorry, I am not allowed to run
    this on my own" and exit 0, so `cellpy run mybatch && echo ok` reported
    success having done nothing.
    """
    name = "20190210_cell001_cc_01.h5"
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run", name])
    print("\n", result.output)
    assert result.exit_code == 2


def test_run_debug():
    """--debug does not turn the missing mode into something runnable (#891)."""
    name = "20190210_cell001_cc_01.h5"
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run", "--debug", name])
    print("\n", result.output)
    assert result.exit_code == 2


def test_run_journal():
    name = "20190210_cell001_cc_01.h5"
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run", "--journal", name])
    print("\n", result.output)
    assert result.exit_code == 0


def test_run_journal_silent():
    name = "20190210_cell001_cc_01.h5"
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run", "--journal", "--silent", name])
    print("\n", result.output)
    assert result.exit_code == 0


def test_run_journal_debug():
    name = "20190210_cell001_cc_01.h5"
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["run", "--journal", "--debug", name])
    print("\n", result.output)
    assert result.exit_code == 0


def test_cli_help():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["--help"])
    print("\n", result.output)
    assert result.exit_code == 0


def test_cli_setup_help():
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["setup", "--help"])
    print("\n", result.output)
    assert result.exit_code == 0


@pytest.mark.essential
def test_cli_setup(isolated_user_dir):
    runner = CliRunner()
    with isolated_filesystem():
        result = runner.invoke(cli.cli, ["setup", "--dry-run"])
        print(result.output)
        assert result.exit_code == 0
        # one line per file it would write (toml, env) and no claim
        # that anything was written (#891, #960)
        assert result.output.count("dry-run: would write") == 2
        assert "written" not in result.output
        assert "cellpy.toml" in result.output
        assert ".cellpy_prms_" not in result.output


def test_cli_setup_interactive(isolated_user_dir):
    runner = CliRunner()

    with isolated_filesystem():
        result = runner.invoke(
            cli.cli, ["setup", "-i", "--dry-run"], input=NUMBER_OF_DIRS * "\n"
        )
        print(result.output)
        assert result.exit_code == 0


def test_cli_setup_custom_dir(isolated_user_dir):
    runner = CliRunner()

    with isolated_filesystem():
        result = runner.invoke(
            cli.cli,
            ["setup", "-i", "--dry-run", "-d", "just_a_dir"],
            input=NUMBER_OF_DIRS * "\n",
        )
        print(result.output)
        assert result.exit_code == 0


@pytest.mark.essential
def test_cli_setup_creates_dirs_and_files(isolated_user_dir):
    import tomllib

    runner = CliRunner()
    test_user = "inventory_user"
    # was assigning config.paths.env_file directly and never putting it back,
    # so the tmp path leaked into every later test in the process
    tmp_path = isolated_user_dir

    result = runner.invoke(
        cli.cli,
        ["setup", "--test_user", test_user, "--silent"],
    )
    print(result.output)
    assert result.exit_code == 0

    cellpy_data = tmp_path / "cellpy_data"
    expected_dirs = [
        "out",
        "raw",
        "cellpyfiles",
        "logs",
        "examples",
        "db",
        "notebooks",
        "batchfiles",
        "templates",
        "instruments",
    ]
    for name in expected_dirs:
        assert (cellpy_data / name).is_dir(), f"missing {name}"

    conf_name = prmreader.create_custom_init_filename(test_user)
    conf_path = tmp_path / conf_name
    assert not conf_path.is_file(), "setup must not write a legacy .conf (#960)"

    toml_path = tmp_path / "cellpy.toml"
    assert toml_path.is_file()
    data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    assert "paths" in data

    env_path = tmp_path / ".env_cellpy"
    assert env_path.is_file()
    assert "CELLPY_PASSWORD" in env_path.read_text(encoding="utf-8")


def test_cli_setup_silent_root_dir_needs_no_terminal(isolated_user_dir):
    """--silent --root-dir used to switch to interactive mode and abort (#1397)."""
    runner = CliRunner()
    root = isolated_user_dir / "my_root"
    result = runner.invoke(
        cli.cli,
        ["setup", "--test_user", "root_user", "--silent", "--root-dir", str(root)],
    )
    print(result.output)
    assert result.exit_code == 0
    assert "interactive" not in result.output
    assert (root / "cellpy_data" / "raw").is_dir()


@pytest.mark.essential
def test_cli_setup_rerun_creates_missing_raw(isolated_user_dir):
    """A later ``cellpy setup`` used to skip mkdir when toml already existed (#1037)."""
    runner = CliRunner()
    test_user = "rerun_raw_user"
    tmp_path = isolated_user_dir

    first = runner.invoke(
        cli.cli, ["setup", "--test_user", test_user, "--silent"]
    )
    assert first.exit_code == 0

    raw = tmp_path / "cellpy_data" / "raw"
    assert raw.is_dir()
    raw.rmdir()
    assert not raw.exists()

    second = runner.invoke(
        cli.cli, ["setup", "--test_user", test_user, "--silent"]
    )
    assert second.exit_code == 0
    assert raw.is_dir(), "re-run setup must create a missing configured raw/"


@pytest.mark.essential
def test_cli_setup_does_not_mkdir_remote_raw(isolated_user_dir):
    """Remote rawdatadir must stay a no-op, not become ~/sftp:/… (#1037)."""
    from cellpy.internals.otherpath import OtherPath

    tmp_path = isolated_user_dir
    (tmp_path / "cellpy.toml").write_text("[paths]\n", encoding="utf-8")
    remote = "sftp://example.invalid/data/raw"
    config.paths.rawdatadir = remote

    result = CliRunner().invoke(
        cli.cli, ["setup", "--test_user", "remote_raw_user", "--silent"]
    )
    assert result.exit_code == 0
    assert OtherPath(config.paths.rawdatadir).is_external
    junk = [p for p in tmp_path.rglob("*") if "sftp:" in p.as_posix()]
    assert junk == [], f"setup mkdir'd a remote URI locally: {junk}"


@pytest.mark.essential
def test_cli_setup_interactive_existing_config_uses_instrumentdir(
    isolated_user_dir,
):
    """Non-reset ``-i`` read ``instrumentsdir`` and crashed (#1037)."""
    tmp_path = isolated_user_dir
    (tmp_path / "cellpy.toml").write_text("[paths]\n", encoding="utf-8")

    result = CliRunner().invoke(
        cli.cli,
        ["setup", "-i", "--dry-run", "--test_user", "typo_user"],
        input=NUMBER_OF_DIRS * "\n",
    )
    assert result.exit_code == 0, result.exception


@pytest.mark.slowtest
def test_cli_new_list():
    logging.debug("\nSTARTING TEST")
    runner = CliRunner()

    with isolated_filesystem():
        result = runner.invoke(cli.cli, ["new", "--list"])
    assert "https://github.com/jepegit/cellpy_cookie_standard.git" in result.output


@pytest.mark.slowtest
def test_cli_new(tmp_path):
    # This breaks sometimes... not sure why
    logging.debug("\nSTARTING TEST")
    runner = CliRunner()
    notebookdir = tmp_path / "NOTEBOOKS"
    notebookdir.mkdir(parents=True, exist_ok=True)
    config.paths.notebookdir = notebookdir

    interactive_prms = ["1", "another_project", "yes"]
    with isolated_filesystem():
        result = runner.invoke(cli.cli, ["new"], "\n".join(interactive_prms))
    assert "[another_project]:" in result.output
    output_paths = str(list(notebookdir.glob("**/*.ipynb")))
    assert "NOTEBOOKS/another_project" in output_paths
    assert "_life.ipynb" in output_paths


@pytest.mark.slowtest
def test_cli_new_with_dir_as_input(tmp_path):
    # This breaks sometimes... not sure why
    logging.debug("\nSTARTING TEST")
    runner = CliRunner()
    notebookdir = tmp_path / "CUSTOM_NOTEBOOK_DIR"
    notebookdir.mkdir(parents=True, exist_ok=True)

    interactive_prms = ["1", "another_project", "yes"]
    with isolated_filesystem():
        result = runner.invoke(
            cli.cli, ["new", "-d", str(notebookdir)], "\n".join(interactive_prms)
        )
    assert "[another_project]:" in result.output
    output_paths = str(list(notebookdir.glob("**/*.ipynb")))
    assert "CUSTOM_NOTEBOOK_DIR/another_project" in output_paths
    assert "_life.ipynb" in output_paths


@pytest.mark.essential
def test_convert_cli_v4_to_v8(tmp_path):
    """cellpy convert upgrades a v4 fixture to v8 on disk.

    No `--to` here on purpose: the `.h5` destination is what selects the
    legacy HDF5 writer (#569). The default target is v9 — see
    test_convert_cli_v4_to_v9.
    """
    from pathlib import Path

    import pandas as pd

    from cellpy.readers.cellpy_file import load as cellpy_file_load

    source = (
        Path(__file__).resolve().parents[1]
        / "testdata"
        / "hdf5"
        / "20160805_test001_45_cc_v4.h5"
    )
    if not source.is_file():
        pytest.skip(f"missing legacy fixture: {source}")

    out = tmp_path / "converted_v8.h5"
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["convert", str(source), str(out)])
    assert result.exit_code == 0, result.output
    assert out.is_file()

    loaded = cellpy_file_load(out, accept_old=True)
    assert loaded.file_version == 8
    assert loaded.data.raw.shape[0] > 0
    with pd.HDFStore(out) as store:
        assert "/CellpyData/raw" in store.keys()
        assert "/CellpyData/summary" in store.keys()


def test_convert_cli_v4_to_v9_by_default(tmp_path):
    """With no destination, `cellpy convert` now produces v9 (#569).

    v9 is the zip-of-parquet format CellpyCell.save writes; converting to the
    format cellpy actually saves is the point of the command.
    """
    import zipfile
    from pathlib import Path
    import shutil

    from cellpy import cellreader

    source = (
        Path(__file__).resolve().parents[1]
        / "testdata"
        / "hdf5"
        / "20160805_test001_45_cc_v4.h5"
    )
    if not source.is_file():
        pytest.skip(f"missing legacy fixture: {source}")

    work = tmp_path / source.name
    shutil.copy(source, work)

    runner = CliRunner()
    result = runner.invoke(cli.cli, ["convert", str(work)])
    assert result.exit_code == 0, result.output

    out = work.with_name(f"{work.stem}_v9.cellpy")
    assert out.is_file(), result.output
    assert zipfile.is_zipfile(out)

    reloaded = cellreader.CellpyCell().load(out)
    assert reloaded.data.raw.shape[0] > 0


def test_convert_cli_rejects_an_unknown_target(tmp_path):
    from pathlib import Path

    source = (
        Path(__file__).resolve().parents[1]
        / "testdata"
        / "hdf5"
        / "20160805_test001_45_cc_v4.h5"
    )
    if not source.is_file():
        pytest.skip(f"missing legacy fixture: {source}")

    runner = CliRunner()
    result = runner.invoke(cli.cli, ["convert", str(source), "--to", "v10"])
    assert result.exit_code == 2
    assert "unknown conversion target" in result.output


@pytest.mark.slowtest
def test_cli_new_different_and_missing_default(tmp_path):
    logging.debug("\nSTARTING TEST")
    runner = CliRunner()
    config.batch.template = "missing_template"
    with isolated_filesystem():
        result = runner.invoke(
            cli.cli,
            ["new"],
        )
    assert "This template does not exist" in result.output


def test_setup_writes_toml_twin(tmp_path):
    """The setup TOML is generated from the config models (#454, #960).

    The helper is exercised directly: the full ``cellpy setup`` flow is
    interactive when a custom root dir is given, which a CliRunner cannot
    answer.
    """
    import tomllib

    from cellpy.config.models import CellpyConfig

    dst_file = tmp_path / ".cellpy_prms_tester.conf"
    cli._write_toml_config_file(dst_file, dry_run=False, test_user="tester")

    toml_file = tmp_path / "cellpy.toml"
    assert toml_file.is_file()
    data = tomllib.loads(toml_file.read_text(encoding="utf-8"))
    assert set(data).issubset(set(CellpyConfig.model_fields))
    assert "secrets" not in data
    assert "paths" in data

    # dry-run must not touch the file
    toml_file.unlink()
    cli._write_toml_config_file(dst_file, dry_run=True, test_user="tester")
    assert not toml_file.is_file()

    # the subcommand is registered on the setup group
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["setup", "--help"])
    assert result.exit_code == 0
    assert "migrate" in result.output


def test_setup_migrate_converts_legacy_conf(tmp_path):
    """`cellpy setup migrate` converts the legacy YAML conf to TOML (#454)."""
    import pathlib
    import tomllib

    import cellpy.parameters

    runner = CliRunner()
    src = pathlib.Path(cellpy.parameters.__file__).parent / ".cellpy_prms_default.conf"
    assert src.is_file(), f"packaged default conf missing: {src}"
    dst = tmp_path / "cellpy.toml"
    result = runner.invoke(
        cli.cli, ["setup", "migrate", "--src", str(src), "--dst", str(dst)]
    )
    print("\n", result.output)
    assert result.exit_code == 0
    assert dst.is_file()
    data = tomllib.loads(dst.read_text(encoding="utf-8"))
    assert "paths" in data

    # second run refuses to overwrite without --force
    result2 = runner.invoke(
        cli.cli, ["setup", "migrate", "--src", str(src), "--dst", str(dst)]
    )
    assert result2.exit_code == 0
    assert "already exists" in result2.output


def test_info_config_with_provenance():
    """`cellpy info --config` prints resolved values with provenance (#454)."""
    runner = CliRunner()
    result = runner.invoke(cli.cli, ["info", "--config"])
    print("\n", result.output)
    assert result.exit_code == 0
    assert "[paths]" in result.output
    assert "#" in result.output
    assert "[secrets]" not in result.output
