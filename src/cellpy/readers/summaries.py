"""Make, refresh and extend the summary: the code behind ``CellpyCell.make_summary`` and ``refresh_after``.

Functions take the ``CellpyCell`` as their first argument; the class keeps thin
methods with the public signatures and docstrings (see also `cellpy.readers.slicing`).

The columns are computed in cellpy-core and in ``cellpy.utils`` (``soc``,
``step_ir``, ``energy`` and ``counter_resets``). This module finds the unit
factors and the absolute nominal capacity to hand over.

The cell is positional-only in functions that take ``**kwargs``.
"""

import copy
import logging
import time
import warnings
from typing import TYPE_CHECKING, Any, Optional, Union

import numpy as np
from cellpycore import units as core_units

import cellpy.config as config
from cellpy.exceptions import NoDataFound
from cellpy.readers import cell_metadata, summary_extras

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)

DIGITS_C_RATE = 5

# Meta fields that drive scaled / equivalent-cycle summary columns (not the
# base cycle-end summary from ``make_core_summary``). Used by apps after
# post-load edits (mass / area / nom-cap / cycle mode) — see ``refresh_after``.
# C-rates are current / absolute nominal capacity, so mass, area, and
# nominal_capacity refreshes recompute them from the step table.
_C_RATE_REFRESH_FIELDS = frozenset({"mass", "active_electrode_area", "nominal_capacity"})
SUMMARY_META_DEPENDENCIES = {
    "mass": {
        "affects": ("*_gravimetric", "charge_c_rate", "discharge_c_rate"),
        "notes": (
            "Gravimetric specific columns are absolute × (mass conversion factor). "
            "When nominal capacity is gravimetric, mass also rescales C-rates. "
            "Call refresh_after(('mass',)) after changing mass."
        ),
    },
    "active_electrode_area": {
        "affects": ("*_areal", "charge_c_rate", "discharge_c_rate"),
        "notes": (
            "Areal specific columns are absolute × (area conversion factor). "
            "When nominal capacity is areal, area also rescales C-rates. "
            "Call refresh_after(('active_electrode_area',)) after changing area."
        ),
    },
    "nominal_capacity": {
        "affects": (
            "normalized_cycle_index",
            "equivalent_full_cycles",
            "test_cumulated_capacity_throughput",
            "charge_c_rate",
            "discharge_c_rate",
            "soc_start",
            "soc_end",
            "ah_balance_start",
            "ah_balance_end",
            "ah_balance_max",
            "ah_balance_min",
            "ah_balance_reanchor_offset",
        ),
        "notes": (
            "Absolute nominal capacity rescales equivalent-cycle / EFC columns "
            "and recomputes charge_c_rate / discharge_c_rate from step current. "
            "Opt-in SOC / Ah-balance columns (from add_soc) are rebuilt when "
            "already present. "
            "Call refresh_after(('nominal_capacity',)) after changing it."
        ),
    },
    "cycle_mode": {
        "affects": (
            "normalized_cycle_index",
            "equivalent_full_cycles",
        ),
        "notes": (
            "Inverted (anode) cycle_mode selects discharge vs charge capacity "
            "when deriving equivalent-cycle columns. Plot charge/discharge "
            "interpretation also depends on cycle_mode."
        ),
    },
}

_SUMMARY_META_FIELD_ALIASES = {
    "mass": "mass",
    "active_mass": "mass",
    "active_electrode_area": "active_electrode_area",
    "area": "active_electrode_area",
    "nominal_capacity": "nominal_capacity",
    "nom_cap": "nominal_capacity",
    "cycle_mode": "cycle_mode",
}


def normalize_summary_meta_fields(fields=None):
    """Normalize meta field names for ``SUMMARY_META_DEPENDENCIES`` / ``refresh_after``.

    Args:
        fields: One field name, an iterable of names, or ``None`` (all keys).

    Returns:
        tuple: Canonical field names in stable order.

    Raises:
        ValueError: If a name is not a known meta field / alias.
    """
    if fields is None:
        return tuple(SUMMARY_META_DEPENDENCIES.keys())
    if isinstance(fields, str):
        fields = (fields,)
    seen = []
    for raw in fields:
        key = _SUMMARY_META_FIELD_ALIASES.get(str(raw).strip().lower())
        if key is None:
            known = ", ".join(sorted(_SUMMARY_META_FIELD_ALIASES))
            raise ValueError(f"Unknown summary meta field {raw!r}. Expected one of: {known}")
        if key not in seen:
            seen.append(key)
    return tuple(seen)


