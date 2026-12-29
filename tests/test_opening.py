"""``cellpy.get`` is in ``readers/opening.py`` (#1435)."""

from __future__ import annotations

from pathlib import Path

import pytest

import cellpy
from cellpy.readers import cellreader, opening
from cellpy.readers.cellreader import CellpyCell

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"


def test_get_is_one_function_whatever_it_is_imported_from():
    assert cellpy.get is opening.get
    assert cellreader.get is opening.get


def test_warning_class_can_still_be_imported_from_cellreader():
    """The documentation shows how to filter on ``cellreader.PlaceholderMetadataWarning``."""
    assert cellreader.PlaceholderMetadataWarning is opening.PlaceholderMetadataWarning


def test_placeholder_warning_points_at_the_caller():
    with pytest.warns(opening.PlaceholderMetadataWarning) as caught:
        cellpy.get(PEC_FILE, instrument="pec_csv", nom_cap_specifics="gravimetric", testing=True)

    warning = next(entry for entry in caught if entry.category is opening.PlaceholderMetadataWarning)
    assert warning.filename == __file__


def test_get_without_a_file_gives_an_empty_cell():
    cell = opening.get()

    assert isinstance(cell, CellpyCell)
    assert cell.empty
