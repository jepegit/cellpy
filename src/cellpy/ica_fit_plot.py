"""Plots for fitted incremental capacity peaks.

```python
from cellpy import ica

fit = ica.fit_peaks(c, cycles=[2, 5, 10], direction="charge")
fit.plot(c)          # the model and its peaks over the measured dQ/dV, one panel per cycle
fit.plot_peaks()     # centre, area and width of every peak against cycle number
```

Plotly is the default (`cellpy[batch]`). `backend="matplotlib"` needs the
`plotting-mpl` extra. Neither library is imported until it is asked for.
"""

from __future__ import annotations

import importlib.util
import math
from typing import Any

import pandas as pd

__all__ = ["plot_fit", "plot_peaks"]

_DATA_COLOR = "#8c8c8c"
_MODEL_COLOR = "#1a1a1a"
#: Colours of the parts of the model, in the order they appear (colour-blind safe).
_PART_COLORS = ("#0072b2", "#d55e00", "#009e73", "#cc79a7", "#e69f00", "#56b4e9")
#: The quantities `plot_peaks` can draw: column, column with the standard error, axis label.
_PEAK_QUANTITIES = {
    "center": ("center", "center_se", "Centre (V)"),
    "area": ("area", "area_se", "Area"),
    "fwhm": ("fwhm", "fwhm_se", "Width, FWHM (V)"),
}


def _require(module: str, extra: str) -> None:
    if importlib.util.find_spec(module) is None:
        from cellpy.exceptions import OptionalDependencyError

        raise OptionalDependencyError(
            f"this plot needs {module}, which is not installed. Install the extra with:  pip install cellpy[{extra}]"
        )


def _backend(backend: str | None) -> str:
    key = (backend or "plotly").strip().lower()
    if key not in ("plotly", "matplotlib"):
        raise ValueError(f"unknown backend {backend!r} (known: plotly, matplotlib)")
    _require(key, "batch" if key == "plotly" else "plotting-mpl")
    return key


def _as_pandas(frame: Any) -> pd.DataFrame:
    return frame.to_pandas() if hasattr(frame, "to_pandas") else frame


# ---------------------------------------------------------------------------
# the fit over the data
# ---------------------------------------------------------------------------


def _measured_dqdv(source, panels) -> pd.DataFrame:
    """Measured dQ/dV of the fitted half-cycles, in the units of the fit and always positive."""
    from cellpy import ica

    cycles = sorted({cycle for cycle, _ in panels})
    directions = {direction for _, direction in panels}
    direction = directions.pop() if len(directions) == 1 else ica.BOTH
    data = ica.dqdv(source, cycles=cycles, direction=direction, normalize=False)
    return data.assign(dqdv=data["dqdv"].abs())


def _panel_title(cycle, direction, several_directions: bool) -> str:
    return f"Cycle {cycle}, {direction}" if several_directions else f"Cycle {cycle}"