def make_summary(
    cell: "CellpyCell",
    /,
    find_ir=False,
    calculate_ir=False,
    calculate_energy=False,
    calculate_cv_share=None,
    find_end_voltage=True,
    use_cellpy_stat_file=None,
    ensure_step_table=True,
    remove_duplicates=True,
    normalization_cycles=None,
    nom_cap=None,
    nom_cap_specifics=None,
    create_copy=False,
    exclude_step_types=None,
    **kwargs,
):
    """See ``CellpyCell.make_summary``."""
    # TODO: @jepe  - make it is possible to update only new data by implementing
    #  from_cycle (only calculate summary from a given cycle number).
    #  Probably best to keep the old summary and make
    #  a new one for the rest, then use pandas.concat to merge them.
    #  Might have to create the cumulative cols etc after merging?

    # first - check if we need some "instrument-specific" prms
    if ensure_step_table is None:
        ensure_step_table = cell.ensure_step_table

    if use_cellpy_stat_file is None:
        use_cellpy_stat_file = config.reader.use_cellpy_stat_file
        logger.debug("using use_cellpy_stat_file from prms")
        logger.debug(f"use_cellpy_stat_file: {use_cellpy_stat_file}")

    txt = "creating summary for file "
    try:
        test = cell.data
    except NoDataFound:
        logger.info("Empty test (no data found)")
        return

    cell_metadata.guard_mixed_cycle_modes(cell)

    if isinstance(test.loaded_from, (list, tuple)):
        for f in test.loaded_from:
            txt += f"{f}\n"
    else:
        txt += str(test.loaded_from)

    logger.debug(txt)

    data = _make_summary(
        cell,
        find_ir=find_ir,
        calculate_ir=calculate_ir,
        calculate_energy=calculate_energy,
        calculate_cv_share=calculate_cv_share,
        find_end_voltage=find_end_voltage,
        use_cellpy_stat_file=use_cellpy_stat_file,
        ensure_step_table=ensure_step_table,
        remove_duplicates=remove_duplicates,
        normalization_cycles=normalization_cycles,
        nom_cap=nom_cap,
        nom_cap_specifics=nom_cap_specifics,
        create_copy=create_copy,
        exclude_step_types=exclude_step_types,
        **kwargs,
    )
    if create_copy:
        other = copy.deepcopy(cell)
        other.data = data
        return other
    else:
        # TODO: check if anything is using this feature (returning the cell), if not, remove it.
        return cell


