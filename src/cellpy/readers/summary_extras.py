"""Make the opt-in summary columns again after the summary is remade (#1433).

`CellpyCell.update` and `CellpyCell.append_raw` build a new summary, which has
only the standard columns. The functions here note which additions
(`CellpyCell.add_soc`, `CellpyCell.add_energy_columns`, ``cv_share``) the old summary had and
add them to the new one.
"""

from __future__ import annotations

import warnings


def optional_summary_columns(cell) -> dict:
    """The `add_soc` / `add_energy_columns` / ``cv_share`` additions the summary has now.

    Take this before the summary is remade, and give it to
    `remake_optional_summary_columns` afterwards. Maps ``"cv_share"``,
    ``"energy"`` and ``"soc"`` to the options used, or to ``None`` when they are not known
    (a cell read from a cellpy-file, which does not store them).
    """
    from cellpy.utils.energy import SUMMARY_ENERGY_COLUMNS
    from cellpy.utils.soc import SOC_END

    columns = getattr(cell.data.summary, "columns", ())
    options = getattr(cell.data, "summary_extra_options", None) or {}
    extras = {}
    if all(name in columns for name in SUMMARY_ENERGY_COLUMNS):
        extras["energy"] = options.get("energy")
    if cell.native_schema and cell.schema.summary.cv_share in columns:
        extras["cv_share"] = {}
    if SOC_END in columns:
        extras["soc"] = options.get("soc")
    return extras


def remake_optional_summary_columns(cell, extras: dict) -> None:
    """Add the columns of `optional_summary_columns` to a remade summary (#1433).

    A column group that cannot be made is left out with a warning: the
    refreshed raw, steps and summary are worth keeping without it.
    """
    for name, options in extras.items():
        if name == "cv_share":
            from cellpy.readers import summaries

            summaries.add_cv_share(cell, cell.data)
            continue
        method = {"energy": "add_energy_columns", "soc": "add_soc"}[name]
        if name == "energy" and getattr(cell.data, "raw_is_reduced", False):
            warnings.warn(
                "the energy columns were dropped: they need every raw row, and this append keeps only "
                "some in memory. Open the finished file and call add_energy_columns() again.",
                UserWarning,
                stacklevel=3,
            )
            continue
        if options is None:
            warnings.warn(
                f"the options of {method}() are not stored in cellpy-files; its columns are remade with "
                f"the default options. Call {method}() again if you used others.",
                UserWarning,
                stacklevel=3,
            )
            options = {}
        if options.get("exclude_step_types"):
            # The remade capacities include every step, and E/Q needs the same steps in both.
            warnings.warn(
                "exclude_step_types is not kept when the summary is refreshed from new raw rows: capacities "
                "and energies now include every step. Call make_summary() again with exclude_step_types.",
                UserWarning,
                stacklevel=3,
            )
            options = {**options, "exclude_step_types": None}
        try:
            getattr(cell, method)(**options)
        except Exception as exc:  # noqa: BLE001 - the refreshed frames are complete without the extras
            warnings.warn(f"could not remake the columns of {method}(): {exc}", UserWarning, stacklevel=3)
