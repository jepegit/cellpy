"""The cellpy 1 loader shell is deprecated in 2.4 and removed in 2.6 (Stage 6 P4a, #1369)."""

from __future__ import annotations

import importlib
import subprocess
import sys
import textwrap
import warnings

import pytest

from cellpy import _deprecation
from cellpy.readers.instruments import base

SHELL = ("AtomicLoad", "BaseLoader", "AutoLoader", "TxtLoader")
PROCESSORS = ("pre_processors", "post_processors")


@pytest.fixture
def fresh_warnings(monkeypatch):
    """Forget which deprecations already warned in this process."""
    monkeypatch.setattr(_deprecation, "_WARNED_SITES", set())


@pytest.mark.essential
@pytest.mark.parametrize("shell", SHELL)
def test_subclassing_the_shell_outside_cellpy_warns(shell, fresh_warnings):
    with pytest.warns(DeprecationWarning, match=rf"base\.{shell} is deprecated.*removed in 2\.6") as caught:
        type("UserLoader", (getattr(base, shell),), {"__module__": "my_lab.loaders"})
    assert caught[0].filename == __file__


@pytest.mark.essential
def test_a_second_subclass_does_not_warn_again(fresh_warnings):
    with pytest.warns(DeprecationWarning):
        type("First", (base.BaseLoader,), {"__module__": "my_lab.loaders"})
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        type("Second", (base.BaseLoader,), {"__module__": "my_lab.loaders"})


@pytest.mark.essential
def test_subclassing_inside_cellpy_does_not_warn(fresh_warnings):
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        type("Internal", (base.AutoLoader,), {"__module__": "cellpy.readers.instruments.internal"})


@pytest.mark.essential
@pytest.mark.parametrize("module", PROCESSORS)
def test_importing_the_processors_modules_warns(module, fresh_warnings):
    name = f"cellpy.readers.instruments.processors.{module}"
    shim = importlib.import_module(name)
    _deprecation._WARNED_SITES.clear()  # the import above may have warned
    with pytest.warns(DeprecationWarning, match=rf"processors\.{module} is deprecated.*removed in 2\.6"):
        shim = importlib.reload(shim)
    private = importlib.import_module(f"cellpy.readers.instruments._{module}")
    assert set(dir(shim)) == set(dir(private))
    first = next(name for name in dir(private) if not name.startswith("__"))
    assert getattr(shim, first) is getattr(private, first)


@pytest.mark.essential
def test_deprecations_are_registered_for_2_6():
    _deprecation._seed_known_deprecations()
    registry = _deprecation.get_registry()
    names = [f"cellpy.readers.instruments.base.{shell}" for shell in SHELL]
    names += [f"cellpy.readers.instruments.processors.{module}" for module in PROCESSORS]
    for name in names:
        assert registry[name].removal == "2.6", name
        assert registry[name].introduced == "2.4", name


@pytest.mark.essential
def test_built_in_loaders_do_not_trigger_the_warnings():
    """Every built-in loader is ported; importing and setting each one is silent."""
    script = textwrap.dedent(
        """
        import warnings

        warnings.simplefilter("always")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            from cellpy.readers.cellreader import CellpyCell
            from cellpy.readers.data_structures import generate_default_factory

            factory = generate_default_factory()
            for name in factory.builders:
                try:
                    CellpyCell().set_instrument(name)
                except Exception:  # an optional dependency missing here
                    pass
        hits = [str(w.message) for w in caught if "instruments.base." in str(w.message)
                or "instruments.processors." in str(w.message)]
        assert not hits, hits
        """
    )
    subprocess.run([sys.executable, "-c", script], check=True)