def _make_summary(
    cell: "CellpyCell",
    /,
    mass=None,
    nom_cap=None,
    nom_cap_specifics=None,
    update_mass=False,
    select_columns=True,
    find_ir=True,
    calculate_ir=False,
    calculate_energy=False,
    calculate_cv_share=None,
    find_end_voltage=False,
    ensure_step_table=True,
    remove_duplicates=True,
    sort_my_columns=True,
    use_cellpy_stat_file=False,
    normalization_cycles=None,
    create_copy=True,
    exclude_step_types=None,
    **kwargs,
):
    # ---------------- discharge loss --------------------------------------
    # Assume that both charge and discharge is defined as positive.
    # The gain for cycle n (compared to cycle n-1)
    # is then cap[n] - cap[n-1]. The loss is the negative of gain.
    # discharge loss = discharge_cap[n-1] - discharge_cap[n]

    # ---------------- charge loss -----------------------------------------
    # charge loss = charge_cap[n-1] - charge_cap[n]

    # --------- shifted capacities ------------------------------------------
    #  as defined by J. Dahn et al.
    # Note! Should double-check this (including checking
    # if it is valid in cathode mode).

    # --------- relative irreversible capacities -----------------------------
    #  as defined by Gauthier et al.
    # RIC = discharge_cap[n-1] - charge_cap[n] /  charge_cap[n-1]
    # RIC_SEI = discharge_cap[n] - charge_cap[n-1] / charge_cap[n-1]
    # RIC_disconnect = charge_cap[n-1] - charge_cap[n] / charge_cap[n-1]

    # --------- notes --------------------------------------------------------
    # @jepe 2022.09.11: trying to use .assign from now on
    #   as it is recommended (but this will likely increase memory usage)

    for k in kwargs:
        if cell_type := kwargs.get("cell_type", None):
            cell.cycle_mode = cell_type.lower()
        else:
            warnings.warn(f"Unknown keyword argument: {k}", stacklevel=4)

    specifics = ["gravimetric", "areal", "absolute"]
    # Polars Phase A (#457): keys live in columns, never in an index.
    cycle_index_as_index = False
    time_00 = time.time()
    logger.debug("start making summary")

    if create_copy:
        data = copy.deepcopy(cell.data)
    else:
        data = cell.data

    if mass and update_mass:
        data.mass = mass

    if use_cellpy_stat_file:
        warnings.warn("using cellpy 'statfile' - this feature is not properly supported anymore", stacklevel=4)

    if nom_cap is None:
        nom_cap = data.nom_cap

    logger.info(f"Using the following nominal capacity: {nom_cap}")

    # cellpy has historically assumed that the nominal capacity (nom_cap) is specific gravimetric
    # (i.e. in units of for example mAh/g), but now we need it in absolute units (e.g. Ah). The plan
    # is to set stuff like this during initiation of the cell (but not yet)

    nom_cap_abs = absolute_nominal_capacity(cell, data, nom_cap=nom_cap, nom_cap_specifics=nom_cap_specifics, mass=mass)

    # ensuring that a step table exists:
    if ensure_step_table:
        logger.debug("ensuring existence of step-table")
        if not data.has_steps:
            logger.debug("dataset.step_table_made is not True")
            logger.info("running make_step_table")

            # update nom_cap in case it is given as argument to make_summary:
            data.nom_cap = nom_cap
            cell.make_step_table()

    if not cell.data.raw.index.is_unique:
        warnings.warn(f"{cell.cell_name}: index is not unique for raw data", stacklevel=4)
        if remove_duplicates:
            logger.debug("removing duplicates before making summary")
            cell.data.raw = cell.data.raw[~cell.data.raw.index.duplicated(keep="first")]
        else:
            warnings.warn(
                "You should remove the duplicates before making summary. For example using"
                "c.data.raw = c.data.raw[~raw.index.duplicated(keep='first')]",
                stacklevel=4,
            )

    # cellpy-core seam: delegate the per-cycle summary pipeline to the ds.
    # ``make_core_summary`` builds the base summary (cycle-end selection +
    # index reset + column pruning) and the absolute / IR / end-voltage /
    # C-rate columns; ``add_scaled_summary_columns`` adds the meta-dependent
    # (equivalent-cycle and gravimetric/areal/absolute) columns. cellpy keeps
    # the nominal-capacity resolution, step-table/dedup handling above and
    # the column sort / index post-processing below.
    # cellpy-core takes unit conversions by value: cellpy (the consumer, which
    # owns cellpy_units and pint) computes the factors and passes them in, so
    # the core summary engine needs no pint.
    current_conversion_factor = core_units.calculate_current_conversion_factor(
        data.raw_units["current"], to_units=cell.cellpy_units
    )
    specific_conversion_factors = {
        mode: cell.get_converter_to_specific(dataset=data, mode=mode, to_units=cell.cellpy_units) for mode in specifics
    }
    data = cell.core.make_core_summary(
        data,
        find_ir=find_ir,
        find_end_voltage=find_end_voltage,
        select_columns=select_columns,
        current_conversion_factor=current_conversion_factor,
        exclude_step_types=exclude_step_types,
    )
    data = cell.core.add_scaled_summary_columns(
        data,
        nom_cap_abs=nom_cap_abs,
        normalization_cycles=normalization_cycles,
        specifics=specifics,
        specific_conversion_factors=specific_conversion_factors,
    )
    if calculate_ir:
        from cellpy.utils.step_ir import add_step_ir_frames

        data.steps, data.summary = add_step_ir_frames(data.steps, data.summary, **_step_ir_scales(cell))
    if data.cccv_split if calculate_cv_share is None else calculate_cv_share:
        add_cv_share(cell, data)
    if calculate_energy:
        data.summary, _ = _energy_frames(cell, data, exclude_step_types=exclude_step_types)

    if sort_my_columns:
        if cell.native_schema:
            # #511 opt-in: the legacy first-column names do not exist on the
            # native summary; keep the engine's column order.
            logger.debug("native path: skipping legacy column sort")
        else:
            logger.debug("sorting columns")
            new_first_col_list = [
                "date_time",
                cell.schema.raw.test_time,
                cell.schema.raw.datapoint_num,
                cell.schema.raw.cycle_num,
            ]
            data.summary = cell.set_col_first(data.summary, new_first_col_list)

    if cycle_index_as_index:
        index_col = cell.schema.summary.cycle_num
        try:
            data.summary.set_index(index_col, inplace=True)
        except KeyError:
            logger.debug("Setting cycle_index as index failed")

    logger.debug(f"(dt: {(time.time() - time_00):4.2f}s)")
    return data


def add_cv_share(cell: "CellpyCell", data) -> None:
    """Add ``cv_share`` to the summary of ``data``, read from its step table."""
    import polars as pl
    from cellpycore import summarizers
    from cellpycore.cell_core import Data as CoreData

    if not cell.native_schema:
        raise ValueError("cv_share needs a native-schema cell (the cellpy 2 default)")
    column = cell.schema.summary.cv_share
    core_data = CoreData()
    core_data.steps = pl.from_pandas(data.steps)
    core_data.summary = pl.from_pandas(data.summary)
    summary: Any = summarizers.cv_share_to_summary(core_data, schema=cell.core.schema).summary
    data.summary = data.summary.assign(**{column: summary[column].to_numpy()})


def absolute_nominal_capacity(cell: "CellpyCell", data, nom_cap=None, nom_cap_specifics=None, mass=None):
    """Absolute nominal capacity (Ah) for the C-rates and the equivalent cycles.

    The only place where it is worked out. Values that are not given are
    taken from ``data`` and the cell; a missing mass counts as 1.0 and
    missing specifics as gravimetric.

    Raises:
        ValueError: for unknown ``nom_cap_specifics``.
        NotImplementedError: for volumetric ones.
    """
    if nom_cap_specifics is None:
        nom_cap_specifics = cell.nom_cap_specifics
    if nom_cap_specifics is None:
        nom_cap_specifics = "gravimetric"
    if nom_cap is None:
        nom_cap = data.nom_cap
    if nom_cap_specifics == "gravimetric":
        specific = mass or data.mass or 1.0
    elif nom_cap_specifics == "areal":
        specific = data.active_electrode_area
    elif nom_cap_specifics in ("absolute", "volumetric"):
        specific = 1.0
    else:
        raise ValueError(f"Unknown nom_cap_specifics: {nom_cap_specifics!r}")
    return cell.nominal_capacity_as_absolute(nom_cap, specific, nom_cap_specifics)


