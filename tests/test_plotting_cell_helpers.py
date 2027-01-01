"""Small helpers in cellpy.plotting.cell that used to raise on every call."""

import numpy as np
import pandas as pd
import pytest

from cellpy.parameters.internal_settings import get_headers_journal
from cellpy.plotting import cell as plotting_cell


def test_normalize_col_by_area():
    column = np.array([1.0, 2.0, 3.0])  # area by the trapezoid rule: 4
    normalized = plotting_cell.SummaryPlotInfo.normalize_col(
        column, normalization_type="area", normalization_scaler=2.0
    )
    assert normalized == pytest.approx([0.5, 1.0, 1.5])


def test_create_colormarkerlist_for_journal():
    headers = get_headers_journal()

    class Journal:
        pages = pd.DataFrame({headers.group: [1, 1, 2], headers.sub_group: [1, 2, 3]})

    colors, markers = plotting_cell.create_colormarkerlist_for_journal(Journal())
    assert len(colors) == 2
    assert len(markers) == 3