def plot_fit(
    fit,
    source=None,
    *,
    cycles=None,
    parts: bool = True,
    backend: str | None = None,
    columns: int = 3,
    y_label: str = "dQ/dV",
    width: float | None = None,
    height: float | None = None,
):
    """Draw fitted peaks over the measured dQ/dV, one panel per fitted half-cycle.

    Args:
        fit: The result of [`fit_peaks`][cellpy.ica_fit.fit_peaks] or
            [`fit_silicon_delithiation`][cellpy.ica_fit.fit_silicon_delithiation].
        source: The cell (or curve frame) that was fitted. When given, its
            dQ/dV is drawn as points behind the model, without normalisation
            so that the units are those of the fit. `None` draws the model
            alone.
        cycles: Cycles to draw. `None` draws every fitted cycle.
        parts: Also draw every part of the model (peaks, background, phases).
        backend: `"plotly"` (default) or `"matplotlib"`.
        columns: Largest number of panels in a row.
        y_label: Label of the vertical axis. The unit follows the capacity
            curve, for example mAh/g per volt.
        width: Figure width, in pixels (plotly) or inches (matplotlib).
        height: Figure height, in pixels (plotly) or inches (matplotlib).

    Returns:
        A plotly or matplotlib figure.

    Raises:
        ValueError: If there is nothing to draw.
    """
    key = _backend(backend)
    curves = fit.curves
    if cycles is not None:
        wanted = [cycles] if isinstance(cycles, int) else list(cycles)
        curves = curves[curves["cycle"].isin(wanted)]
    if curves.empty:
        raise ValueError("the fit has no curves for these cycles")

    panels = list(curves.groupby(["cycle", "direction"], sort=True).groups)
    several_directions = len({direction for _, direction in panels}) > 1
    data = _measured_dqdv(source, panels) if source is not None else None
    components = list(dict.fromkeys(curves["component"]))
    part_names = [name for name in components if name != "model"] if parts else []
    colors = {name: _PART_COLORS[number % len(_PART_COLORS)] for number, name in enumerate(part_names)}

    n_columns = min(columns, len(panels))
    n_rows = math.ceil(len(panels) / n_columns)
    titles = [_panel_title(cycle, direction, several_directions) for cycle, direction in panels]

    def panel_frames(cycle, direction):
        model = curves[(curves["cycle"] == cycle) & (curves["direction"] == direction)]
        measured = None
        if data is not None:
            measured = data[(data["cycle"] == cycle) & (data["direction"] == direction)]
        return model, measured

    if key == "plotly":
        from plotly.subplots import make_subplots
        import plotly.graph_objects as go

        fig = make_subplots(rows=n_rows, cols=n_columns, subplot_titles=titles, shared_yaxes=True)
        fig.update_xaxes(matches="x")
        for number, (cycle, direction) in enumerate(panels):
            row, column = divmod(number, n_columns)
            where = {"row": row + 1, "col": column + 1}
            first = number == 0
            model, measured = panel_frames(cycle, direction)
            if number + n_columns >= len(panels):  # no panel below this one
                fig.update_xaxes(title_text="Voltage (V)", **where)
            if measured is not None:
                fig.add_trace(
                    go.Scatter(
                        x=measured["voltage"],
                        y=measured["dqdv"],
                        mode="markers",
                        marker={"color": _DATA_COLOR, "size": 4},
                        name="data",
                        legendgroup="data",
                        showlegend=first,
                    ),
                    **where,
                )
            for name in part_names:
                part = model[model["component"] == name]
                fig.add_trace(
                    go.Scatter(
                        x=part["voltage"],
                        y=part["dqdv"],
                        mode="lines",
                        line={"color": colors[name], "dash": "dash", "width": 1.5},
                        name=name.replace("_", " "),
                        legendgroup=name,
                        showlegend=first,
                    ),
                    **where,
                )
            total = model[model["component"] == "model"]
            fig.add_trace(
                go.Scatter(
                    x=total["voltage"],
                    y=total["dqdv"],
                    mode="lines",
                    line={"color": _MODEL_COLOR, "width": 2},
                    name="model",
                    legendgroup="model",
                    showlegend=first,
                ),
                **where,
            )
        fig.update_yaxes(title_text=y_label, col=1)
        fig.update_layout(width=width, height=height or 150 + 280 * n_rows)
        return fig

    import matplotlib.pyplot as plt

    figsize = (width or 3.4 * n_columns + 0.6, height or 2.6 * n_rows + 0.4)
    fig, axes = plt.subplots(
        n_rows, n_columns, figsize=figsize, sharex=True, sharey=True, squeeze=False, layout="constrained"
    )
    for number, ax in enumerate(axes.flat):
        if number >= len(panels):
            ax.set_visible(False)
            continue
        model, measured = panel_frames(*panels[number])
        if measured is not None:
            ax.plot(measured["voltage"], measured["dqdv"], ".", color=_DATA_COLOR, markersize=3, label="data")
        for name in part_names:
            part = model[model["component"] == name]
            ax.plot(
                part["voltage"], part["dqdv"], "--", color=colors[name], linewidth=1.2, label=name.replace("_", " ")
            )
        total = model[model["component"] == "model"]
        ax.plot(total["voltage"], total["dqdv"], color=_MODEL_COLOR, linewidth=1.5, label="model")
        ax.set_title(titles[number], loc="left", fontsize="medium")
        if number // n_columns == n_rows - 1 or number + n_columns >= len(panels):
            ax.set_xlabel("Voltage (V)")
            ax.tick_params(labelbottom=True)
        if number % n_columns == 0:
            ax.set_ylabel(y_label)
    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncols=len(labels), frameon=False)
    plt.close(fig)
    return fig


# ---------------------------------------------------------------------------
# the peaks against cycle number
# ---------------------------------------------------------------------------


_MARKERS = (("circle", "o"), ("square", "s"), ("diamond", "D"), ("triangle-up", "^"), ("cross", "P"))