def refresh_after(cell: "CellpyCell", /, fields=None, **kwargs):
    """See ``CellpyCell.refresh_after``."""
    normalized = normalize_summary_meta_fields(fields)
    try:
        data = cell.data
    except NoDataFound:
        logger.info("Empty test (no data found)")
        return cell

    summary = getattr(data, "summary", None)
    if summary is None or getattr(summary, "empty", False):
        return cell.make_summary(**kwargs)

    refresh_scaled_summary_columns(
        cell,
        normalization_cycles=kwargs.get("normalization_cycles"),
        nom_cap=kwargs.get("nom_cap"),
        nom_cap_specifics=kwargs.get("nom_cap_specifics"),
        refresh_soc=False,
    )
    if _C_RATE_REFRESH_FIELDS.intersection(normalized):
        _refresh_c_rates(cell)
    # After the C-rates: an RPT re-anchor re-matches on step c_rate (#1276).
    _refresh_soc_columns_if_present(cell)
    return cell


def refresh_scaled_summary_columns(
    cell: "CellpyCell",
    normalization_cycles=None,
    nom_cap=None,
    nom_cap_specifics=None,
    refresh_soc=True,
):
    """Recompute meta-dependent summary columns in place."""
    cell_metadata.guard_mixed_cycle_modes(cell)
    data = cell.data
    specifics = ["gravimetric", "areal", "absolute"]
    nom_cap_abs = absolute_nominal_capacity(cell, data, nom_cap=nom_cap, nom_cap_specifics=nom_cap_specifics)
    specific_conversion_factors = {
        mode: cell.get_converter_to_specific(dataset=data, mode=mode, to_units=cell.cellpy_units) for mode in specifics
    }
    data = cell.core.add_scaled_summary_columns(
        data,
        nom_cap_abs=nom_cap_abs,
        normalization_cycles=normalization_cycles,
        specifics=specifics,
        specific_conversion_factors=specific_conversion_factors,
    )
    cell.data = data
    if refresh_soc:
        _refresh_soc_columns_if_present(cell)
    _refresh_step_ir_if_present(cell)
    return data


def _refresh_step_ir_if_present(cell: "CellpyCell"):
    """Rebuild opt-in step-jump IR columns when the step table already has them."""
    from cellpy.utils.step_ir import STEP_IR_START

    steps = getattr(cell.data, "steps", None)
    if steps is None or getattr(steps, "empty", True):
        return
    if STEP_IR_START not in getattr(steps, "columns", ()):
        return
    try:
        cell.add_step_ir()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("refresh_after: could not rebuild step IR columns: %s", exc)


def _refresh_soc_columns_if_present(cell: "CellpyCell"):
    """Rebuild opt-in SOC columns after nom_cap / summary scale changes."""
    from cellpy.utils import soc as soc_mod

    summary = getattr(cell.data, "summary", None)
    if summary is None or getattr(summary, "empty", True):
        return
    if soc_mod.SOC_END not in summary.columns:
        return
    meta = getattr(cell.data, "meta_test_dependent", None)
    anchor: str | float = soc_mod.ANCHOR_FIRST_FULL_STATE
    carry = False
    kwargs: dict[str, Any] = {}
    if meta is not None:
        stored = getattr(meta, soc_mod.SOC_META_ANCHOR, None)
        if stored:
            # Stored value may be a resolved label like
            # "first_full_state:cycle_row=1:target_ah=0"; keep the policy name.
            # A numeric anchor is stored as "explicit:<Ah>": rebuild the number.
            policy, _, rest = str(stored).partition(":")
            anchor = policy
            if policy == soc_mod.ANCHOR_EXPLICIT_PREFIX:
                try:
                    anchor = float(rest)
                except ValueError:
                    logger.warning(
                        "refresh_after: unreadable numeric SOC anchor %r; using %s",
                        stored,
                        soc_mod.ANCHOR_FIRST_FULL_STATE,
                    )
                    anchor = soc_mod.ANCHOR_FIRST_FULL_STATE
        stored_carry = getattr(meta, soc_mod.SOC_META_CARRY, None)
        if isinstance(stored_carry, bool):
            carry = stored_carry
        stored_reanchor = getattr(meta, soc_mod.SOC_META_REANCHOR, None)
        if stored_reanchor:
            kwargs["reanchor"] = soc_mod.ReanchorSettings.from_json(str(stored_reanchor))
        stored_order = getattr(meta, soc_mod.SOC_META_CYCLE_ORDER, None)
        if isinstance(stored_order, str) and stored_order:
            kwargs["cycle_order"] = stored_order
        stored_fraction = getattr(meta, soc_mod.SOC_META_DEEP_FRACTION, None)
        if isinstance(stored_fraction, (int, float)) and not isinstance(stored_fraction, bool):
            kwargs["deep_discharge_fraction"] = float(stored_fraction)
    try:
        cell.add_soc(anchor=anchor, carry_across_tests=carry, **kwargs)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("refresh_after: could not rebuild SOC columns: %s", exc)


