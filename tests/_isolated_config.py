"""Keep the user's own cellpy settings out of the test run (#242).

cellpy reads a user config file (``cellpy.toml``, or an old
``.cellpy_prms_*.conf``), an ``.env_cellpy`` file and ``CELLPY_*`` environment
variables. If the tests see those, they fail on any computer where cellpy is
set up with other values than the packaged defaults.

``isolate()`` gives the test run an empty home folder and removes the
``CELLPY_*`` variables. Environment variables are used, and not patched
functions, so that Python processes started by the tests are covered too.

``tests/conftest.py`` and ``benchmarks/conftest.py`` import this module before
anything from cellpy, because some defaults (e.g. the path to ``.env_cellpy``)
are set when cellpy is imported.

To run the tests with a config file of your choice, name it in
``CELLPY_TEST_CONFIG``::

    CELLPY_TEST_CONFIG=my_settings.toml uv run pytest

Both formats work: a ``.toml`` file, or an old ``.conf`` file.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import platformdirs

CONFIG_VARIABLE = "CELLPY_TEST_CONFIG"

#: Variables that steer the tests themselves. They are not cellpy settings.
KEPT_VARIABLES = ("CELLPY_TEST_", "CELLPY_UPDATE_SNAPSHOTS", "CELLPY_PEC_FIXTURES")

#: The user's own home folder, for tests that look for optional files there.
REAL_HOME = Path.home()


def _tool_folders() -> dict[str, Path]:
    """Folders in the real home that other tools should keep on using."""
    if sys.platform in ("win32", "darwin"):
        matplotlib_folder = REAL_HOME / ".matplotlib"
    else:
        matplotlib_folder = Path(os.environ.get("XDG_CACHE_HOME") or REAL_HOME / ".cache") / "matplotlib"
    return {
        "MPLCONFIGDIR": matplotlib_folder,  # the font cache takes minutes to rebuild
        "DOCKER_CONFIG": REAL_HOME / ".docker",
    }


def _install_config_file(source: Path, home: Path, config_folder: Path) -> None:
    """Copy ``source`` to where cellpy looks for the user's config file."""
    if not source.is_file():
        raise FileNotFoundError(f"{CONFIG_VARIABLE} points to a file that does not exist: {source}")
    if source.suffix == ".toml":
        config_folder.mkdir(parents=True)
        shutil.copyfile(source, config_folder / "cellpy.toml")
    elif source.suffix == ".conf":
        shutil.copyfile(source, home / ".cellpy_prms_test.conf")
    else:
        raise ValueError(f"{CONFIG_VARIABLE} must be a .toml or a .conf file, not {source}")


def _check_config_folder(home: Path, config_folder: Path, config_file: str | None) -> None:
    """Stop if cellpy would still use the real folder for ``cellpy.toml``.

    Only older versions of platformdirs on Windows do that. It is harmless
    when there is no file to read and none to write.
    """
    if config_folder.is_relative_to(home):
        return
    if config_file or (config_folder / "cellpy.toml").exists():
        raise RuntimeError(
            f"The tests would use your own cellpy settings in {config_folder}. Update platformdirs to version 4.16 or newer."
        )


def isolate() -> Path:
    """Point this process, and the ones it starts, at an empty home folder.

    Returns:
        The temporary home folder. It is deleted when the process ends.
    """
    home = Path(tempfile.mkdtemp(prefix="cellpy_test_home_")).resolve()
    atexit.register(shutil.rmtree, home, ignore_errors=True)

    for name, folder in _tool_folders().items():
        os.environ.setdefault(name, str(folder))

    for name in list(os.environ):
        if name.startswith("CELLPY_") and not name.startswith(KEPT_VARIABLES):
            del os.environ[name]

    os.environ["HOME"] = str(home)  # Path.home() on Linux and macOS
    os.environ["USERPROFILE"] = str(home)  # Path.home() on Windows

    # platformdirs finds the folder for cellpy.toml from these, or from HOME.
    os.environ["XDG_CONFIG_HOME"] = str(home / ".config")
    os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = str(home / "AppData" / "Local")

    config_folder = Path(platformdirs.user_config_dir("cellpy"))
    config_file = os.environ.get(CONFIG_VARIABLE)
    _check_config_folder(home, config_folder, config_file)
    if config_file:
        _install_config_file(Path(config_file), home, config_folder)
    return home


TEST_HOME = isolate()