def _peak_lines(frame: pd.DataFrame):
    """Yield `(label, colour, marker pair, rows)` for every line: one per peak, and per cell when there are several.

    With one cell the colour tells the peaks apart. With several cells the
    colour is the cell and the marker is the peak.
    """
    cells = list(dict.fromkeys(frame["cell"])) if "cell" in frame.columns else []
    has_cells = len(cells) > 1
    several_directions = frame["direction"].nunique() > 1
    by = [name for name, used in (("cell", has_cells), ("direction", several_directions), ("peak", True)) if used]
    for values, rows in frame.groupby(by, sort=True):
        values = values if isinstance(values, tuple) else (values,)
        named = dict(zip(by, values, strict=True))
        label = ", ".join(
            [str(named[name]) for name in ("cell", "direction") if name in named] + [f"peak {named['peak']}"]
        )
        peak_number = int(named["peak"]) - 1
        color_number = cells.index(named["cell"]) if has_cells else peak_number
        marker = _MARKERS[peak_number % len(_MARKERS)] if has_cells else _MARKERS[0]
        yield label, _PART_COLORS[color_number % len(_PART_COLORS)], marker, rows.sort_values("cycle")


def plot_peaks(
    peaks,
    *,
    quantities=("center", "area"),
    only_identifiable: bool = False,
    backend: str | None = None,
    width: float | None = None,
    height: float | None = None,
):
    """Draw the fitted peaks against cycle number, one panel per quantity.

    With one cell, every peak has its own colour. With several cells, the
    colour is the cell and the marker is the peak. The error bars are one
    standard error. Fits flagged as not identifiable
    are drawn with open markers, since their numbers should not be trusted.

    Args:
        peaks: The `peaks` frame of a fit, or the data of a collection from
            `collect_ica_peaks` (with a `cell` column: one line per cell and
            peak).
        quantities: Any of `"center"`, `"area"` and `"fwhm"`.
        only_identifiable: Leave out the fits that are not identifiable.
        backend: `"plotly"` (default) or `"matplotlib"`.
        width: Figure width, in pixels (plotly) or inches (matplotlib).
        height: Figure height, in pixels (plotly) or inches (matplotlib).

    Returns:
        A plotly or matplotlib figure.
    """
    key = _backend(backend)
    unknown = [name for name in quantities if name not in _PEAK_QUANTITIES]
    if unknown:
        raise ValueError(f"unknown quantity {unknown[0]!r} (known: {', '.join(_PEAK_QUANTITIES)})")
    frame = _as_pandas(peaks)
    if only_identifiable:
        frame = frame[frame["identifiable"].astype(bool)]
    if frame is None or len(frame) == 0:
        raise ValueError("there are no peaks to draw")
    lines = list(_peak_lines(frame))
    n_rows = len(quantities)

    if key == "plotly":
        from plotly.subplots import make_subplots
        import plotly.graph_objects as go

        fig = make_subplots(rows=n_rows, cols=1, shared_xaxes=True, vertical_spacing=0.06)
        for row, quantity in enumerate(quantities, start=1):
            column, error, label = _PEAK_QUANTITIES[quantity]
            for number, (name, color, (symbol, _), rows) in enumerate(lines):
                symbols = [symbol if ok else f"{symbol}-open" for ok in rows["identifiable"].astype(bool)]
                fig.add_trace(
                    go.Scatter(
                        x=rows["cycle"],
                        y=rows[column],
                        error_y={"type": "data", "array": rows[error], "width": 2, "thickness": 1},
                        mode="lines+markers",
                        line={"color": color, "width": 1},
                        marker={"color": color, "symbol": symbols, "size": 7},
                        name=name,
                        legendgroup=f"line {number}",
                        showlegend=row == 1,
                    ),
                    row=row,
                    col=1,
                )
            fig.update_yaxes(title_text=label, row=row, col=1)
        fig.update_xaxes(title_text="Cycle", row=n_rows, col=1)
        fig.update_layout(width=width, height=height or 150 + 250 * n_rows)
        return fig

    import matplotlib.pyplot as plt

    figsize = (width or 6.0, height or 2.2 * n_rows + 0.6)
    fig, axes = plt.subplots(n_rows, 1, figsize=figsize, sharex=True, squeeze=False, layout="constrained")
    for ax, quantity in zip(axes[:, 0], quantities, strict=True):
        column, error, label = _PEAK_QUANTITIES[quantity]
        for name, color, (_, symbol), rows in lines:
            good = rows["identifiable"].astype(bool).to_numpy()
            ax.errorbar(rows["cycle"], rows[column], yerr=rows[error], color=color, linewidth=0.8, capsize=2)
            ax.plot(rows["cycle"][good], rows[column][good], symbol, color=color, markersize=4, label=name)
            ax.plot(
                rows["cycle"][~good], rows[column][~good], symbol, color=color, markersize=4, markerfacecolor="white"
            )
        ax.set_ylabel(label)
    axes[-1, 0].set_xlabel("Cycle")
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncols=min(len(labels), 4), frameon=False)
    plt.close(fig)
    return fig