def _refresh_c_rates(cell: "CellpyCell"):
    """Recompute step and summary C-rates from the current absolute capacity.

    Matches ``make_summary``: step ``c_rate`` is
    ``abs(round(current_mean / nom_cap_abs, DIGITS_C_RATE))``, and the
    summary charge / discharge columns take the first step of that type
    in each cycle, scaled by the raw-current → cellpy-current factor.
    The summary copy does not divide by nominal capacity again.
    """
    data = cell.data
    steps = getattr(data, "steps", None)
    summary = getattr(data, "summary", None)
    if steps is None or summary is None:
        return data
    if getattr(steps, "empty", True) or getattr(summary, "empty", True):
        return data

    sh = cell.schema.steps
    ch = cell.schema.summary
    try:
        current_col = sh.current_mean
        rate_col = sh.c_rate
        type_col = sh.step_type
        step_cycle = sh.cycle_num
    except AttributeError:
        logger.debug("refresh_after: step schema has no C-rate columns")
        return data
    if current_col not in steps.columns or type_col not in steps.columns:
        logger.debug(
            "refresh_after: steps missing %s or %s; skipping C-rate refresh",
            current_col,
            type_col,
        )
        return data

    nom_cap_abs = absolute_nominal_capacity(cell, data)
    if nom_cap_abs in (None, 0) or not np.isfinite(nom_cap_abs):
        logger.warning(
            "refresh_after: absolute nominal capacity is %r; skipping C-rate refresh",
            nom_cap_abs,
        )
        return data

    steps[rate_col] = (steps[current_col] / nom_cap_abs).round(DIGITS_C_RATE).abs()

    try:
        raw_current = data.raw_units["current"]
    except (KeyError, TypeError):
        raw_current = None
    if raw_current:
        factor = core_units.calculate_current_conversion_factor(raw_current, to_units=cell.cellpy_units)
    else:
        factor = 1.0

    step_keys = [step_cycle]
    summary_keys = [ch.cycle_num]
    if sh.test_id in steps.columns and ch.test_id in summary.columns:
        step_keys = [sh.test_id, step_cycle]
        summary_keys = [ch.test_id, ch.cycle_num]

    for step_type, out_name in (
        ("charge", ch.charge_c_rate),
        ("discharge", ch.discharge_c_rate),
    ):
        if out_name not in summary.columns:
            continue
        subset = steps.loc[steps[type_col] == step_type]
        if subset.empty:
            summary[out_name] = np.nan
            continue
        first = subset.drop_duplicates(subset=step_keys, keep="first")
        if len(summary_keys) == 1:
            lookup = first.set_index(step_keys[0])[rate_col].to_dict()
            mapped = summary[summary_keys[0]].map(lookup).to_numpy()
        else:
            lookup = first.set_index(step_keys)[rate_col].to_dict()
            keys = list(zip(*(summary[key].tolist() for key in summary_keys), strict=True))
            mapped = np.array([lookup.get(key, np.nan) for key in keys], dtype=float)
        summary[out_name] = mapped * factor
    return data


def add_step_ir(cell: "CellpyCell") -> "CellpyCell":
    """See ``CellpyCell.add_step_ir``."""
    from cellpy.utils.step_ir import add_step_ir_frames

    try:
        data = cell.data
    except NoDataFound:
        logger.info("add_step_ir: empty test (no data found)")
        return cell

    steps = getattr(data, "steps", None)
    summary = getattr(data, "summary", None)
    data.steps, data.summary = add_step_ir_frames(steps, summary, **_step_ir_scales(cell))
    logger.debug("add_step_ir: wrote step-jump IR columns")
    return cell


def _step_ir_scales(cell: "CellpyCell") -> dict:
    """Factors from the step table's raw potential and current to V and A.

    The step table keeps the tester's raw units, so the step-jump IR
    needs these to come out in ohms for every loader (#1289).
    """
    return {
        "voltage_scale": cell.unit_scaler_from_raw("V", "voltage"),
        "current_scale": cell.unit_scaler_from_raw("A", "current"),
    }


def add_energy_columns(cell: "CellpyCell", exclude_step_types=None, max_dt=None) -> "CellpyCell":
    """See ``CellpyCell.add_energy_columns``."""
    try:
        data = cell.data
    except NoDataFound:
        logger.info("add_energy_columns: empty test (no data found)")
        return cell
    data.summary, _ = _energy_frames(cell, data, exclude_step_types=exclude_step_types, max_dt=max_dt)
    return cell


