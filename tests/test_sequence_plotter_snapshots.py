"""Characterization snapshots for ``cellpy.plotting.collected.sequence_plotter`` (#1332).

Each case builds a small synthetic collected frame, calls ``sequence_plotter``
(directly, or through the public ``collected_plot`` wrappers) and compares a
normalised description of the result with a JSON snapshot under
``tests/data/sequence_plotter_snapshots/``.

- Plotly: ``fig.to_plotly_json()`` with ``uid`` and the (theme-owned)
  ``layout.template`` removed, numpy arrays turned into lists and floats rounded.
- Seaborn / matplotlib: a structural summary (axes, lines, labels, legend
  texts, colorbars), never pixels.
- Anything printed to stdout is part of the snapshot.

Snapshots are only (re)written when ``CELLPY_UPDATE_SNAPSHOTS=1`` is set; a
missing snapshot otherwise fails the test.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import pathlib
import warnings

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("plotly", reason="plotting extras (batch) not installed")

import cellpy  # noqa: E402
from cellpy.plotting import collected as collected_mod  # noqa: E402
from cellpy.plotting import theme  # noqa: E402
from cellpy.plotting.collected import collected_plot, sequence_plotter  # noqa: E402

CELLPY_PKG_DIR = str(pathlib.Path(cellpy.__file__).resolve().parent)
SNAPSHOT_DIR = pathlib.Path(__file__).parent / "data" / "sequence_plotter_snapshots"
UPDATE = os.environ.get("CELLPY_UPDATE_SNAPSHOTS") == "1"
FLOAT_DIGITS = 8


# ----------------------------------------------------------------- data -----


_CELLS = (("a", 1, 1), ("b", 1, 2), ("c", 2, 1))


def _curves(
    n_cycles: int = 3,
    *,
    numeric_direction: bool = False,
    cycle_col: str = "cycle_num",
    x: str = "capacity",
    y: str = "potential",
    points: int = 4,
    cells=_CELLS,
) -> pd.DataFrame:
    """Charge/discharge curves for three cells in two groups."""
    rows = []
    for k, (cell, group, sub_group) in enumerate(cells):
        for cycle in range(1, n_cycles + 1):
            for direction, sign in (("charge", -1), ("discharge", 1)):
                for i in range(points):
                    frac = i / (points - 1)
                    xv = frac * (100.0 - 2.0 * cycle - k)
                    yv = 3.0 + (0.8 * frac if sign < 0 else -0.8 * frac) + 0.01 * k
                    rows.append(
                        {
                            "cell": cell,
                            "group": group,
                            "sub_group": sub_group,
                            cycle_col: cycle,
                            "direction": sign if numeric_direction else direction,
                            x: round(xv, 6),
                            y: round(yv, 6),
                        }
                    )
    return pd.DataFrame(rows)


def _ica() -> pd.DataFrame:
    frame = _curves(cycle_col="cycle", x="voltage", y="dqdv")
    frame["dqdv"] = frame["dqdv"] * 10.0 - 25.0
    return frame


def _summary(variables=("charge_capacity_gravimetric", "coulombic_efficiency"), std=False):
    rows = []
    for k, (cell, group, sub_group) in enumerate(_CELLS):
        for variable in variables:
            for cycle in (1, 2, 3, 4):
                row = {
                    "cell": cell,
                    "group": group,
                    "sub_group": sub_group,
                    "cycle": cycle,
                    "variable": variable,
                    "value": round(100.0 - cycle * (1 + k) + len(variable), 4),
                }
                if std:
                    row["std"] = 0.5 + 0.1 * cycle
                rows.append(row)
    return pd.DataFrame(rows)


# -------------------------------------------------------- normalisation -----


def _norm(obj):
    if isinstance(obj, dict):
        if set(obj) == {"dtype", "bdata"} or set(obj) == {"dtype", "bdata", "shape"}:
            arr = np.frombuffer(base64.b64decode(obj["bdata"]), dtype=obj["dtype"])
            if "shape" in obj:
                arr = arr.reshape([int(s) for s in str(obj["shape"]).split(",")])
            return _norm(arr)
        return {k: _norm(v) for k, v in obj.items() if k != "uid"}
    if isinstance(obj, (list, tuple)):
        return [_norm(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return _norm(obj.tolist())
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        v = float(obj)
        if np.isnan(v):
            return "nan"
        if np.isinf(v):
            return "inf" if v > 0 else "-inf"
        return float(f"{v:.{FLOAT_DIGITS}g}")
    if isinstance(obj, (pd.Timestamp,)):
        return str(obj)
    return obj


def _plotly_summary(fig):
    data = fig.to_plotly_json()
    layout = dict(data.get("layout", {}))
    layout.pop("template", None)
    return {"kind": "plotly", "data": _norm(data.get("data", [])), "layout": _norm(layout)}


def _mpl_summary(fig):
    axes = []
    for ax in fig.axes:
        lines = []
        for line in ax.get_lines():
            xd = np.asarray(line.get_xdata(), dtype=float)
            yd = np.asarray(line.get_ydata(), dtype=float)
            lines.append(
                {
                    "label": line.get_label(),
                    "n": int(xd.size),
                    "x_sum": _norm(float(np.nansum(xd))) if xd.size else 0,
                    "y_sum": _norm(float(np.nansum(yd))) if yd.size else 0,
                    "marker": str(line.get_marker()),
                }
            )
        legend = ax.get_legend()
        axes.append(
            {
                "title": ax.get_title(),
                "xlabel": ax.get_xlabel(),
                "ylabel": ax.get_ylabel(),
                "n_lines": len(lines),
                "n_collections": len(ax.collections),
                "lines": lines,
                "legend": [t.get_text() for t in legend.get_texts()] if legend else None,
            }
        )
    fig_legends = [[t.get_text() for t in leg.get_texts()] for leg in fig.legends]
    return {
        "kind": "matplotlib",
        # Width is left out: seaborn widens the figure to fit an outside
        # legend, which depends on the fonts installed on the machine.
        "height_inches": round(float(fig.get_size_inches()[1]), 3),
        "n_axes": len(fig.axes),
        "axes": axes,
        "fig_legends": fig_legends,
    }


def _describe(result):
    if result is None:
        return {"kind": "none"}
    if hasattr(result, "to_plotly_json"):
        return _plotly_summary(result)
    if hasattr(result, "axes") and hasattr(result, "savefig"):
        return _mpl_summary(result)
    return {"kind": type(result).__name__}


# ---------------------------------------------------------------- cases -----


def _sp(frame_factory, **kwargs):
    return lambda: sequence_plotter(frame_factory(), **kwargs)


def _cp(frame_factory, **kwargs):
    return lambda: collected_plot(frame_factory(), **kwargs)


PLOTLY_CASES = {
    # --- fig_pr_cell (per-cell line, coloured by cycle) ---
    "cell_default": _sp(_curves),
    "cell_cycles_markers": _sp(_curves, cycles=[1, 3], markers=True, palette_range=(0.2, 0.8)),
    "cell_facetplot": _sp(_curves, facetplot=True, height=500, width=700),
    "cell_direction_discharge": _sp(_curves, direction="discharge"),
    "cell_direction_both": _sp(_curves, direction="both"),
    "cell_numeric_direction": _sp(lambda: _curves(numeric_direction=True)),
    "cell_numeric_direction_discharge": _sp(
        lambda: _curves(numeric_direction=True), direction="Discharge"
    ),
    "cell_no_direction_col": _sp(lambda: _curves().drop(columns="direction")),
    "cell_single_cycle": _sp(_curves, cycles=[2]),
    "cell_colorbar": _sp(lambda: _curves(n_cycles=10, points=2, cells=_CELLS[:1])),
    "cell_force_legend": _sp(
        lambda: _curves(n_cycles=10, points=2, cells=_CELLS[:1]), force_legend=True
    ),
    "cell_force_colorbar": _sp(_curves, force_colorbar=True, z_label="Cyc"),
    "cell_spacing_kwargs": _sp(
        _curves, facet_row_spacing=0.05, facet_col_spacing=0.02, y_ranges={"x": [0, 1]}
    ),
    # --- fig_pr_cycle (per-cycle line) ---
    "cycle_grouped": _sp(_curves, method="fig_pr_cycle"),
    "cycle_grouped_markers": _sp(_curves, method="fig_pr_cycle", markers=True, cycles=[1, 2]),
    "cycle_ungrouped": _sp(
        _curves, method="fig_pr_cycle", group_cells=False, palette_discrete="Plasma"
    ),
    "cycle_both": _sp(_curves, method="fig_pr_cycle", direction="both"),
    "cycle_ungrouped_both": _sp(
        _curves, method="fig_pr_cycle", direction="both", group_cells=False
    ),
    # --- film ---
    "film_abslog": _sp(_curves, method="film", nbinsx=10),
    "film_abs": _sp(_curves, method="film", histscale="abs", nbinsx=10, cycles=[1, 2]),
    "film_norm": _sp(_curves, method="film", histscale="norm", nbinsx=10),
    "film_none": _sp(_curves, method="film", histscale=None, nbinsx=10),
    "film_histeq": _sp(_curves, method="film", histscale="hist-eq", nbinsx=10),
    "film_facetplot_both": _sp(
        _curves, method="film", facetplot=True, direction="both", nbinsx=8,
        palette_range=(0.1, 0.9),
    ),
    # --- summary ---
    "summary_grouped": _sp(_summary, method="summary", x="cycle", y="value", g="variable"),
    "summary_single_variable": _sp(
        lambda: _summary(variables=("coulombic_efficiency",)),
        method="summary", x="cycle", y="value", g="variable",
    ),
    "summary_ungrouped_markers": _sp(
        _summary, method="summary", x="cycle", y="value", g="variable",
        group_cells=False, z="cell", markers=True, cycles=[1, 2, 3],
    ),
    "summary_mapper_annotations": _sp(
        _summary, method="summary", x="cycle", y="value", g="variable",
        y_label_mapper={
            "charge_capacity_gravimetric": "Charge capacity (mAh/g)",
            "coulombic_efficiency": "CE (%)",
        },
    ),
    "summary_mapper_suffix_match": _sp(
        _summary, method="summary", x="cycle", y="value", g="cell",
        y_label_mapper={"=a": "A", "=c": "C"}, facet_row="variable",
    ),
    "summary_mapper_no_annotations": _sp(
        lambda: _summary(variables=("coulombic_efficiency",)),
        method="summary", x="cycle", y="value", g="variable",
        y_label_mapper={"coulombic_efficiency": "CE (%)"},
    ),
    "summary_std_y_ranges": _sp(
        lambda: _summary(std=True), method="summary", x="cycle", y="value", g="variable",
        standard_deviation="std", y_ranges={"coulombic_efficiency": [0, 200]},
        height=600, width=800,
    ),
    "summary_spread_kwargs_popped": _sp(
        _summary, method="summary", x="cycle", y="value", g="variable",
        height_fractions_spread=[0.5, 0.5], plotly_start_cell="top-left",
    ),
    "summary_spread": _sp(
        lambda: _summary(std=True).assign(mean=lambda d: d["value"]),
        method="summary", x="cycle", y="mean", g="variable", spread=True,
        standard_deviation="std",
        y_label_mapper={"coulombic_efficiency": "CE (%)"},
    ),
    # --- unsupported ---
    "unsupported_backend": _sp(_curves, backend="bokeh"),
    "unsupported_method": _sp(_curves, method="nope"),
    # --- through the public wrappers ---
    "wrap_cycles_per_cell": _cp(_curves, family_kind="cycles", layout="per_cell"),
    "wrap_cycles_per_cycle": _cp(_curves, family_kind="cycles", layout="per_cycle"),
    "wrap_cycles_film": _cp(_curves, family_kind="cycles", kind="film"),
    "wrap_ica_per_cell_both": _cp(_ica, family_kind="ica", layout="per_cell", direction="both"),
    "wrap_ica_per_cycle": _cp(_ica, family_kind="ica", layout="per_cycle", cycles=[1, 3]),
    "wrap_ica_film": _cp(_ica, family_kind="ica", kind="film"),
    "wrap_summary": _cp(_summary, family_kind="summary"),
    "wrap_summary_spread": _cp(
        lambda: _summary(std=True).assign(mean=lambda d: d["value"]).drop(columns="value"),
        family_kind="summary", kind="spread",
    ),
}

SEABORN_CASES = {
    "sns_cell": _sp(_curves, backend="seaborn"),
    "sns_cell_colorbar": _sp(lambda: _curves(n_cycles=12, points=2), backend="seaborn"),
    "sns_cycle": _sp(_curves, backend="seaborn", method="fig_pr_cycle"),
    # default palette_continuous="Viridis" is not a matplotlib cmap name: raises
    "sns_film_default_palette": _sp(_curves, backend="seaborn", method="film", cycles=[1, 2]),
    "sns_film": _sp(
        _curves, backend="seaborn", method="film", cycles=[1, 2], palette_continuous="viridis"
    ),
    "sns_summary": _sp(_summary, backend="seaborn", method="summary", x="cycle", y="value", g="variable"),
    "sns_summary_std_mapper": _sp(
        lambda: _summary(std=True), backend="seaborn", method="summary",
        x="cycle", y="value", g="variable", standard_deviation="std", markers=True,
        y_label_mapper={"coulombic_efficiency": "CE (%)"},
    ),
    "sns_summary_list_mapper": _sp(
        lambda: _summary(std=True), backend="seaborn", method="summary",
        x="cycle", y="value", g="variable", y_label_mapper=["first", "second"],
    ),
    "sns_too_many_points": _sp(
        lambda: _curves(n_cycles=1, points=collected_mod.MAX_POINTS_SEABORN_FACET_GRID // 3 + 1),
        backend="seaborn",
    ),
    "wrap_mpl_cycles": _cp(_curves, family_kind="cycles", layout="per_cell", backend="matplotlib"),
}


def _run(case):
    out = io.StringIO()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with contextlib.redirect_stdout(out):
            try:
                result = case()
                error = None
            except Exception as e:  # pre-existing failures are characterised too
                result = None
                error = type(e).__name__
    cellpy_warnings = sorted(
        {
            f"{w.category.__name__}: {w.message}"
            for w in caught
            if str(pathlib.Path(w.filename).resolve()).startswith(CELLPY_PKG_DIR)
        }
    )
    snapshot = {"error": error, "stdout": out.getvalue(), "warnings": cellpy_warnings, "figure": _describe(result)}
    if result is not None and hasattr(result, "savefig"):
        import matplotlib.pyplot as plt

        plt.close(result)
    return json.loads(json.dumps(snapshot))


def _check(name, case):
    theme.make_collector_templates()
    actual = _run(case)
    path = SNAPSHOT_DIR / f"{name}.json"
    if UPDATE:
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(actual, indent=None, sort_keys=True) + "\n", encoding="utf-8")
        return
    if not path.exists():
        pytest.fail(
            f"missing snapshot {path.name}; regenerate with CELLPY_UPDATE_SNAPSHOTS=1"
        )
    expected = json.loads(path.read_text(encoding="utf-8"))
    assert actual == expected


@pytest.mark.parametrize("name", sorted(PLOTLY_CASES))
def test_sequence_plotter_plotly_snapshot(name):
    _check(name, PLOTLY_CASES[name])


@pytest.mark.parametrize("name", sorted(SEABORN_CASES))
def test_sequence_plotter_seaborn_snapshot(name):
    pytest.importorskip("seaborn")
    pytest.importorskip("matplotlib")
    _check(name, SEABORN_CASES[name])


def test_film_still_rescales_the_callers_frame_in_place():
    """Pin the historical side effect: film rescales ``y`` on the passed frame."""
    frame = _curves()
    before = frame["potential"].copy()
    sequence_plotter(frame, method="film", direction="both", nbinsx=5)
    assert np.allclose(frame["potential"], np.log(np.abs(before)))
