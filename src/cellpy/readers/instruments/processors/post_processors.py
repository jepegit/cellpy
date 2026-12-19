"""Deprecated: the cellpy 1 loader post-processors (Stage 6 P4a, #1369).

Importing this module warns once (``DeprecationWarning``); it goes in 2.6
with the legacy loader shell. Write a loader for the ``InstrumentLoader``
protocol instead (see docs/guides/writing_a_loader_plugin.md); vendor
clean-up after parsing belongs in ``cellpy.readers.instruments.hooks``.
"""

from cellpy._deprecation import warn_once
from cellpy.readers.instruments import _post_processors as _impl
from cellpy.readers.instruments.base import DEPRECATION_INTRODUCED, DEPRECATION_REMOVAL, LOADER_REPLACEMENT

warn_once(
    "cellpy.readers.instruments.processors.post_processors",
    LOADER_REPLACEMENT,
    removal=DEPRECATION_REMOVAL,
    introduced=DEPRECATION_INTRODUCED,
)


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return dir(_impl)