def _energy_frames(cell: "CellpyCell", data, exclude_step_types=None, max_dt=None):
    from cellpy.utils.energy import DEFAULT_MAX_DT, add_energy_frames

    summary, source = add_energy_frames(
        data.raw,
        getattr(data, "steps", None),
        data.summary,
        charge_to_ah=cell.unit_scaler_from_raw("Ah", "charge"),
        energy_to_wh=cell.unit_scaler_from_raw("Wh", "energy"),
        voltage_to_v=cell.unit_scaler_from_raw("V", "voltage"),
        current_to_a=cell.unit_scaler_from_raw("A", "current"),
        time_to_s=cell.unit_scaler_from_raw("s", "time"),
        exclude_step_types=exclude_step_types,
        max_dt=DEFAULT_MAX_DT if max_dt is None else max_dt,
    )
    logger.info(f"energy columns: computed from the raw {source}")
    data.summary_extra_options["energy"] = {"exclude_step_types": exclude_step_types, "max_dt": max_dt}
    return summary, source


def reset_counters_at(
    cell: "CellpyCell",
    cuts,
    columns=("discharge",),
    refresh=True,
    summary_kwargs=None,
) -> "CellpyCell":
    """See ``CellpyCell.reset_counters_at``."""
    from cellpy.utils.counter_resets import make_cuts

    return _apply_cuts(cell, make_cuts(cuts, columns), refresh=refresh, summary_kwargs=summary_kwargs)


def apply_counter_resets(cell: "CellpyCell", records, refresh=True, summary_kwargs=None) -> "CellpyCell":
    """See ``CellpyCell.apply_counter_resets``."""
    from cellpy.utils.counter_resets import CounterCut

    cuts = [CounterCut.from_record(record) for record in records]
    return _apply_cuts(cell, cuts, refresh=refresh, summary_kwargs=summary_kwargs)


def _apply_cuts(cell: "CellpyCell", cuts, refresh, summary_kwargs) -> "CellpyCell":
    from cellpy.readers import curation
    from cellpy.utils.counter_resets import reset_counters_frame, warn_about_changes

    if not cuts:
        return cell
    data = cell.data
    curation.refuse_cleaned(data, "resetting counters")
    data.raw, report = reset_counters_frame(data.raw, cuts)
    data.counter_resets = list(data.counter_resets or []) + [cut.to_record() for cut in cuts]
    warn_about_changes(report, stacklevel=5)
    if refresh:
        cell.make_step_table()
        cell.make_summary(**(summary_kwargs or {}))
    return cell


