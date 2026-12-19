"""Tier-3 ports pass ``check_loader`` (#561).

Acceptance for the tier-3 decisions issue: ``biologics_mpr`` and
``batmo_bdf`` must pass the InstrumentLoader conformance kit. Since Stage 6
P3 (#1368) both modules define ``LOADER``, a contract class, so the kit runs
on it directly (the hand-written adapters are gone). Parked
``ext_nda_reader`` is covered in ``test_parked_loaders.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from cellpy.readers.instruments import batmo_bdf, biologics_mpr
from cellpy.readers.instruments.testing import check_loader

BIOL_FIXTURE = Path("testdata/data/biol.mpr")
BATMO_FIXTURE = Path("testdata/data/batmo_bdf.csv")


@pytest.mark.essential
def test_biologics_mpr_passes_check_loader():
    # Ported in P3 (#1368): the module's own LOADER is the contract class.
    check_loader(biologics_mpr.LOADER, BIOL_FIXTURE)


@pytest.mark.essential
def test_batmo_bdf_passes_check_loader():
    # Ported in P3 (#1368): the module's own LOADER is the contract class.
    check_loader(batmo_bdf.LOADER, BATMO_FIXTURE)
