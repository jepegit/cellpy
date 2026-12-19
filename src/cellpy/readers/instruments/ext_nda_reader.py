"""Parked NDA loader.

Neware NDA files are supported through ``instrument="neware_nda"``, which uses
the bundled ``fastnda`` reader (``cellpy.libs.local_fastnda``). This module was
an experimental wrapper around a separately-installed third-party
``nda_reader`` and never became production-ready — its load path returned mock
data (a ``load_nda`` stub that printed its arguments and returned ``None``),
so a "successful" load produced an empty cell.

Per the loader plan's tier-3 decision it is **parked, not silently broken**:
selecting it raises a typed `LoaderError` naming the
replacement. Removal in 2.1 unless users object.
"""

from cellpy.exceptions import LoaderError

_PARKED_MESSAGE = (
    "the 'ext_nda_reader' loader is parked in cellpy 2.0: it was never "
    "production-ready (its load path returned mock data, so it produced empty "
    "cells). Neware NDA files are supported via instrument='neware_nda' "
    "(the bundled fastnda reader). The standalone nda_reader by Frederik Huld "
    "remains available as a separate package for scripted use."
)


class ParkedNdaLoader:
    """Parked. Use ``instrument="neware_nda"`` instead.

    A contract class (Stage 6, P3, #1368) that refuses to be built: selecting
    the loader raises `LoaderError` naming the replacement.
    """

    # The old module claimed the name "neware_nda", colliding with the real
    # fastnda-backed loader. The parked stub answers to its own name only.
    name = "ext_nda_reader"
    instrument = "neware"
    supported_suffixes = ()

    def __init__(self, *args, **kwargs):
        raise LoaderError(_PARKED_MESSAGE)

    def can_load(self, source) -> bool:
        return False

    def load(self, source, *, instrument_config=None, **kwargs):
        raise LoaderError(_PARKED_MESSAGE)


LOADER = ParkedNdaLoader
