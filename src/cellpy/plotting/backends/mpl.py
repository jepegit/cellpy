"""Matplotlib backend for prepare → spec → render.

Seaborn provides palette/style/faceting helpers only; the public backend name
is ``matplotlib``.
"""

from __future__ import annotations

import logging
import warnings
from typing import Any, Optional

import numpy as np
import pandas as pd

from cellpy.exceptions import UnitsError
from cellpy.plotting.spec import FigureSpec
from cellpy.units import units_label

logger = logging.getLogger(__name__)


def require_matplotlib(context: str) -> None:
    """Raise a typed error when matplotlib is missing and *context* needs it.

    ``matplotlib`` moved from a required dependency to the ``plotting-mpl``
    extra (#937) so a plain install does not pull the notebook/font stack.

    Args:
        context: what the caller was trying to do, for the error message.

    Raises:
        OptionalDependencyError: naming the extra to install.
    """
    import importlib.util

    if importlib.util.find_spec("matplotlib") is not None:
        return

    from cellpy.exceptions import OptionalDependencyError

    raise OptionalDependencyError(
        f"{context} needs matplotlib, which is not installed. "
        "Install the extra with:  pip install cellpy[plotting-mpl]"
    )


def _seaborn_available() -> bool:
    import importlib.util

    return importlib.util.find_spec("seaborn") is not None


def _capacity_unit(c: Any, mode: str = "gravimetric") -> str:
    try:
        return units_label("charge", mode, units=c.cellpy_units)
    except UnitsError:
        return "-"


def _seaborn_top_row_label(y: str) -> Optional[str]:
    if y.endswith("_efficiency"):
        return "Coulombic\nEfficiency (%)"
    if y.endswith("_with_rate"):
        return "C-rate\n(1/h)"
    return None


def _has_special_top_row(y: str) -> bool:
    return y.endswith("_efficiency") or y.endswith("_with_rate")