def add_soc(
    cell: "CellpyCell",
    *,
    reference: str = "nominal",
    anchor: Optional[Union[str, float]] = None,
    deep_discharge_fraction: float = 0.85,
    cycle_order: str = "discharge_then_charge",
    nom_cap: Optional[float] = None,
    nom_cap_specifics: Optional[str] = None,
    carry_across_tests: bool = False,
    reanchor=None,
    reanchor_state: Optional[str] = None,
    reanchor_fraction: float = 0.85,
    reanchor_reference: str = "nominal",
    reanchor_window: int = 3,
    reanchor_min_gap: int = 1,
    reanchor_rpt_role: str = "capacity",
) -> "CellpyCell":
    """See ``CellpyCell.add_soc``."""
    # As given, so that update() can make the columns again (#1433). Must be the first line.
    options = {name: value for name, value in locals().items() if name != "cell"}

    from cellpy.utils import soc as soc_mod

    if reference != "nominal":
        raise ValueError(f"add_soc: only reference='nominal' is supported in this MVP " f"(got {reference!r})")

    try:
        data = cell.data
    except NoDataFound:
        logger.info("add_soc: empty test (no data found)")
        return cell

    summary = getattr(data, "summary", None)
    if summary is None or getattr(summary, "empty", True):
        raise ValueError("add_soc: summary is empty; run make_summary() first")

    nom_cap_abs = absolute_nominal_capacity(cell, data, nom_cap=nom_cap, nom_cap_specifics=nom_cap_specifics)
    if nom_cap_abs is None or not np.isfinite(nom_cap_abs) or nom_cap_abs <= 0:
        raise ValueError(f"add_soc: need a positive absolute nominal capacity " f"(got {nom_cap_abs!r})")

    # Summary base capacities are in raw charge units; Ah-balance columns
    # are always Ah. nom_cap_abs from cellpy is in the same capacity unit
    # family as the frames being divided for EFC — convert both to Ah.
    raw_charge_unit = getattr(data.raw_units, "charge", None) or data.raw_units.get("charge", "Ah")
    to_ah = cell.unit_scaler_from_raw("Ah", "charge")
    # unit_scaler_from_raw(target, property) scales FROM raw TO target.
    # Capacities (raw units) * to_ah → Ah. nom_cap_abs is already in the
    # unit used with those capacities for EFC (typically raw charge unit
    # when nom_cap_specifics='absolute' with matching units). Scale nom
    # the same way as the capacity columns.
    nom_cap_ah = float(nom_cap_abs) * float(to_ah)

    cyc = cell.schema.summary
    charge_col = cyc.charge_capacity
    discharge_col = cyc.discharge_capacity
    test_id_col = getattr(cyc, "test_id", "test_id")

    # Cycle index may be the DataFrame index after make_summary.
    working = summary
    index_is_cycle = cyc.cycle_num not in summary.columns
    if index_is_cycle:
        working = summary.reset_index()

    settings = soc_mod.resolve_reanchor(
        reanchor,
        state=reanchor_state,
        fraction=reanchor_fraction,
        reference=reanchor_reference,
        window=reanchor_window,
        min_gap=reanchor_min_gap,
        rpt_role=reanchor_rpt_role,
    )
    summary_reanchor = settings
    if settings is not None and settings.mode == soc_mod.REANCHOR_RPT:
        if nom_cap is not None or nom_cap_specifics is not None:
            cell_nom = absolute_nominal_capacity(cell, data)
            if cell_nom is None or not np.isclose(float(cell_nom), float(nom_cap_abs)):
                warnings.warn(
                    "add_soc: the RPT recipe is matched on step c_rate from the cell's "
                    f"nominal capacity ({cell_nom!r}), but SoC uses nom_cap={nom_cap_abs!r}. "
                    "Set the nominal capacity on the cell and refresh_after('nominal_capacity') "
                    "so both use the same value.",
                    UserWarning,
                    stacklevel=3,
                )
        import dataclasses

        summary_reanchor = dataclasses.replace(
            settings,
            mode=soc_mod.REANCHOR_EXPLICIT,
            pairs=_soc_rpt_pairs(cell, settings),
        )

    updated = soc_mod.add_soc_to_summary(
        working,
        nom_cap_ah=nom_cap_ah,
        charge_col=charge_col,
        discharge_col=discharge_col,
        test_id_col=test_id_col,
        anchor=anchor,
        deep_discharge_fraction=deep_discharge_fraction,
        to_ah_factor=to_ah,
        cycle_order=cycle_order,
        carry_across_tests=carry_across_tests,
        reanchor=summary_reanchor,
        cycle_col=cyc.cycle_num,
    )

    if index_is_cycle and cyc.cycle_num in updated.columns:
        updated = updated.set_index(cyc.cycle_num)
        # Drop a leftover index column name clash if reset_index named it.
        if updated.index.name == cyc.cycle_num and cyc.cycle_num in updated.columns:
            updated = updated.drop(columns=[cyc.cycle_num])

    data.summary = updated
    data.summary_extra_options["soc"] = options

    # Record how SOC was derived (best-effort; meta box may be a plain object).
    resolved_anchor = updated.attrs.get(
        "soc_anchor_resolved",
        soc_mod._resolve_anchor_name(anchor),
    )
    meta = getattr(data, "meta_test_dependent", None)
    if meta is not None:
        try:
            setattr(meta, soc_mod.SOC_META_REFERENCE, "nominal")
            setattr(meta, soc_mod.SOC_META_ANCHOR, resolved_anchor)
            setattr(meta, soc_mod.SOC_META_NOM_CAP_AH, nom_cap_ah)
            setattr(meta, soc_mod.SOC_META_CARRY, bool(carry_across_tests))
            setattr(meta, soc_mod.SOC_META_REANCHOR, settings.to_json() if settings else None)
            setattr(meta, soc_mod.SOC_META_CYCLE_ORDER, cycle_order)
            setattr(meta, soc_mod.SOC_META_DEEP_FRACTION, float(deep_discharge_fraction))
        except Exception:
            logger.debug("add_soc: could not store SOC meta on cell", exc_info=True)

    logger.debug(
        "add_soc: added %s (nom_cap_ah=%s, raw_charge_unit=%s, anchor=%s, " "carry_across_tests=%s, reanchor=%s)",
        list(soc_mod.SOC_SUMMARY_COLUMNS),
        nom_cap_ah,
        raw_charge_unit,
        resolved_anchor,
        carry_across_tests,
        settings.to_dict() if settings else None,
    )
    return cell


def _soc_rpt_pairs(cell: "CellpyCell", settings):
    """``(test_id, cycle)`` anchors from an RPT recipe (``add_soc(reanchor=...)``)."""
    from collections.abc import Mapping

    from cellpy.utils.rpt import ReferencePerformanceTest, find_rpt_blocks, resolve_rpt

    source = settings.rpt
    if isinstance(source, Mapping):
        recipe = ReferencePerformanceTest.from_dict(source)
    else:
        recipe = resolve_rpt(str(source))
    role = settings.rpt_role
    if role not in {r.name for r in recipe.roles}:
        raise ValueError(
            f"add_soc: RPT {recipe.name!r} has no role {role!r} " f"(roles: {[r.name for r in recipe.roles]})"
        )
    blocks = find_rpt_blocks(cell, recipe)
    return tuple((block.test_id, block.roles[role]) for block in blocks if role in block.roles)


def add_to_summary(
    cell: "CellpyCell",
    column: str,
    method: str = "last",
    new_name: Optional[str] = None,
) -> "CellpyCell":
    """See ``CellpyCell.add_to_summary``."""
    allowed = {"last", "first", "mean", "min", "max"}
    if method not in allowed:
        raise ValueError(f"add_to_summary: method must be one of {sorted(allowed)}, " f"got {method!r}")

    raw = cell.data.raw
    summary = cell.data.summary

    if column not in raw.columns:
        raise ValueError(f"add_to_summary: column {column!r} not found in raw " f"(available: {sorted(raw.columns)})")

    hdrn_cycle = cell.schema.raw.cycle_num
    hdrs_cycle = cell.schema.summary.cycle_num
    target = new_name or column

    per_cycle = raw.groupby(hdrn_cycle)[column].agg(method)

    if hdrs_cycle in summary.columns:
        summary[target] = summary[hdrs_cycle].map(per_cycle)
    else:
        summary[target] = per_cycle.reindex(summary.index)

    logger.debug(
        "add_to_summary: added %r (method=%s, %d non-null / %d rows)",
        target,
        method,
        summary[target].notna().sum(),
        len(summary),
    )
    return cell


