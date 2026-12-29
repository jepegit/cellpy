"""The names that were due in 2.5 are gone (#1440)."""

from __future__ import annotations

import importlib

import pytest


@pytest.mark.essential
@pytest.mark.parametrize("module", ["cellpy.utils.ica", "cellpy.utils.collectors"])
def test_removed_modules(module):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(module)


@pytest.mark.essential
@pytest.mark.parametrize(
    "module, name",
    [
        ("cellpy.collect", "IcaOptions"),
        ("cellpy.collect.options", "IcaOptions"),
        ("cellpy.utils.helpers", "concat_summaries"),
        ("cellpy.parameters.prms", "_date_time_format"),
        ("cellpy.parameters.prms", "_odbc"),
        ("cellpy.parameters.prms", "_search_for_odbc_driver"),
        ("cellpy.parameters.prms", "_sort_if_subprocess"),
        ("cellpy.parameters.prms", "_sub_process_path"),
        ("cellpy.parameters.prms", "_use_local_fastnda"),
    ],
)
def test_removed_names(module, name):
    assert not hasattr(importlib.import_module(module), name)


@pytest.mark.essential
def test_nothing_registered_is_due_in_2_5_or_earlier():
    """A removal version that has shipped would make the warnings wrong."""
    from cellpy import _deprecation

    _deprecation._REGISTRY.clear()
    _deprecation._seed_known_deprecations()
    due = [e.name for e in _deprecation.get_registry().values() if e.removal in ("2.4", "2.5")]
    assert due == []