class MatplotlibBackend:
    """Matplotlib backend for summary ``render(frame, spec)``.

    Seaborn is used only for palette/style/faceting helpers (``relplot``),
    not as a public backend name. Ported from ``SeabornPlotBuilder``.
    """

    name = "matplotlib"

    def __init__(self) -> None:
        self.y_header = "value"
        self.color = "variable"
        self.row = "row"
        self.col_id = "cycle_type"

    def render(self, frame: Any, spec: FigureSpec) -> Any:
        """Render a tidy frame according to *spec* (matplotlib Figure)."""
        extras = dict(spec.extras or {})
        kind = extras.get("kind")
        if kind == "collected":
            # Collectors historically used seaborn for non-plotly layouts (#657).
            from cellpy.plotting.collected import render_collected

            return render_collected(frame, spec, backend_override="seaborn")
        if kind == "cycles":
            return self._render_cycles(frame, spec)
        if kind == "raw":
            return self._render_raw(frame, spec)
        if kind == "cycle_info":
            return self._render_cycle_info(frame, spec)
        if kind in ("ica", "dva"):
            return self._render_ica_dva(frame, spec)

        config = extras.get("config")
        c = extras.get("cell")
        if config is None or c is None:
            raise ValueError(
                "FigureSpec.extras must include 'config' and 'cell' for "
                "MatplotlibBackend.render"
            )
        prepared_data_info = dict(extras.get("prepared_data_info") or {})
        prepared_data_info.setdefault("number_of_rows", extras.get("number_of_rows"))
        prepared_data_info.setdefault(
            "x_label", getattr(spec.x_axis, "label", None)
        )
        prepared_data_info.setdefault("y_label", extras.get("y_label"))
        additional_kwargs = dict(getattr(config, "additional_kwargs", {}) or {})
        return self._build_plot(
            frame, prepared_data_info, config, additional_kwargs, c
        )

    def _build_plot(
        self,
        data: Any,
        prepared_data_info: dict,
        config: Any,
        additional_kwargs: dict,
        c: Any,
    ) -> Any:
        """Build matplotlib figure via seaborn styling/faceting helpers.

        Args:
            data: the tidy frame.
            prepared_data_info: labels and numbers from the data preparer.
            config: the ``SummaryPlotConfig``.
            additional_kwargs: options that ``summary_plot`` does not know.
                The ones that are not used here are sent to ``seaborn.relplot``.
            c: the cell.
        """
        if not _seaborn_available():
            warnings.warn(
                "seaborn not available, returning only the data so that you can plot it yourself instead", stacklevel=2
            )
            return data

        import matplotlib.pyplot as plt

        self._set_seaborn_style(config, additional_kwargs)
        marker_size = additional_kwargs.pop("seaborn_marker_size", 7)
        xlim_formation = additional_kwargs.pop("xlim_formation", (0.6, config.formation_cycles + 0.4))

        x = config.x if config.x is not None else c.schema.summary.cycle_num
        y = config.y
        x_label = prepared_data_info["x_label"]
        y_label = prepared_data_info["y_label"]

        gridspec_kws = dict(hspace=0.07)
        number_of_cols, col_id = self._choose_columns(data, config, additional_kwargs, gridspec_kws)
        number_of_rows, row_id = self._choose_rows(
            data, config, additional_kwargs, prepared_data_info["number_of_rows"]
        )
        # The plots with something else than capacity in row 0 give it a smaller height.
        if _has_special_top_row(y):
            if number_of_rows == 2:
                gridspec_kws["height_ratios"] = [1, 4]
            else:
                logger.debug(
                    f"Special-top-row plot with {number_of_rows} rows - not setting height_ratios"
                )

        plot_type = "fullcell_standard" if y.startswith("fullcell_standard_") else "default"
        height, aspect = self._calculate_seaborn_plot_properties(number_of_rows, number_of_cols, plot_type)
        height = additional_kwargs.pop("seaborn_plot_height", height)
        aspect = additional_kwargs.pop("seaborn_plot_aspect", aspect)

        eff_lim = config.ce_range if config.ce_range is not None else self._calculate_efficiency_limits(data)
        x_range = (
            config.x_range
            if config.x_range is not None
            else self._calculate_x_range(prepared_data_info["max_cycle"], config.formation_cycles)
        )
        y_range = config.y_range if config.y_range is not None else self._calculate_y_range(data)
        info_dicts = self._build_axis_info_dicts(
            y,
            config,
            number_of_rows,
            x_range,
            y_range,
            eff_lim,
            xlim_formation,
            x_label,
            y_label,
            prepared_data_info["max_val_normalized_col"],
            c,
        )

        self._log_plot_configuration(
            config, number_of_rows, number_of_cols, row_id, col_id, gridspec_kws, additional_kwargs
        )
        sns_fig = self._draw_facets(data, x, config, height, aspect, gridspec_kws, additional_kwargs)
        sns_fig.set_axis_labels(x_label, y_label)
        if config.auto_convert_legend_labels and config.show_legend:
            self._convert_legend_labels(sns_fig)
        self._style_lines(sns_fig, config, marker_size)

        # Clean up axes and set title
        fig = sns_fig.figure
        self._clean_up_axis(fig, info_dicts=info_dicts, row_id=row_id, col_id=col_id)
        fig.align_ylabels()
        title = config.title if config.title is not None else f"Summary {c.cell_name}"
        _hack_to_position_legend = {1: 0.97, 2: 0.95, 3: 0.92, 4: 0.92, 5: 0.92}
        fig.suptitle(title, y=_hack_to_position_legend.get(number_of_rows, 0.92))

        plt.close(fig)
        return fig

    # The helpers below take the options they know out of ``additional_kwargs``,
    # because the rest of it is sent to ``seaborn.relplot``.

    @staticmethod
    def _set_seaborn_style(config: Any, additional_kwargs: dict) -> None:
        """Set the seaborn style, palette and context."""
        import seaborn as sns

        default_style = {
            "axes.facecolor": additional_kwargs.pop("seaborn_facecolor", "#EAEAF2"),
            "axes.edgecolor": additional_kwargs.pop("seaborn_edgecolor", "black"),
        }
        sns.set_style(config.seaborn_style, additional_kwargs.pop("seaborn_style_dict", default_style))
        sns.set_palette(config.seaborn_palette)
        sns.set_context(additional_kwargs.pop("seaborn_context", "notebook"))

    def _choose_columns(
        self, data: Any, config: Any, additional_kwargs: dict, gridspec_kws: dict
    ) -> tuple[int, Optional[str]]:
        """Number of columns, and the data column that decides them.

        There are two if the formation cycles are shown for themselves. The
        facet and its widths are added to ``additional_kwargs`` and
        ``gridspec_kws``.
        """
        if not (config.show_formation and self.col_id in data.columns):
            return 1, None
        additional_kwargs["col"] = self.col_id
        gridspec_kws["width_ratios"] = additional_kwargs.pop("width_ratios", [1, 6])
        gridspec_kws["wspace"] = additional_kwargs.pop("wspace", 0.02)
        return 2, self.col_id

    def _choose_rows(
        self, data: Any, config: Any, additional_kwargs: dict, expected: Optional[int]
    ) -> tuple[int, Optional[str]]:
        """Number of rows, and the data column that decides them.

        The number is counted in the data; ``expected`` is what the data
        preparer said. The facet is added to ``additional_kwargs``.
        """
        if not config.split:
            logger.debug("split=False, setting number_of_rows=1")
            return 1, None

        if self.row not in data.columns:
            logger.warning(
                f"split=True but row column '{self.row}' not found in data. "
                f"Expected {expected} rows but falling back to 1 row."
            )
            logger.debug(
                f"split=True but row column '{self.row}' not found, setting number_of_rows=1"
            )
            return 1, self.row

        additional_kwargs["row"] = self.row
        number_of_rows = data[self.row].nunique()
        if number_of_rows != expected:
            logger.warning(
                f"Number of rows mismatch: expected {expected} from data preparer, "
                f"but data has {number_of_rows} unique row values. Using {number_of_rows}."
            )
        logger.debug(
            f"split=True, row column '{self.row}' found, number_of_rows={number_of_rows}"
        )
        return number_of_rows, self.row

    @staticmethod
    def _log_plot_configuration(
        config: Any,
        number_of_rows: int,
        number_of_cols: int,
        row_id: Optional[str],
        col_id: Optional[str],
        gridspec_kws: dict,
        additional_kwargs: dict,
    ) -> None:
        """Log what is sent to seaborn, for debugging (and for ``verbose=True``)."""
        size = f"number_of_rows={number_of_rows}, number_of_cols={number_of_cols}"
        details = [
            f"  row_id={row_id}, col_id={col_id}",
            f"  is_efficiency_plot={config.y.endswith('_efficiency')}",
            f"  gridspec_kws={gridspec_kws}",
            f"  additional_kwargs keys: {list(additional_kwargs.keys())}",
        ]
        for line in ("Seaborn plot configuration:", f"  y={config.y}, split={config.split}, {size}", *details):
            logger.debug(line)
        if config.verbose:
            for line in ("Seaborn plot configuration:", f"  y={config.y}, {size}", *details):
                logger.info(line)

    def _draw_facets(
        self,
        data: Any,
        x: str,
        config: Any,
        height: float,
        aspect: float,
        gridspec_kws: dict,
        additional_kwargs: dict,
    ) -> Any:
        """Draw the lines in all panels; returns the seaborn ``FacetGrid``."""
        import seaborn as sns

        # Suppress tight_layout warning from seaborn when using gridspec_kws
        # (seaborn calls tight_layout internally on axes that may be incompatible)
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message=".*tight_layout.*",
                category=UserWarning,
                module="seaborn.axisgrid",
            )
            return sns.relplot(
                data=data,
                x=x,
                y=self.y_header,
                hue=self.color,
                height=height,
                aspect=aspect,
                kind="line",
                marker="o" if config.markers else None,
                legend=config.show_legend,
                **additional_kwargs,
                facet_kws=dict(despine=False, sharex=False, sharey=False, gridspec_kws=gridspec_kws),
            )

    @staticmethod
    def _style_lines(sns_fig: Any, config: Any, marker_size: float) -> None:
        """Set the marker size, and call the line hooks that the user gave."""
        for ax in sns_fig.axes.flat:
            for line in ax.get_lines():
                if config.markers:
                    line.set_markersize(marker_size)
                for hook, args, hook_kwargs in config.seaborn_line_hooks or ():
                    if hasattr(line, hook):
                        getattr(line, hook)(*args, **hook_kwargs)

    @staticmethod
    def _calculate_x_range(max_cycle: int, formation_cycles: int) -> tuple:
        """Calculate x-axis range for the cycles after the formation."""
        cycle_range = max_cycle - formation_cycles
        if cycle_range <= 0:
            cycle_range = 10  # arbitrary value
        return (
            formation_cycles + 1 - 0.02 * abs(cycle_range),
            max_cycle + 0.02 * abs(cycle_range),
        )

    def _calculate_seaborn_plot_properties(
        self, number_of_rows: int, number_of_cols: int, plot_type: str = "default"
    ) -> tuple:
        """Calculate seaborn plot height and aspect ratio."""
        if plot_type == "fullcell_standard":
            _selector = {
                (4, 1): (2.0, 4.0),
                (4, 2): (2.0, 2.0),
            }
        else:
            _selector = {
                (1, 1): (4.0, 2.05),
                (1, 2): (4.0, 1.0),
                (2, 1): (2.8, 2.8),
                (2, 2): (2.8, 1.4),
                (3, 1): (3.0, 2.7),
                (3, 2): (3.0, 1.35),
                (4, 1): (3.0, 2.7),
                (4, 2): (3.0, 1.35),
            }
        return _selector.get((number_of_rows, number_of_cols), (4.0, 1.8))

    def _calculate_efficiency_limits(self, data: pd.DataFrame) -> list:
        """Calculate efficiency axis limits from data."""
        eff_vals = (
            data.loc[data[self.color].str.contains("_efficiency"), self.y_header]
            .pipe(pd.to_numeric, errors="coerce")
            .dropna()
        )
        if len(eff_vals) == 0:
            return [0, 100]
        eff_min, eff_max = eff_vals.min(), eff_vals.max()
        return [eff_min - 0.05 * abs(eff_min), eff_max + 0.05 * abs(eff_max)]

    def _calculate_y_range(self, data: pd.DataFrame) -> list:
        """Calculate y-axis range from data."""
        y_vals = (
            data.loc[~data[self.color].str.contains("_efficiency"), self.y_header]
            .pipe(pd.to_numeric, errors="coerce")
            .dropna()
        )
        if len(y_vals) == 0:
            return [0, 1]
        min_value, max_value = y_vals.min(), y_vals.max()
        return [
            min_value - 0.05 * abs(min_value),
            max_value + 0.05 * abs(max_value),
        ]

    def _build_axis_info_dicts(
        self,
        y: str,
        config: Any,
        number_of_rows: int,
        x_range: tuple,
        y_range: list,
        eff_lim: Optional[list],
        xlim_formation: tuple,
        x_label: str,
        y_label: str,
        max_val_normalized_col: float,
        c: Any,
    ) -> list:
        """Build info dictionaries for axis configuration."""
        info_dicts = []
        is_efficiency_plot = y.endswith("_efficiency")
        is_fullcell_standard_plot = y.startswith("fullcell_standard_")
        is_split_constant_voltage_plot = y.endswith("_split_constant_voltage")

        _efficiency_label = r"Efficiency (%)"

        if is_efficiency_plot:
            info_dicts.extend(
                self._build_efficiency_plot_info_dicts(
                    config, x_range, y_range, eff_lim, xlim_formation, _efficiency_label
                )
            )
        elif is_split_constant_voltage_plot:
            info_dicts.extend(
                self._build_cv_split_info_dicts(
                    config,
                    number_of_rows,
                    x_range,
                    y_range,
                    config.cv_share_range,
                    xlim_formation,
                    y_label,
                )
            )
        elif is_fullcell_standard_plot:
            info_dicts.extend(
                self._build_fullcell_standard_info_dicts(
                    config,
                    y,
                    x_range,
                    y_range,
                    eff_lim,
                    config.cv_share_range,
                    config.norm_range,
                    max_val_normalized_col,
                    xlim_formation,
                    c,
                )
            )
        else:
            info_dicts.extend(
                self._build_standard_info_dicts(
                    config,
                    number_of_rows,
                    x_range,
                    y_range,
                    xlim_formation,
                    y_label,
                    top_row_ylabel=_seaborn_top_row_label(y),
                )
            )

        return info_dicts

    def _build_efficiency_plot_info_dicts(
        self,
        config: Any,
        x_range: tuple,
        y_range: list,
        eff_lim: Optional[list],
        xlim_formation: tuple,
        efficiency_label: str,
    ) -> list:
        """Build info dicts for efficiency plots."""
        info_dicts = []
        if config.show_formation:
            info_dicts.extend(
                [
                    dict(
                        ylabel=efficiency_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=eff_lim,
                        row=0,
                        col="formation",
                        yticks=None,
                        xticks=False,
                    ),
                    dict(
                        ylabel="",
                        title="",
                        xlim=x_range,
                        ylim=eff_lim,
                        row=0,
                        col="standard",
                        yticks=False,
                        xticks=False,
                    ),
                    dict(
                        ylabel="",
                        title="",
                        xlim=xlim_formation,
                        ylim=y_range,
                        row=1,
                        col="formation",
                        yticks=None,
                        xticks=None,
                    ),
                    dict(
                        ylabel="",
                        title="",
                        xlim=x_range,
                        ylim=y_range,
                        row=1,
                        col="standard",
                        yticks=False,
                        xticks=None,
                    ),
                ]
            )
        else:
            info_dicts.extend(
                [
                    dict(
                        ylabel=efficiency_label,
                        title="",
                        xlim=x_range,
                        ylim=eff_lim,
                        row=0,
                        col=None,
                        yticks=None,
                        xticks=False,
                    ),
                    dict(
                        ylabel="",
                        title="",
                        xlim=x_range,
                        ylim=y_range,
                        row=1,
                        col=None,
                        yticks=None,
                        xticks=None,
                    ),
                ]
            )
        return info_dicts

    def _build_cv_split_info_dicts(
        self,
        config: Any,
        number_of_rows: int,
        x_range: tuple,
        y_range: list,
        cv_share_range: Optional[list],
        xlim_formation: tuple,
        y_label: str,
    ) -> list:
        """Build info dicts for CV split plots."""
        info_dicts = []

        # Row names for CV split plots when split=True
        row_names = ["all", "without CV", "with CV"]

        # If split=False, we only have one row
        if number_of_rows == 1:
            _d = dict(
                ylabel=y_label,
                title="",
                xlim=x_range,
                ylim=cv_share_range or y_range,
                row=None,
                col=None,
                yticks=None,
                xticks=None,
            )
            if config.show_formation:
                _d["col"] = "standard"
                _d["yticks"] = False
                _d["ylabel"] = ""
                info_dicts.append(
                    dict(
                        ylabel=y_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=cv_share_range or y_range,
                        row=None,
                        col="formation",
                        yticks=None,
                        xticks=None,
                    )
                )
            info_dicts.append(_d)
        else:
            # Handle 3-row case (all, without CV, with CV)
            for row_name in row_names[:number_of_rows]:
                if config.show_formation:
                    # Standard column (second column) - no y-axis labels
                    info_dicts.append(
                        dict(
                            ylabel="",
                            title="",
                            xlim=x_range,
                            ylim=cv_share_range or y_range,
                            row=row_name,
                            col="standard",
                            yticks=False,
                            xticks=True if row_name == row_names[-1] else False,
                        )
                    )
                    # Formation column (first column) - with y-axis labels
                    info_dicts.append(
                        dict(
                            ylabel=y_label,
                            title="",
                            xlim=xlim_formation,
                            ylim=cv_share_range or y_range,
                            row=row_name,
                            col="formation",
                            yticks=True,
                            xticks=True if row_name == row_names[-1] else False,
                        )
                    )
                else:
                    # No formation column, single column plot
                    info_dicts.append(
                        dict(
                            ylabel=y_label if row_name == row_names[0] else "",
                            title="",
                            xlim=x_range,
                            ylim=cv_share_range or y_range,
                            row=row_name,
                            col=None,
                            yticks=True if row_name == row_names[0] else None,
                            xticks=True if row_name == row_names[-1] else False,
                        )
                    )

        return info_dicts

    def _build_fullcell_standard_info_dicts(
        self,
        config: Any,
        y: str,
        x_range: tuple,
        y_range: list,
        eff_lim: Optional[list],
        cv_share_range: Optional[list],
        norm_range: Optional[list],
        max_val_normalized_col: float,
        xlim_formation: tuple,
        c: Any,
    ) -> list:
        """Build info dicts for fullcell standard plots."""
        info_dicts = []
        capacity_unit = _capacity_unit(c, mode=y.split("_")[-1])
        ce_label = "Coulombic\nEfficiency (%)"
        capacity_label = f"Capacity\n({capacity_unit})"

        loss_label = f"Capacity\nRetention\n({capacity_unit})"
        if (
            config.fullcell_standard_normalization_type
            and config.fullcell_standard_normalization_factor is not None
        ):
            _norm_label = f"[{config.fullcell_standard_normalization_scaler:.1f}/{config.fullcell_standard_normalization_factor:.1f} {capacity_unit}]"
            loss_label = f"Capacity\nRetention (norm.)\n{_norm_label}"
        else:
            loss_label = f"Capacity\nRetention\n({capacity_unit})"

        cv_label = f"CV Capacity\n({capacity_unit})"

        if config.fullcell_standard_normalization_type is not False:
            cum_loss_info_range = norm_range or [
                0.0,
                max(
                    max_val_normalized_col,
                    config.fullcell_standard_normalization_scaler,
                ),
            ]
        else:
            cum_loss_info_range = norm_range or y_range

        cv_info = dict(
            title="",
            xlim=x_range,
            ylim=cv_share_range or y_range,
            row=3,
            col="standard",
            yticks=False,
            xticks=True,
        )
        cum_loss_info = dict(
            title="",
            xlim=x_range,
            ylim=cum_loss_info_range,
            row=2,
            col="standard",
            yticks=False,
            xticks=False,
        )
        capacity_info = dict(
            title="",
            xlim=x_range,
            ylim=y_range,
            row=1,
            col="standard",
            yticks=False,
            xticks=False,
        )
        ce_info = dict(
            title="",
            xlim=x_range,
            ylim=eff_lim,
            row=0,
            col="standard",
            yticks=False,
            xticks=False,
        )

        if not config.show_formation:
            cv_info["ylabel"] = cv_label
            cum_loss_info["ylabel"] = loss_label
            capacity_info["ylabel"] = capacity_label
            ce_info["ylabel"] = ce_label
            cv_info["yticks"] = True
            cum_loss_info["yticks"] = True
            capacity_info["yticks"] = True
            ce_info["yticks"] = True

        info_dicts.extend([cv_info, cum_loss_info, capacity_info, ce_info])

        if config.show_formation:
            info_dicts.extend(
                [
                    dict(
                        ylabel=cv_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=cv_share_range or y_range,
                        row=3,
                        col="formation",
                        yticks=True,
                        xticks=True,
                    ),
                    dict(
                        ylabel=loss_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=cum_loss_info_range,
                        row=2,
                        col="formation",
                        yticks=True,
                        xticks=False,
                    ),
                    dict(
                        ylabel=capacity_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=y_range,
                        row=1,
                        col="formation",
                        yticks=True,
                        xticks=False,
                    ),
                    dict(
                        ylabel=ce_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=eff_lim,
                        row=0,
                        col="formation",
                        yticks=True,
                        xticks=False,
                    ),
                ]
            )

        return info_dicts

    def _build_standard_info_dicts(
        self,
        config: Any,
        number_of_rows: int,
        x_range: tuple,
        y_range: list,
        xlim_formation: tuple,
        y_label: str,
        top_row_ylabel: Optional[str] = None,
    ) -> list:
        """Build info dicts for standard plots.

        ``top_row_ylabel`` (when given) overrides the y-axis label on row
        0 only; remaining rows keep ``y_label``. Used by ``*_with_rate``
        y-sets so the rate row shows "C-rate (1/h)" instead of the
        capacity label.
        """
        info_dicts = []
        is_multi_row = number_of_rows > 1

        if is_multi_row:
            last_row = number_of_rows - 1
            for i in range(number_of_rows):
                row_label = (
                    top_row_ylabel if (i == 0 and top_row_ylabel) else y_label
                )
                row_ylim = None if (i == 0 and top_row_ylabel) else y_range
                xticks = None if i == last_row else False
                info_dicts.append(
                    dict(
                        ylabel="" if config.show_formation else row_label,
                        title="",
                        xlim=x_range,
                        ylim=row_ylim,
                        row=i,
                        col="standard" if config.show_formation else None,
                        yticks=False if config.show_formation else None,
                        xticks=xticks,
                    )
                )
                if config.show_formation:
                    info_dicts.append(
                        dict(
                            ylabel=row_label,
                            title="",
                            xlim=xlim_formation,
                            ylim=row_ylim,
                            row=i,
                            col="formation",
                            yticks=None,
                            xticks=xticks,
                        )
                    )
        else:
            _r = 1 if config.split else None
            _d = dict(
                ylabel=y_label,
                title="",
                xlim=x_range,
                ylim=y_range,
                row=_r,
                col=None,
                yticks=None,
                xticks=None,
            )
            if config.show_formation:
                _d["col"] = "standard"
                _d["yticks"] = False
                _d["ylabel"] = ""
                info_dicts.append(
                    dict(
                        ylabel=y_label,
                        title="",
                        xlim=xlim_formation,
                        ylim=y_range,
                        row=_r,
                        col="formation",
                        yticks=None,
                        xticks=None,
                    )
                )
            info_dicts.append(_d)

        return info_dicts

    def _valid_number_or_none(self, x: float) -> Optional[float]:
        """Clean up a number (convert NaN and Inf to None)"""
        import numbers

        if isinstance(x, numbers.Number):
            if not (np.isnan(x) or np.isinf(x)):
                return x
        return None

    def _to_numbers_or_nones(self, x: list) -> list:
        """Clean up a list of numbers (convert NaN and Inf to None)"""
        return [self._valid_number_or_none(i) for i in x]

    def _clean_up_axis(self, fig, info_dicts=None, row_id="row", col_id="cycle_type"):
        """Clean up and configure axes based on info_dicts."""
        if info_dicts is None:
            return

        # Create a dictionary with keys the same as the axis titles
        info_dict = {}
        for info in info_dicts:
            if col_id is not None:
                if row_id is not None:
                    info_text = f"{row_id} = {info['row']} | {col_id} = {info['col']}"
                else:
                    info_text = f"{col_id} = {info['col']}"
            else:
                if row_id is not None:
                    info_text = f"{row_id} = {info['row']}"
                else:
                    info_text = "single axis"
            info_dict[info_text] = info

        # Iterate over the axes and set the properties
        for a in fig.get_axes():
            title_text = a.get_title()
            if row_id is None and col_id is None:
                axis_info = info_dict.get("single axis", None)
            else:
                axis_info = info_dict.get(title_text, None)
            if axis_info is None:
                continue

            if xlim := axis_info.get("xlim", None):
                a.set_xlim(self._to_numbers_or_nones(xlim))
            if ylim := axis_info.get("ylim", None):
                a.set_ylim(self._to_numbers_or_nones(ylim))

            if ylabel := axis_info.get("ylabel", None):
                a.set_ylabel(ylabel)
            a.set_title(axis_info.get("title", ""))
            xticks = axis_info.get("xticks", False)
            yticks = axis_info.get("yticks", False)

            if xticks is False:
                a.set_xticks([])
            if yticks is False:
                a.set_yticks([])

    def _convert_legend_labels(self, sns_fig):
        """Convert legend labels to nicer format."""
        legend = sns_fig.legend
        if legend is not None:
            for le in legend.get_texts():
                name = le.get_text()
                name = name.replace("_", " ").title()
                name = name.replace("Gravimetric", "Grav.")
                name = name.replace("Cv", "(CV)")
                name = name.replace("Non (CV)", "(without CV)")
                le.set_text(name)
            sns_fig.legend.set_title(None)

    def _render_cycles(self, frame: Any, spec: FigureSpec) -> Any:
        """Render voltage–capacity cycles figures.

        Mechanical port of ``plotutils._cycles_plotter_matplotlib``.
        """
        from cellpycore.config import CurveCols

        import matplotlib
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap, Normalize

        from cellpy.units import with_cellpy_unit

        ccols = CurveCols()
        extras = dict(spec.extras or {})
        c = extras.get("cell")
        if c is None:
            raise ValueError(
                "FigureSpec.extras['cell'] is required for cycles MatplotlibBackend.render"
            )

        form_cycles = extras.get("form_cycles")
        rest_cycles = extras.get("rest_cycles")
        if form_cycles is None or rest_cycles is None:
            raise ValueError(
                "FigureSpec.extras must include 'form_cycles' and 'rest_cycles'"
            )

        if _seaborn_available():
            import seaborn as sns

            seaborn_style_dict = extras.get("seaborn_style_dict") or {
                "axes.facecolor": extras.get("seaborn_facecolor", "#EAEAF2"),
                "axes.edgecolor": extras.get("seaborn_edgecolor", "black"),
            }
            sns.set_style(extras.get("seaborn_style", "dark"), seaborn_style_dict)
            sns.set_palette(extras.get("seaborn_palette", "deep"))
            sns.set_context(extras.get("seaborn_context", "notebook"))

        figsize = extras.get("figsize") or (6, 4)
        fig, ax = plt.subplots(1, 1, figsize=figsize)
        fig_width, _fig_height = figsize
        show_formation = bool(extras.get("show_formation", True))
        n_form_cycles = extras.get("n_form_cycles") or 0
        cbar_aspect = extras.get("cbar_aspect", 30)
        formation_colormap = extras.get("formation_colormap") or "autumn"
        colormap = extras.get("colormap") or "Blues_r"
        cut_colorbar = bool(extras.get("cut_colorbar", True))
        capacity_unit = extras.get("capacity_unit") or "-"
        capacity_label = extras.get("capacity_label") or f"Capacity ({capacity_unit})"
        voltage_label = extras.get("voltage_label") or with_cellpy_unit(
            "Voltage", "voltage", units=c.cellpy_units
        )
        x_range = extras.get("x_range")
        y_range = extras.get("y_range")

        if not form_cycles.empty and show_formation:
            if fig_width < 6:
                logger.critical(
                    "Warning: try setting the figsize to (6, 4) or larger for better visualization"
                )
            if fig_width > 8:
                logger.critical(
                    "Warning: try setting the figsize to (8, 4) or smaller for better visualization"
                )
            min_cycle = form_cycles[ccols.cycle_num].min()
            max_cycle = form_cycles[ccols.cycle_num].max()
            norm_formation = Normalize(vmin=min_cycle, vmax=max_cycle)
            cycle_sequence = np.arange(min_cycle, max_cycle + 1, 1)
            shrink = min(1.0, (1 / 8) * n_form_cycles)
            c_m_formation = ListedColormap(
                plt.get_cmap(formation_colormap, 2 * len(cycle_sequence))(
                    cycle_sequence
                )
            )
            s_m_formation = matplotlib.cm.ScalarMappable(
                cmap=c_m_formation, norm=norm_formation
            )
            for name, group in form_cycles.groupby(ccols.cycle_num):
                ax.plot(
                    group["capacity"],
                    group[ccols.potential],
                    lw=2,
                    color=s_m_formation.to_rgba(name),
                    label=f"Cycle {name}",
                )
            cbar_formation = fig.colorbar(
                s_m_formation,
                ax=ax,
                ticks=np.arange(min_cycle, max_cycle + 1, 1),
                shrink=shrink,
                aspect=cbar_aspect * shrink,
                location="right",
                anchor=(0.0, 0.0),
            )
            cbar_formation.set_label("Form. Cycle", rotation=270, labelpad=12)
        elif rest_cycles.empty:
            logger.warning(
                "cycles_plot: no non-formation cycles selected and formation "
                "cycles are hidden; nothing to draw (lower formation_cycles or "
                "set show_formation=True)"
            )

        # All selected cycles may be formation cycles (#1026); min()/max() on
        # an empty frame give NaN and np.arange(NaN, ...) raises.
        if not rest_cycles.empty:
            norm = Normalize(
                vmin=rest_cycles[ccols.cycle_num].min(),
                vmax=rest_cycles[ccols.cycle_num].max(),
            )
            if cut_colorbar:
                cycle_sequence = np.arange(
                    rest_cycles[ccols.cycle_num].min(),
                    rest_cycles[ccols.cycle_num].max() + 1,
                    1,
                )
                n = int(np.round(1.2 * rest_cycles[ccols.cycle_num].max()))
                c_m = ListedColormap(plt.get_cmap(colormap, n)(cycle_sequence))
            else:
                c_m = plt.get_cmap(colormap)

            s_m = matplotlib.cm.ScalarMappable(cmap=c_m, norm=norm)
            for name, group in rest_cycles.groupby(ccols.cycle_num):
                ax.plot(
                    group["capacity"],
                    group[ccols.potential],
                    lw=1,
                    color=s_m.to_rgba(name),
                    label=f"Cycle {name}",
                )
            cbar = fig.colorbar(
                s_m,
                ax=ax,
                label="Cycle",
                aspect=cbar_aspect,
                location="right",
            )
            cbar.set_label("Cycle", rotation=270, labelpad=12)

        ax.set_xlabel(capacity_label)
        ax.set_ylabel(voltage_label)
        ax.set_title(spec.title, loc="left", wrap=True)
        fig.tight_layout()
        if x_range:
            ax.set_xlim(x_range)
        if y_range:
            ax.set_ylim(y_range)
        return fig

    def _render_raw(self, frame: Any, spec: FigureSpec) -> Any:
        """Render raw time-series figures."""
        import matplotlib.pyplot as plt

        extras = dict(spec.extras or {})
        if extras.get("unsupported_plot_type"):
            return None

        kwargs = dict(extras.get("additional_kwargs") or {})
        x = extras["x"]
        x_label = extras.get("x_label") or (spec.x_axis.label or x)
        y = list(extras["y"])
        y_label = list(extras["y_label"])
        title = spec.title
        double_y = bool(extras.get("double_y", True))
        number_of_rows = len(y)
        xlim = kwargs.get("xlim")
        figsize = kwargs.pop("figsize", (10, 2 * number_of_rows))

        if _seaborn_available():
            import seaborn as sns

            if double_y:
                sns.set_style(kwargs.pop("style", "dark"))
            else:
                sns.set_style(kwargs.pop("style", "darkgrid"))

        if len(y) == 1:
            fig, ax = plt.subplots(figsize=figsize)
            ax.plot(frame[x], frame[y[0]])
            ax.set_xlabel(x_label)
            ax.set_ylabel(y_label[0])
            ax.set_title(title)
            ax.set_xlim(xlim)
            return fig

        if len(y) == 2 and double_y:
            fig, ax_v = plt.subplots(figsize=figsize)
            color = "tab:red"
            ax_v.set_xlabel(x_label)
            ax_v.set_ylabel(y_label[0], color=color)
            ax_v.plot(frame[x], frame[y[0]], label=y_label[0], color=color)
            ax_v.tick_params(axis="y", labelcolor=color)
            ax_c = ax_v.twinx()
            color = "tab:blue"
            ax_c.set_ylabel(y_label[1], color=color)
            ax_c.plot(frame[x], frame[y[1]], label=y_label[1], color=color)
            ax_c.tick_params(axis="y", labelcolor=color)
            ax_v.set_xlim(xlim)
            fig.tight_layout()
            return fig

        fig, axes = plt.subplots(
            nrows=number_of_rows, ncols=1, figsize=figsize, sharex=True
        )
        for i in range(number_of_rows):
            axes[i].plot(frame[x], frame[y[i]])
            axes[i].set_ylabel(y_label[i])
        axes[0].set_title(title)
        axes[0].set_xlim(xlim)
        axes[-1].set_xlabel(x_label)
        fig.align_ylabels()
        fig.tight_layout()
        return fig

    def _render_cycle_info(self, frame: Any, spec: FigureSpec) -> Any:
        """Render cycle-info overlay figures."""
        import itertools

        import matplotlib.pyplot as plt

        from cellpy.plotting.labels import quantity_label

        extras = dict(spec.extras or {})
        kwargs = dict(extras.get("additional_kwargs") or {})
        cycle = extras["cycle"]
        get_axes = bool(extras.get("get_axes", False))
        t_unit = extras["t_unit"]
        v_unit = extras["v_unit"]
        i_unit = extras["i_unit"]
        i_scaler = extras["i_scaler"]
        time_hdr = extras["time_hdr"]
        step_number_hdr = extras["step_number_hdr"]
        current_hdr = extras["current_hdr"]
        voltage_hdr = extras["voltage_hdr"]
        table = extras["steps"]
        step_hdr = extras["step_hdr"]

        span_colors = ["#4682B4", "#FFA07A"]
        voltage_color = "#008B8B"
        current_color = "#CD5C5C"
        all_steps = frame[step_number_hdr].unique()
        color = itertools.cycle(span_colors)

        fig = plt.figure(figsize=(20, 8))
        fig.suptitle(spec.title or f"Cycle: {cycle}")
        ax3 = plt.subplot2grid((8, 3), (0, 0), colspan=3, rowspan=1, fig=fig)
        ax4 = plt.subplot2grid((8, 3), (1, 0), colspan=3, rowspan=2, fig=fig)
        ax1 = plt.subplot2grid((8, 3), (3, 0), colspan=3, rowspan=5, fig=fig)
        ax2 = ax1.twinx()
        ax1.set_xlabel(spec.x_axis.label or quantity_label("time", t_unit))
        ax1.set_ylabel(
            (spec.panels[0].y_axis.label if spec.panels else quantity_label("voltage", v_unit)),
            color=voltage_color,
        )
        ax2.set_ylabel(quantity_label("current", i_unit), color=current_color)

        annotations_1 = []
        annotations_2 = []
        annotations_4 = []

        for s in all_steps:
            m = frame[step_number_hdr] == s
            c_vals = frame.loc[m, current_hdr]
            v_vals = frame.loc[m, voltage_hdr]
            t_vals = frame.loc[m, time_hdr]
            step_type, rate, current_max, dv, dc, d_discharge, d_charge = _get_step_info(
                table, cycle, s, step_hdr
            )
            if len(t_vals) > 1:
                fcolor = next(color)
                info_txt = f"{step_type}\ni = |{i_scaler * current_max:0.2f}| {i_unit}\n"
                info_txt += f"delta V = {dv:0.2f} %\ndelta i = {dc:0.2f} %\n"
                info_txt += f"delta C = {d_charge:0.2} %\ndelta DC = {d_discharge:0.2} %\n"
                for ax in [ax2, ax3, ax4]:
                    ax.axvspan(
                        t_vals.iloc[0], t_vals.iloc[-1], facecolor=fcolor, alpha=0.2
                    )
                ax1.plot(t_vals, v_vals, color=voltage_color, linewidth=3)
                ax2.plot(t_vals, c_vals, color=current_color, linewidth=3)
                annotations_1.append([f"{s}", t_vals.mean()])
                annotations_4.append([info_txt, t_vals.mean()])
            else:
                info_txt = f"{s}({step_type})"
                annotations_2.append([info_txt, t_vals.mean()])

        ax3.set_ylim(0, 1)
        for s in annotations_1:
            ax3.annotate(f"{s[0]}", (s[1], 0.2), ha="center")
        for s in annotations_2:
            ax3.annotate(f"{s[0]}", (s[1], 0.6), ha="center")
        for s in annotations_4:
            ax4.annotate(f"{s[0]}", (s[1], 0.0), ha="center")
        for ax in [ax3, ax4]:
            ax.axes.get_yaxis().set_visible(False)
            ax.axes.get_xaxis().set_visible(False)

        if x := kwargs.get("xlim"):
            ax1.set_xlim(x)
            ax2.set_xlim(x)
            ax3.set_xlim(x)
            ax4.set_xlim(x)

        if get_axes:
            return ax1, ax2, ax2, ax4
        return fig

    def _render_ica_dva(self, frame: Any, spec: FigureSpec) -> Any:
        """Render ICA (dQ/dV) or DVA (dV/dQ) figures.

        One series per ``(cycle, direction)``; color keyed by cycle. When both
        directions are overlaid (e.g. ``direction="both"``), linestyle is
        keyed by direction (``charge`` solid, ``discharge`` dotted — same
        convention as the collected ICA line plots, #821) so the two
        half-cycles stay distinguishable on a static export; a
        single-direction plot stays solid. Cycle legend vs colorbar via
        `cycle_legend`.
        """
        import matplotlib.pyplot as plt
        from matplotlib.colors import Normalize

        from cellpy.ica import DISCHARGE, ICA_COLS
        from cellpy.plotting.cycle_legend import (
            add_matplotlib_cycle_colorbar,
            pop_cycle_legend_options,
            resolve_cycle_legend_mode,
        )

        extras = dict(spec.extras or {})
        kwargs = dict(extras.get("additional_kwargs") or {})
        x_col = extras.get("x") or ICA_COLS.voltage
        y_col = extras.get("y") or ICA_COLS.dqdv
        x_label = extras.get("x_label") or (spec.x_axis.label or x_col)
        y_label = extras.get("y_label") or y_col
        colormap = extras.get("colormap") or "viridis"
        figsize = extras.get("figsize") or (6, 4)
        x_range = extras.get("x_range")
        y_range = extras.get("y_range")
        legend_opts = pop_cycle_legend_options(extras, kwargs)

        fig, ax = plt.subplots(1, 1, figsize=figsize)
        cycles = sorted(frame[ICA_COLS.cycle].unique())
        n_cycles = len(cycles)
        cmap = plt.get_cmap(colormap)
        if n_cycles == 1:
            norm = Normalize(vmin=cycles[0] - 0.5, vmax=cycles[0] + 0.5)
            cycle_to_color = {cycles[0]: cmap(0.5)}
        else:
            norm = Normalize(vmin=min(cycles), vmax=max(cycles))
            cycle_to_color = {cycle: cmap(norm(cycle)) for cycle in cycles}

        mode = resolve_cycle_legend_mode(n_cycles, **legend_opts)
        use_legend = mode == "legend"

        shown_cycles: set[Any] = set()
        # Only dash when both directions are actually overlaid (#862) — a
        # single-direction plot has nothing to disambiguate from.
        both_directions = frame[ICA_COLS.direction].nunique() > 1
        for (cycle, direction), group in frame.groupby(
            [ICA_COLS.cycle, ICA_COLS.direction], sort=True
        ):
            label = None
            if use_legend and cycle not in shown_cycles:
                label = str(cycle)
                shown_cycles.add(cycle)
            linestyle = ":" if both_directions and direction == DISCHARGE else "-"
            ax.plot(
                group[x_col],
                group[y_col],
                color=cycle_to_color[cycle],
                label=label,
                linewidth=1.5,
                linestyle=linestyle,
            )

        ax.set_xlabel(x_label)
        ax.set_ylabel(y_label)
        ax.set_title(spec.title)
        if x_range is not None:
            ax.set_xlim(x_range)
        if y_range is not None:
            ax.set_ylim(y_range)

        if use_legend and shown_cycles:
            ax.legend(title="cycle")
        elif n_cycles:
            add_matplotlib_cycle_colorbar(fig, ax, cmap=cmap, norm=norm)

        fig.tight_layout()
        return fig


def _get_step_info(table, cycle, step, step_hdr):
    """Step-table annotation values for cycle-info matplotlib render."""
    m_table = (table[step_hdr.cycle] == cycle) & (table[step_hdr.step] == step)
    c1, c2 = (
        table.loc[
            m_table,
            [step_hdr.stat("current", "min"), step_hdr.stat("current", "max")],
        ]
        .abs()
        .values[0]
    )
    d_voltage, d_current = table.loc[
        m_table, [step_hdr.stat("voltage", "delta"), step_hdr.stat("current", "delta")]
    ].values[0]
    d_discharge, d_charge = table.loc[
        m_table,
        [step_hdr.stat("discharge", "delta"), step_hdr.stat("charge", "delta")],
    ].values[0]
    current_max = (c1 + c2) / 2
    rate = table.loc[m_table, step_hdr.rate_avr].values[0]
    step_type = table.loc[m_table, step_hdr.type].values[0]
    return [step_type, rate, current_max, d_voltage, d_current, d_discharge, d_charge]