def filtered_summary(
    cell: "CellpyCell",
    /,
    *,
    rate=None,
    rate_columns=None,
    **extra_filters,
):
    """See ``CellpyCell.filtered_summary``."""
    from cellpy.filters import filter_summary as _fs

    h = cell.schema.summary
    if rate_columns is None:
        rate_columns = (h.charge_c_rate, h.discharge_c_rate)
    return _fs(
        cell.data.summary.reset_index(),
        rate=rate,
        rate_columns=rate_columns,
        **extra_filters,
    )


def inspect_nominal_capacity(cell: "CellpyCell", cycles=None):
    """See ``CellpyCell.inspect_nominal_capacity``."""
    logger.debug("inspecting: nominal capacity")
    print("Sorry! This method is still under development.")
    print("Maybe you can plot your data and find the nominal capacity yourself?")
    if cycles is None:
        cycles = [1, 2, 3]

    summary = cell.data.summary

    try:
        nc = summary.loc[
            summary[cell.schema.raw.cycle_num].isin(cycles),
            cell.schema.summary.discharge_capacity,
        ].mean()
        print("All I can say for now is that the average discharge capacity")
        print(f"for the cycles {cycles} is {nc:0.2f}")
        nc = float(nc)

    except ZeroDivisionError:
        logger.warning("inspect_nominal_capacity: zero division error")
        nc = None

    return nc


def summary_has_ir(cell: "CellpyCell") -> bool:
    """True if the summary has the tester's resistance columns, or if there is no summary yet."""
    summary = getattr(cell.data, "summary", None)
    if summary is None or getattr(summary, "empty", True):
        return True
    return cell.schema.summary.ir_charge in summary.columns


def has_step_ir(cell: "CellpyCell") -> bool:
    """True if the step table has the opt-in `add_step_ir` columns."""
    from cellpy.utils.step_ir import STEP_IR_START

    return STEP_IR_START in getattr(cell.data.steps, "columns", ())


def summarize_step_stats(cell: "CellpyCell", earlier_steps, state, find_ir=True):
    """Set the steps to ``earlier_steps`` plus those of ``state``, and remake the summary.

    ``earlier_steps`` None: the cell has no steps yet (only those of ``state``).

    ``state`` is a cellpycore step state (``cellpycore.step_stats``): the
    statistics of steps whose raw rows are not in memory. The summary
    reads the last raw row of each step only, so ``data.raw`` needs no
    other rows (see ``cellpy.readers.streaming``).
    """
    import polars as pl
    from cellpycore import summarizers

    data = cell.data
    schema = cell.core.schema
    steps = summarizers.finish_step_stats(state, schema=schema, raw_limits=cell.raw_limits)
    # One cycle after the other, as when files are folded one by one (a
    # file's test time need not continue the time of the file before it).
    steps = steps.sort(schema.step.cycle_num, maintain_order=True)
    # ``earlier_steps`` None: the cell has no steps yet; make them as make_step_table does
    if earlier_steps is None or schema.step.c_rate in earlier_steps.columns:
        nom_cap_abs = absolute_nominal_capacity(cell, data)
        steps = steps.with_columns(summarizers._step_c_rate_expr(schema.step, nom_cap_abs))
    calculate_ir = has_step_ir(cell)
    if earlier_steps is not None and len(earlier_steps):
        steps = pl.concat([pl.from_pandas(drop_step_ir(earlier_steps)), steps], how="vertical_relaxed")
    summary_columns = None if data.summary is None else list(data.summary.columns)
    extras = summary_extras.optional_summary_columns(cell)
    data.steps = steps.to_pandas()
    cell.make_summary(find_ir=find_ir, calculate_ir=calculate_ir)
    summary_extras.remake_optional_summary_columns(cell, extras)
    if summary_columns is not None and set(data.summary.columns) == set(summary_columns):
        data.summary = data.summary[summary_columns]


def drop_step_ir(steps):
    """``steps`` without the opt-in `CellpyCell.add_step_ir` columns (None stays None)."""
    from cellpy.utils.step_ir import STEP_IR_COLUMNS

    if steps is None:
        return None
    return steps.drop(columns=list(STEP_IR_COLUMNS), errors="ignore")


def set_col_first(df, col_names):
    """See ``CellpyCell.set_col_first``."""
    column_headings = df.columns
    column_headings = column_headings.tolist()
    try:
        for col_name in col_names:
            _ = column_headings.index(col_name)
            column_headings.pop(column_headings.index(col_name))
            column_headings.insert(0, col_name)

    finally:
        df = df.reindex(columns=column_headings)

    return df
