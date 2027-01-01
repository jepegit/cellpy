"""Tests for the plots of fitted dQ/dV peaks and for collecting peaks across a batch."""

from __future__ import annotations

import pytest

pytest.importorskip("lmfit")

from cellpy import ica  # noqa: E402
from cellpy.batch import from_cells  # noqa: E402
from cellpy.collect import collect_ica_peaks  # noqa: E402
from cellpy.ica_fit import PEAK_COLS  # noqa: E402
from cellpy.ica_fit_plot import plot_fit, plot_peaks  # noqa: E402

CYCLES = [2, 3, 4]


@pytest.fixture(scope="module")
def fit(cell_module):
    return ica.fit_peaks(cell_module, cycles=CYCLES, direction="charge")


@pytest.fixture(scope="module")
def cell_module():
    import cellpy
    from tests import fdv

    return cellpy.get(fdv.cellpy_file_path)


# --- the fit over the data -----------------------------------------------------


def test_matplotlib_fit_plot_has_one_panel_per_cycle_with_data_peaks_and_model(fit, cell_module):
    pytest.importorskip("matplotlib")
    figure = fit.plot(cell_module, backend="matplotlib")

    panels = [ax for ax in figure.axes if ax.get_visible()]
    assert [ax.get_title(loc="left") for ax in panels] == ["Cycle 2", "Cycle 3", "Cycle 4"]
    labels = [line.get_label() for line in panels[0].get_lines()]
    assert labels == ["data", "background", "peak 1", "peak 2", "model"]
    # the model follows the data: same order of magnitude at the top
    data, model = panels[0].get_lines()[0], panels[0].get_lines()[-1]
    assert model.get_ydata().max() == pytest.approx(data.get_ydata().max(), rel=0.2)


def test_fit_plot_without_a_source_or_parts_draws_the_model_alone(fit):
    pytest.importorskip("matplotlib")
    figure = plot_fit(fit, cycles=3, parts=False, backend="matplotlib")

    panels = [ax for ax in figure.axes if ax.get_visible()]
    assert len(panels) == 1
    assert [line.get_label() for line in panels[0].get_lines()] == ["model"]


def test_plotly_fit_plot_names_every_part_once_in_the_legend(fit, cell_module):
    pytest.importorskip("plotly")
    figure = fit.plot(cell_module)  # plotly is the default

    in_legend = [trace.name for trace in figure.data if trace.showlegend]
    assert in_legend == ["data", "background", "peak 1", "peak 2", "model"]
    assert len(figure.data) == 5 * len(CYCLES)


def test_measured_discharge_dqdv_is_drawn_positive_like_the_model(cell_module):
    pytest.importorskip("matplotlib")
    both = ica.fit_peaks(cell_module, cycles=2, direction="both")
    figure = both.plot(cell_module, backend="matplotlib")

    panels = [ax for ax in figure.axes if ax.get_visible()]
    assert [ax.get_title(loc="left") for ax in panels] == ["Cycle 2, charge", "Cycle 2, discharge"]
    for ax in panels:
        assert ax.get_lines()[0].get_ydata().min() >= 0


def test_silicon_fit_plot_shows_both_phases(cell_module):
    pytest.importorskip("matplotlib")
    silicon = ica.fit_silicon_delithiation(cell_module, cycles=6)
    figure = silicon.plot(cell_module, backend="matplotlib")

    labels = [line.get_label() for line in figure.axes[0].get_lines()]
    assert labels[0] == "data" and labels[-1] == "model"
    assert {"phase I", "phase II"} <= set(labels)


def test_fit_plot_says_when_there_is_nothing_to_draw_or_the_backend_is_unknown(fit):
    with pytest.raises(ValueError, match="no curves"):
        plot_fit(fit, cycles=99, backend="matplotlib")
    with pytest.raises(ValueError, match="unknown backend"):
        plot_fit(fit, backend="gnuplot")


# --- the peaks against cycle number ------------------------------------------


def test_peaks_plot_has_one_panel_per_quantity_and_one_line_per_peak(fit):
    pytest.importorskip("matplotlib")
    figure = fit.plot_peaks(quantities=("center", "area", "fwhm"), backend="matplotlib")

    assert [ax.get_ylabel() for ax in figure.axes] == ["Centre (V)", "Area", "Width, FWHM (V)"]
    assert [text.get_text() for text in figure.legends[0].get_texts()] == ["peak 1", "peak 2"]
    with pytest.raises(ValueError, match="unknown quantity"):
        fit.plot_peaks(quantities=("height",), backend="matplotlib")


def test_peaks_plot_marks_fits_that_are_not_identifiable_with_open_markers(fit):
    pytest.importorskip("plotly")
    peaks = fit.peaks.copy()
    peaks.loc[peaks["cycle"] == 3, "identifiable"] = False
    figure = plot_peaks(peaks, quantities=("center",))

    assert list(figure.data[0].marker.symbol) == ["circle", "circle-open", "circle"]
    kept = plot_peaks(peaks, quantities=("center",), only_identifiable=True)
    assert list(kept.data[0].x) == [2, 4]


# --- a batch -------------------------------------------------------------------


@pytest.fixture(scope="module")
def collected(cell_module):
    batch = from_cells({"cell_a": cell_module, "cell_b": cell_module}, name="demo")
    return collect_ica_peaks(batch, cycles=CYCLES + [999], n_peaks=2)


def test_collected_peaks_have_the_peak_columns_and_the_cell_keys(collected, fit):
    assert collected.kind == "ica_peaks"
    assert collected.data.columns == [*PEAK_COLS, "cell", "group", "sub_group"]
    assert collected.meta.cells_included == ["cell_a", "cell_b"]
    assert collected.meta.options["cycles"] == CYCLES + [999]  # the request, not what one cell had
    assert collected.meta.options["not_identifiable"] == {"cell_a": 0, "cell_b": 0}

    one_cell = collected.data.filter(collected.data["cell"] == "cell_a").to_pandas()
    assert one_cell["cycle"].unique().tolist() == CYCLES
    assert one_cell["center"].to_numpy() == pytest.approx(fit.peaks["center"].to_numpy(), abs=1e-6)


def test_collected_peaks_plot_draws_one_line_per_cell_and_peak(collected):
    pytest.importorskip("plotly")
    figure = collected.plot(quantities=("area",))

    assert [trace.name for trace in figure.data] == [
        "cell_a, peak 1",
        "cell_a, peak 2",
        "cell_b, peak 1",
        "cell_b, peak 2",
    ]
    # the colour is the cell, the marker is the peak
    assert figure.data[0].line.color == figure.data[1].line.color != figure.data[2].line.color
    assert figure.data[0].marker.symbol[0] != figure.data[1].marker.symbol[0]


def test_a_cell_without_the_requested_cycles_is_left_out_with_a_warning(cell_module):
    class NoSuchCycles:
        def get_cycle_numbers(self):
            return [500]

    from cellpy.batch.store import CellStore

    batch = from_cells({"good": cell_module, "empty": cell_module}, name="demo")
    batch._store = CellStore.from_cells({"good": cell_module, "empty": NoSuchCycles()})
    with pytest.warns(UserWarning, match="empty"):
        collected = collect_ica_peaks(batch, cycles=[2])

    assert collected.meta.cells_included == ["good"]
    assert collected.meta.cells_skipped == ["empty"]
