"""Legend, marker, and axis-label helpers for plotting.

Legend/marker helpers existed in **three** places, under two naming conventions
(plotutils / collectors / the retired batch_plotters). The marker helpers were
functionally identical; the batch_plotters legend copy carried an extra
``inverted_mode`` that swaps group and sub-group. That copy is the one kept —
with ``inverted_mode=False`` as the default.

Axis labels for ``raw_plot`` / ``cycle_info_plot`` go through
`quantity_label` / `units_quantity_label` so those paths do not
hand-compose ``f"{name} ({unit})"`` strings.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from cellpy.parameters.internal_settings import get_headers_journal

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from cellpycore.units.spec import CellpyUnits

hdr_journal = get_headers_journal()
_DIRECTION_TOKENS = frozenset({"charge", "discharge"})


def quantity_label(name: str, unit: str) -> str:
    """Compose an axis label ``name (unit)``.

    Args:
        name: human-readable quantity name, e.g. ``"Voltage"``.
        unit: unit string already resolved for the plotted series.

    Returns:
        e.g. ``"Voltage (V)"``, ``"Time (hours)"``.
    """
    return f"{name} ({unit})"


def units_quantity_label(
    name: str,
    physical_property: str,
    mode: Optional[str] = None,
    *,
    units: Optional["CellpyUnits"] = None,
) -> str:
    """Axis label via `units_label`.

    Args:
        name: human-readable quantity name.
        physical_property: as `units_label`.
        mode: as `units_label`.
        units: unit spec for the series (e.g. ``cell.data.raw_units``).

    Returns:
        e.g. ``"Voltage (V)"``, ``"Charge capacity (Ah)"``.
    """
    from cellpy.units import with_cellpy_unit

    return with_cellpy_unit(name, physical_property, mode, units=units)


def remove_markers(trace):
    """Turn a plotly trace into a plain line."""
    trace.update(marker=None, mode="lines")
    return trace


def legend_replacer(trace, df, group_legends=True, inverted_mode=False):
    """Replace a ``"group,subgroup"`` legend label with the cell name.

    Plotly names a trace after the columns it was grouped by, so a batch figure
    ends up with legends like ``"2,1"``. This looks the pair up in the journal
    and substitutes the cell name, in the legend and in the hover text.

    ``direction="both"`` adds ``line_dash`` (#821). Plotly Express then
    names traces ``"group, direction, subgroup"`` (color, dash, symbol).
    Those three-part labels are accepted too (#983): the two integers look
    up the cell wherever the direction token sits; the visible title and
    mute group become the cell (direction stays in the dash style). The
    direction token is copied onto ``trace.meta["direction"]`` before the
    rename so later legend grouping can still tell charge from discharge.

    Args:
        trace: the plotly trace to update, in place.
        df: journal frame carrying group / sub-group / cell columns.
        group_legends: put every sub-group of a group in one legend entry.
            Ignored for three-part (direction-split) names — mute is per cell.
        inverted_mode: the two integer ids read ``"subgroup, group"`` rather
            than ``"group, subgroup"``.

    Returns:
        The trace, updated.
    """
    name = trace.name
    parts = [p.strip() for p in str(name).split(",")]
    ids: list[int] = []
    for part in parts:
        try:
            ids.append(int(part))
        except ValueError:
            continue
    if len(ids) != 2:
        # Not a grouped trace; leave it alone rather than guessing.
        logger.debug(
            "cannot replace the legend label %r: need two integer group ids "
            "(optionally with a direction token)",
            name,
        )
        return trace

    group, subgroup = ids
    if inverted_mode:
        group, subgroup = subgroup, group

    matches = df.loc[
        (df[hdr_journal.group] == group) & (df[hdr_journal.sub_group] == subgroup),
        "cell",
    ]
    if matches.empty:
        logger.debug(
            "cannot replace the legend label %r: no cell for group=%s subgroup=%s",
            name,
            group,
            subgroup,
        )
        return trace

    cell_label = matches.values[0]
    direction_split = len(parts) == 3
    updates = {
        "name": cell_label,
        "hovertemplate": f"{cell_label}<br>{trace.hovertemplate}",
    }
    direction = next((part for part in parts if part in _DIRECTION_TOKENS), "")
    if direction:
        meta = getattr(trace, "meta", None)
        merged = dict(meta) if isinstance(meta, dict) else {}
        merged["direction"] = direction
        updates["meta"] = merged
    if direction_split:
        updates["legendgroup"] = cell_label
        updates["legendgrouptitle_text"] = cell_label
    else:
        updates["legendgroup"] = group if group_legends else cell_label

    trace.update(**updates)
    return trace
