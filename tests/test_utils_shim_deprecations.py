"""``cellpy.utils.ica`` and ``cellpy.utils.collectors`` warn on import (#1327).

Both are thin re-export shims removed in 2.5. The warning is emitted from the
module body, so it fires once per process; the tests re-import the module from
scratch (and forget the warn-once call site) to see it again.
"""

from __future__ import annotations

import importlib
import sys

import pytest

import cellpy.utils
from cellpy._deprecation import _WARNED_SITES, get_registry


def _fresh_import(module_name: str):
    """Import *module_name* anew, then restore the previous module object."""
    attr = module_name.rsplit(".", 1)[-1]
    previous = sys.modules.pop(module_name, None)
    previous_attr = getattr(cellpy.utils, attr, None)
    for site in [s for s in _WARNED_SITES if s[0] == module_name]:
        _WARNED_SITES.discard(site)
    try:
        return importlib.import_module(module_name)
    finally:
        if previous is not None:
            sys.modules[module_name] = previous
            setattr(cellpy.utils, attr, previous_attr)


@pytest.mark.essential
def test_utils_ica_warns_on_import_and_reexports_cellpy_ica():
    from cellpy import ica

    with pytest.warns(DeprecationWarning, match=r"cellpy\.utils\.ica is deprecated; use cellpy\.ica"):
        shim = _fresh_import("cellpy.utils.ica")

    assert shim.dqdv is ica.dqdv
    assert shim.IcaOptions is ica.IcaOptions


@pytest.mark.essential
def test_utils_collectors_warns_on_import():
    with pytest.warns(DeprecationWarning, match=r"cellpy\.utils\.collectors is deprecated; use cellpy\.collect"):
        shim = _fresh_import("cellpy.utils.collectors")

    # the removed entry points still raise with a pointer
    with pytest.raises(NotImplementedError, match="cellpy.collect.collect_summaries"):
        shim.summary_collector()


@pytest.mark.essential
def test_shim_modules_are_registered_for_removal_in_2_5():
    from cellpy._deprecation import _seed_known_deprecations

    _seed_known_deprecations()
    registry = get_registry()
    assert registry["cellpy.utils.ica"].removal == "2.5"
    assert registry["cellpy.utils.collectors"].removal == "2.5"
