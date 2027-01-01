"""Capacity/voltage curve extraction for CellpyCell.

Moved verbatim from ``cellreader.py`` (the capacity getters "deserve their own
module" per the long-standing TODO). Functions take the ``CellpyCell``
instance as their first argument; ``CellpyCell`` keeps thin delegate methods
with identical signatures, so the public API is unchanged. Cross-calls go
through the instance (``cell.get_ccap(...)``, ``cell._get_cap(...)`` ...) to
preserve subclass dispatch exactly as before the move.
"""

import collections
import logging
import warnings
from typing import NamedTuple

from cellpycore.config import STEP_TYPES, CurveCols

import cellpy.config as config
from cellpy import eis

from . import externals as externals
from cellpy.readers import data_structures as ds
from cellpy.readers import queries
from cellpy.exceptions import NullData

logger = logging.getLogger(__name__)

# Native curve-frame column names (cellpycore #118). get_cap and the
# single-branch charge/discharge extractors emit these unconditionally on the
# v2 line (#540): potential/cycle_num replace the legacy voltage/cycle;
# capacity/direction are unchanged.
_CCOLS = CurveCols()


def get_dcap(
    cell,
    cycle=None,
    converter=None,
    mode="gravimetric",
    as_frame=True,
    usteps=False,
    **kwargs,
):
    """Returns discharge capacity and voltage for the selected cycle.

    Args:
        cycle (int): cycle number.
        converter (float): a multiplication factor that converts the values to
            specific values (i.e. from Ah to mAh/g). If not provided (or None),
            the factor is obtained from the cell.get_converter_to_specific() method.
        mode (str): 'gravimetric', 'areal' or 'absolute'. Defaults to 'gravimetric'. Used
            if converter is not provided (or None).
        as_frame (bool): if True: returns externals.pandas.DataFrame instead of capacity, voltage series.
        **kwargs (dict): additional keyword arguments sent to the internal _get_cap method.

    Returns:
        ``pandas.DataFrame`` or list of ``pandas.Series`` if cycle=None and as_frame=False.

    """

    if converter is None:
        converter = cell.get_converter_to_specific(mode=mode)

    dc, v = cell._get_cap(
        cycle, "discharge", converter=converter, usteps=usteps, **kwargs
    )
    if as_frame:
        cycle_df = externals.pandas.concat([v, dc], axis=1)
        return cycle_df
    else:
        return dc, v


def get_ccap(
    cell,
    cycle=None,
    converter=None,
    mode="gravimetric",
    as_frame=True,
    usteps=False,
    **kwargs,
):
    """Returns charge capacity and voltage for the selected cycle.

    Args:
        cycle (int): cycle number.
        converter (float): a multiplication factor that converts the values to
            specific values (i.e. from Ah to mAh/g). If not provided (or None),
            the factor is obtained from the cell.get_converter_to_specific() method.
        mode (str): 'gravimetric', 'areal' or 'absolute'. Defaults to 'gravimetric'. Used
            if converter is not provided (or None).
        as_frame (bool): if True: returns externals.pandas.DataFrame instead of capacity, voltage series.
        **kwargs (dict): additional keyword arguments sent to the internal _get_cap method.

    Returns:
        ``pandas.DataFrame`` or list of ``pandas.Series`` if cycle=None and as_frame=False.

    """

    if converter is None:
        converter = cell.get_converter_to_specific(mode=mode)
    cc, v = cell._get_cap(
        cycle, "charge", converter=converter, usteps=usteps, **kwargs
    )

    if as_frame:
        cycle_df = externals.pandas.concat([v, cc], axis=1)
        return cycle_df
    else:
        return cc, v


def get_cap(
    cell,
    cycle=None,
    cycles=None,
    method="back-and-forth",
    insert_nan=None,
    shift=0.0,
    categorical_column=False,
    label_cycle_number=False,
    split=False,
    interpolated=False,
    dx=0.1,
    number_of_points=None,
    ignore_errors=True,
    inter_cycle_shift=True,
    interpolate_along_cap=False,
    capacity_then_voltage=False,
    mode="gravimetric",
    mass=None,
    area=None,
    volume=None,
    cycle_mode=None,
    usteps=None,
    dynamic=False,
    **kwargs,
):
    """Gets the capacity for the run.

    Args:
        cycle (int, list): cycle number (s).
        cycles (list): list of cycle numbers.
        method (str): how the curves are given

            - "back-and-forth" - standard back and forth; discharge
              (or charge) reversed from where charge (or discharge) ends.
            - "forth" - discharge (or charge) continues along x-axis.
            - "forth-and-forth" - discharge (or charge) also starts at 0
              (or shift if not shift=0.0)

        insert_nan (bool): insert a externals.numpy.nan between the charge and discharge curves.
            Defaults to True for "forth-and-forth", else False
        shift: start-value for charge (or discharge) (typically used when
            plotting shifted-capacity).
        categorical_column: add a categorical column showing if it is
            charge or discharge.
        label_cycle_number (bool): add column for cycle number
            (tidy format).
        split (bool): return a list of c and v instead of the default
            that is to return them combined in a DataFrame. This is only
            possible for some specific combinations of options (neither
            categorical_column=True or label_cycle_number=True are
            allowed).
        interpolated (bool): set to True if you would like to get
            interpolated data (typically if you want to save disk space
            or memory). Defaults to False.
        dx (float): the step used when interpolating.
        number_of_points (int): number of points to use (over-rides dx)
            for interpolation (i.e. the length of the interpolated data).
        ignore_errors (bool): don't break out of loop if an error occurs.
        inter_cycle_shift (bool): cumulative shifts between consecutive
            cycles. Defaults to True.
        interpolate_along_cap (bool): interpolate along capacity axis instead
            of along the voltage axis. Defaults to False.
        capacity_then_voltage (bool): return capacity and voltage instead of
            voltage and capacity. Defaults to False.
        mode (str): 'gravimetric', 'areal', 'volumetric' or 'absolute'. Defaults
            to 'gravimetric'.
        mass (float): mass of active material (in set cellpy unit, typically mg).
        area (float): area of electrode (in set cellpy units, typically cm2).
        volume (float): volume of electrode (in set cellpy units, typically cm3).
        cycle_mode (str): if 'anode' the first step is assumed to be the discharge,
            else charge (defaults to ``CellpyCell.cycle_mode``).
        dynamic: for dynamic retrieving data from cellpy-file.
            [NOT IMPLEMENTED YET]
        **kwargs: sent to ``get_ccap`` and ``get_dcap``.

    Returns:
        ``pandas.DataFrame`` ((cycle) voltage, capacity, (direction (-1, 1)))
        unless split is explicitly set to True. Then it returns a tuple
        with capacity and voltage.

    Note:
        Raw capacity columns are cycle-cumulative after load: each cycle
        starts at 0. Testers that never reset (or reset per step) are
        rebased in ``normalize_reset_granularity``; a ``UserWarning`` names
        the columns when values actually change. 1.x kept the tester column
        as-is, so a forgotten reset looked like doubled capacity (#989).
    """

    # TODO: allow for fixing the interpolation range (so that it is possible
    #   to run the function on several cells and have a common x-axis)

    if usteps is None:
        usteps = queries.has_usteps(cell)
        logger.debug(
            f"Since usteps is None, it is set automatically (usteps={usteps})"
        )

    cycle_mode = cycle_mode or cell.cycle_mode
    selected_cycles = _select_cycles(cell, cycle if cycles is None else cycles)
    return_dataframe = not split or categorical_column or label_cycle_number
    method = _validate_method(method)
    if insert_nan is None:
        insert_nan = method == "forth-and-forth"
    converter = _get_specific_converter(cell, mode, mass=mass, area=area, volume=volume)

    capacity = None
    voltage = None
    cycle_df = externals.pandas.DataFrame()
    prev_end = shift

    for current_cycle in selected_cycles:
        try:
            charge, discharge = _get_half_cycles(
                cell, current_cycle, ignore_errors, converter=converter, usteps=usteps, **kwargs
            )
        except NullData:
            logger.debug("breaking out of loop")
            break

        is_empty = charge.capacity.empty and discharge.capacity.empty
        first, last = (discharge, charge) if cycle_mode == "anode" else (charge, discharge)
        first, last, prev_end = _place_half_cycles(
            first, last, method=method, shift=shift, prev_end=prev_end, inter_cycle_shift=inter_cycle_shift
        )

        if not return_dataframe:
            logger.warning("returning non-dataframe")
            if not is_empty:
                c, v = _join_half_cycles(first, last)
                capacity = externals.pandas.concat([capacity, c], axis=0)
                voltage = externals.pandas.concat([voltage, v], axis=0)
            continue

        try:
            c = _make_cycle_frame(
                first,
                last,
                method=method,
                first_direction=-1 if cycle_mode == "anode" else 1,
                interpolated=interpolated,
                interpolate_along_cap=interpolate_along_cap,
                dx=dx,
                number_of_points=number_of_points,
                insert_nan=insert_nan,
                categorical_column=categorical_column,
            )
        except AttributeError:
            logger.info(f"Could not extract cycle {current_cycle}")
        else:
            if label_cycle_number:
                c.insert(0, _CCOLS.cycle_num, current_cycle)
            cycle_df = c if cycle_df.empty else externals.pandas.concat([cycle_df, c], axis=0)

    if return_dataframe:
        if capacity_then_voltage and not cycle_df.empty:
            cycle_df = _put_capacity_first(cycle_df)
        return cycle_df
    return capacity, voltage


class _HalfCycle(NamedTuple):
    """The charge or the discharge of one cycle. Both are empty if the cycle has none."""

    capacity: "externals.pandas.Series"
    potential: "externals.pandas.Series"


def _select_cycles(cell, cycle) -> list:
    """The asked-for cycles (all if ``None``) that the cell has."""
    available_cycles = cell.get_cycle_numbers()
    if cycle is None:
        cycle = available_cycles
    if not isinstance(cycle, collections.abc.Iterable):
        cycle = [cycle]
    return list(set(cycle).intersection(set(available_cycles)))


def _validate_method(method: str) -> str:
    """The method in lower case, or "back-and-forth" (with a warning) if it is unknown."""
    method = method.lower()
    if method not in ["back-and-forth", "forth", "forth-and-forth"]:
        warnings.warn(
            f"method '{method}' is not a valid option - setting to 'back-and-forth'", stacklevel=4
        )
        method = "back-and-forth"
    return method


def _get_specific_converter(cell, mode, *, mass=None, area=None, volume=None) -> float:
    """The factor from raw to specific capacity.

    A given mass, area or volume decides the mode. The last of them wins.
    """
    converter_kwargs = {}
    for quantity, value, its_mode in (
        ("mass", mass, "gravimetric"),
        ("area", area, "areal"),
        ("volume", volume, "volumetric"),
    ):
        if value is not None:
            logger.info(
                f"{quantity} of {value} {cell.cellpy_units[quantity]} given - using {its_mode} mode"
            )
            converter_kwargs["value"] = value
            mode = its_mode

    if mode == "absolute":
        logger.info("absolute mode - no conversion")
    return cell.get_converter_to_specific(mode=mode, **converter_kwargs)


def _get_half_cycles(cell, cycle, ignore_errors, **kwargs) -> tuple[_HalfCycle, _HalfCycle]:
    """The charge and the discharge of one cycle.

    Raises:
        NullData: one of them is missing and ``ignore_errors`` is False.
    """
    half_cycles = []
    for getter in (cell.get_ccap, cell.get_dcap):
        try:
            half_cycle = _HalfCycle(*getter(cycle, as_frame=False, **kwargs))
        except NullData as e:
            logger.info(e)
            if not ignore_errors:
                raise
            half_cycle = _HalfCycle(externals.pandas.DataFrame(), externals.pandas.DataFrame())
        half_cycles.append(half_cycle)

    charge, discharge = half_cycles
    if charge.capacity.empty:
        logger.debug("get_ccap returns empty cc Series")
    if discharge.capacity.empty:
        logger.debug("get_ccap returns empty dc Series")
    return charge, discharge


def _last_value(capacity) -> float:
    """The last capacity, or 0.0 if the half-cycle is missing (an empty frame)."""
    try:
        return capacity.iat[-1]
    except TypeError:
        return 0.0


def _place_half_cycles(
    first: _HalfCycle, last: _HalfCycle, *, method, shift, prev_end, inter_cycle_shift
) -> tuple[_HalfCycle, _HalfCycle, float]:
    """Move the two half-cycles along the capacity axis, as ``method`` says.

    Args:
        first: the half-cycle that the cycle starts with.
        last: the other one.
        method: see ``get_cap``.
        shift: where both start with "forth-and-forth".
        prev_end: where the cycle before this one ended.
        inter_cycle_shift: let this cycle start where the one before it ended.

    Returns:
        The two moved half-cycles, and where this cycle ended.
    """
    first_capacity, last_capacity = first.capacity, last.capacity
    turning_point = _last_value(first_capacity)

    if method == "back-and-forth":
        if not inter_cycle_shift:
            prev_end = 0.0
        last_capacity = turning_point - last_capacity + prev_end
        first_capacity = first_capacity + prev_end
        prev_end = _last_value(last_capacity)

    elif method == "forth":
        last_capacity = last_capacity + (turning_point + prev_end)
        first_capacity = first_capacity + prev_end
        prev_end = _last_value(last_capacity) if inter_cycle_shift else 0.0

    else:  # forth-and-forth
        last_capacity = last_capacity + shift
        first_capacity = first_capacity + shift

    return first._replace(capacity=first_capacity), last._replace(capacity=last_capacity), prev_end


def _join_half_cycles(first: _HalfCycle, last: _HalfCycle):
    """Capacity and potential of a cycle that has at least one half-cycle, as two series."""
    present = [half_cycle for half_cycle in (first, last) if not half_cycle.capacity.empty]
    capacity = externals.pandas.concat([half_cycle.capacity for half_cycle in present], axis=0)
    potential = externals.pandas.concat([half_cycle.potential for half_cycle in present], axis=0)
    return capacity, potential


def _make_cycle_frame(
    first: _HalfCycle,
    last: _HalfCycle,
    *,
    method,
    first_direction,
    interpolate_along_cap,
    **frame_options,
) -> "externals.pandas.DataFrame":
    """One frame with the first half-cycle and then the last one.

    Args:
        first: the half-cycle that the cycle starts with.
        last: the other one.
        method: see ``get_cap``.
        first_direction: the way the voltage goes in the first half-cycle
            (1 is up), for the interpolation.
        interpolate_along_cap: see ``get_cap``.
        **frame_options: sent to ``_make_half_cycle_frame``.
    """
    x, y = _CCOLS.potential, _CCOLS.capacity
    if interpolate_along_cap:
        x, y = y, x

    # The rows of the first half-cycle keep their raw index; the last one is numbered from 0.
    if not last.capacity.empty:
        last = _HalfCycle(*(series.reset_index(drop=True) for series in last))

    first_df = _make_half_cycle_frame(
        first, x=x, y=y, interpolation_direction=first_direction, label=-1, **frame_options
    )
    last_df = _make_half_cycle_frame(
        last, x=x, y=y, interpolation_direction=-first_direction, label=1, **frame_options
    )

    if interpolate_along_cap:
        if method in ("forth", "back-and-forth"):
            first_df = first_df.loc[::-1].reset_index(drop=True)
        if method == "back-and-forth":
            last_df = last_df.loc[::-1].reset_index(drop=True)

    return externals.pandas.concat([first_df, last_df], axis=0)


def _make_half_cycle_frame(
    half_cycle: _HalfCycle,
    *,
    x,
    y,
    interpolation_direction,
    label,
    interpolated,
    dx,
    number_of_points,
    insert_nan,
    categorical_column,
) -> "externals.pandas.DataFrame":
    """Potential and capacity of one half-cycle; no columns if it is empty.

    Args:
        half_cycle: the charge or the discharge.
        x: the column to interpolate along.
        y: the column to interpolate.
        interpolation_direction: 1 if the voltage goes up, -1 if it goes down.
        label: the value in the direction column.
        interpolated, dx, number_of_points, insert_nan, categorical_column: see ``get_cap``.
    """
    if half_cycle.capacity.empty:
        return externals.pandas.DataFrame()

    frame = externals.pandas.DataFrame(
        {_CCOLS.potential: half_cycle.potential, _CCOLS.capacity: half_cycle.capacity}
    )
    if interpolated:
        frame = ds.interpolate_y_on_x_per_monotonic_segments(
            frame,
            y=y,
            x=x,
            dx=dx,
            number_of_points=number_of_points,
            direction=interpolation_direction,
        )
    if insert_nan:
        nan = externals.numpy.nan
        nan_row = externals.pandas.DataFrame({_CCOLS.capacity: [nan], _CCOLS.potential: [nan]})
        frame = externals.pandas.concat([frame, nan_row])
    if categorical_column:
        frame[_CCOLS.direction] = label
    return frame


def _put_capacity_first(frame) -> "externals.pandas.DataFrame":
    """The same frame with capacity and potential as the first two columns."""
    columns = frame.columns.to_list()
    front = [columns.pop(columns.index(name)) for name in (_CCOLS.capacity, _CCOLS.potential)]
    return frame[front + columns]


def _get_cap(
    cell,
    cycle=None,
    cap_type="charge",
    trim_taper_steps=None,
    steps_to_skip=None,
    steptable=None,
    converter=None,
    usteps=False,
    detailed=False,
):
    # TODO: @jepe - does not allow for constant voltage yet?
    # TODO: @jepe - refactor this (can be done without making the individual lists first)

    data_points = None
    test_time = None

    if cap_type.lower() == "charge_capacity":
        cap_type = "charge"
    elif cap_type.lower() == "discharge_capacity":
        cap_type = "discharge"

    cycles = cell.get_step_numbers(
        steptype=cap_type,
        allctypes=False,
        cycle_number=cycle,
        trim_taper_steps=trim_taper_steps,
        steps_to_skip=steps_to_skip,
        steptable=steptable,
        usteps=usteps,
    )
    if cap_type == "charge":
        column_txt = cell.schema.raw.cumulative_charge_capacity
    else:
        column_txt = cell.schema.raw.cumulative_discharge_capacity

    if cycle:
        steps = cycles[cycle]
        _v = []
        _c = []
        _t = []
        _p = []

        if len(set(steps)) < len(steps) and not usteps:
            raise ValueError("You have duplicate step numbers!")

        if usteps:
            selected = queries.select_usteps(cell, cycle, steps)
            if not queries.is_empty_array(selected):
                _v.append(selected[cell.schema.raw.potential])
                _c.append(selected[column_txt] * converter)
                if detailed:
                    _t.append(selected[cell.schema.raw.test_time])
                    _p.append(selected[cell.schema.raw.datapoint_num])
            else:
                logger.debug(f"Steps {steps} is empty")
        else:
            for step in sorted(steps):
                selected_step = queries.select_step(cell, cycle, step)
                if not queries.is_empty_array(selected_step):
                    _v.append(selected_step[cell.schema.raw.potential])
                    _c.append(selected_step[column_txt] * converter)
                    if detailed:
                        _t.append(selected_step[cell.schema.raw.test_time])
                        _p.append(selected_step[cell.schema.raw.datapoint_num])
                else:
                    logger.debug(f"Step {step} is empty")
        try:
            voltage = externals.pandas.concat(_v, axis=0)
            cap = externals.pandas.concat(_c, axis=0)
            if detailed:
                test_time = externals.pandas.concat(_t, axis=0)
                data_points = externals.pandas.concat(_p, axis=0)
        except Exception as e:
            logger.debug("could not find any steps for this cycle")
            raise NullData(f"no steps found (c:{cycle} s:{steps} type:{cap_type})") from e
    else:
        # get all the discharge cycles
        # this is a dataframe filtered on step and cycle
        # This functionality is not crucial since get_cap (that uses this method) has it
        # (but it might be nice to improve performance)
        raise NotImplementedError(
            "Not yet possible to extract without giving cycle numbers (use get_cap instead)"
        )
    if detailed:
        return data_points, test_time, cap, voltage
    return cap, voltage


def get_ocv(
    cell,
    cycles=None,
    direction="up",
    remove_first=False,
    interpolated=False,
    dx=None,
    number_of_points=None,
) -> "externals.pandas.DataFrame":
    """Get the open circuit voltage relaxation curves.

    Args:
        cycles (list of ints or None): the cycles to extract from
            (selects all if not given).
        direction ("up", "down", or "both"): extract only relaxations that
            is performed during discharge for "up" (because then the
            voltage relaxes upwards) etc.
        remove_first: remove the first relaxation curve (typically,
            the first curve is from the initial rest period between
            assembling the data to the actual testing/cycling starts)
        interpolated (bool): set to True if you want the data to be
            interpolated (e.g. for creating smaller files)
        dx (float): the step used when interpolating.
        number_of_points (int): number of points to use (over-rides dx)
            for interpolation (i.e. the length of the interpolated data).

    Returns:
        ``pandas.DataFrame`` with cycle-number, step-number, step-time, and voltage columns.

    """
    # TODO: use proper column header pickers
    if cycles is None:
        cycles = cell.get_cycle_numbers()
    else:
        if not isinstance(cycles, (list, tuple, externals.numpy.ndarray)):
            cycles = [cycles]
        else:
            remove_first = False

    ocv_rlx_id = "ocvrlx"
    if direction == "up":
        ocv_rlx_id += "_up"
    elif direction == "down":
        ocv_rlx_id += "_down"

    steps = cell.data.steps
    raw = cell.data.raw

    step_hdr = cell.schema.steps
    steps_cycle = step_hdr.cycle_num
    steps_step = step_hdr.step_num
    steps_type = step_hdr.step_type

    ocv_steps = steps.loc[steps[steps_cycle].isin(cycles), :]

    ocv_steps = ocv_steps.loc[
        ocv_steps[steps_type].str.startswith(ocv_rlx_id, na=False), :
    ]

    if remove_first:
        ocv_steps = ocv_steps.iloc[1:, :]

    step_time_label = cell.schema.raw.step_time
    voltage_label = cell.schema.raw.potential
    cycle_label = cell.schema.raw.cycle_num
    step_label = cell.schema.raw.step_num

    selected_df = raw.loc[
        (
            raw[cycle_label].isin(ocv_steps[steps_cycle])
            & raw[step_label].isin(ocv_steps[steps_step])
        ),
        [cycle_label, step_label, step_time_label, voltage_label],
    ]

    if interpolated:
        if dx is None and number_of_points is None:
            dx = config.reader.time_interpolation_step
        new_dfs = list()
        groupby_list = [cycle_label, step_label]

        for name, group in selected_df.groupby(groupby_list):
            new_group = ds.interpolate_y_on_x(
                group,
                x=step_time_label,
                y=voltage_label,
                dx=dx,
                number_of_points=number_of_points,
            )

            for i, j in zip(groupby_list, name, strict=False):
                new_group[i] = j
            new_dfs.append(new_group)

        selected_df = externals.pandas.concat(new_dfs)

    return selected_df


_OCV_STEP_TYPES = ("ocvrlx_up", "ocvrlx_down")
_KNOWN_STEP_TYPES = (*STEP_TYPES, eis.STEP_TYPE)
_REST_TRACE_NAMES = (
    "cycle_num",
    "step_num",
    "step_time",
    "test_time",
    "potential",
    "datapoint_num",
    "test_id",
)
_REST_ORDER = ("datapoint_num_first", "point_first", "cycle_num", "step_num")


def _schema_column(headers, name: str) -> str | None:
    try:
        value = getattr(headers, name)
    except AttributeError:
        return None
    if isinstance(value, str) and value:
        return value
    return None


def _frame_column(frame, headers, *names: str) -> str | None:
    """A column that is actually on ``frame``.

    Tries the schema spelling first, then the name itself. Legacy step
    tables call the first datapoint ``point_first`` and the schema has no
    ``datapoint_num_first`` attribute for that runtime.
    """
    for name in names:
        via = _schema_column(headers, name)
        if via is not None and via in frame.columns:
            return via
        if name in frame.columns:
            return name
    return None


def _empty_rest_trace() -> "externals.pandas.DataFrame":
    return externals.pandas.DataFrame(
        columns=[
            "cycle_num",
            "step_num",
            "step_time",
            "test_time",
            "potential",
            "step_type",
            "step_order",
            "visit",
        ]
    )


def resolve_step_types(step_type) -> tuple[str, ...]:
    """The step types that ``step_type`` stands for.

    Args:
        step_type: one step type, or several. ``"ocv"`` means both
            ``ocvrlx_up`` and ``ocvrlx_down``, as in ``get_step_numbers``.

    Raises:
        ValueError: nothing was given, or a name is not a step type.
    """
    names = [step_type] if isinstance(step_type, str) else list(step_type or ())
    if not names:
        raise ValueError("step_type is empty; give one step type or several")
    resolved: list[str] = []
    for name in names:
        if name == "ocv":
            resolved.extend(_OCV_STEP_TYPES)
        elif name in _KNOWN_STEP_TYPES:
            resolved.append(name)
        else:
            raise ValueError(
                f"unknown step type {name!r} (known: {', '.join(_KNOWN_STEP_TYPES)}, "
                "and 'ocv' for both ocvrlx types)"
            )
    return tuple(dict.fromkeys(resolved))


def get_first_rest(
    cell, step_type="rest", all_steps=False
) -> "externals.pandas.DataFrame":
    """Raw rows of the earliest step of a type, or of every step of it.

    Steps are ordered by ``datapoint_num_first`` (legacy tables say
    ``point_first``), then cycle and step. When a step row has a first and
    last datapoint, raw rows outside that window are dropped, so a later
    ustep that reuses the step number stays out.

    Args:
        cell: the ``CellpyCell``.
        step_type (str or sequence of str): the type must match exactly, so
            ``rest`` leaves out ``ocvrlx_up`` and ``ocvrlx_down``. With
            several types, the earliest step of any of them is the first
            one. ``"ocv"`` means both ``ocvrlx`` types.
        all_steps (bool): return every matching step, not only the first.

    Returns:
        A frame with stable names (``cycle_num``, ``step_num``,
        ``step_time``, ``test_time``, ``potential``), then ``step_type``,
        ``step_order`` (1 for the first matching step, 2 for the next) and
        ``visit``. A tester loop can run one step of the step table many times
        in a cycle; ``visit`` counts those times from 1.
        ``datapoint_num`` and ``test_id`` come along when the raw frame has
        them. Empty when no step matches or the steps have no raw rows. A
        cell that holds several tests is treated as one.
    """
    step_types = resolve_step_types(step_type)
    steps = getattr(getattr(cell, "data", None), "steps", None)
    raw = getattr(getattr(cell, "data", None), "raw", None)
    if steps is None or raw is None or len(steps) == 0 or len(raw) == 0:
        return _empty_rest_trace()

    step_headers = cell.schema.steps
    raw_headers = cell.schema.raw
    type_col = _frame_column(steps, step_headers, "step_type", "type")
    if type_col is None:
        raise ValueError(
            "step table has no step_type column; "
            "make_step_table() must run before get_first_rest"
        )

    selected = steps.loc[steps[type_col].astype("string").isin(step_types)]
    if selected.empty:
        return _empty_rest_trace()

    order = []
    for name in _REST_ORDER:
        col = _frame_column(selected, step_headers, name)
        if col is not None and col not in order:
            order.append(col)
    if order:
        selected = selected.sort_values(order, kind="mergesort")
    if not all_steps:
        selected = selected.iloc[:1]

    cycle_col = _frame_column(steps, step_headers, "cycle_num")
    step_col = _frame_column(steps, step_headers, "step_num")
    raw_cycle = _frame_column(raw, raw_headers, "cycle_num")
    raw_step = _frame_column(raw, raw_headers, "step_num")
    if None in (cycle_col, step_col, raw_cycle, raw_step):
        raise ValueError(
            "cannot match a step to raw rows: a cycle or step column is missing"
        )
    step_test = _frame_column(steps, step_headers, "test_id")
    # A cell from an old HDF5 file can have 0 in the steps and the tester's own
    # id in the raw rows. With one test there is nothing to separate anyway.
    if step_test is not None and steps[step_test].nunique() < 2:
        step_test = None
    point_first = _frame_column(steps, step_headers, "datapoint_num_first", "point_first")
    point_last = _frame_column(steps, step_headers, "datapoint_num_last", "point_last")

    wanted: list[str] = []
    rename: dict[str, str] = {}
    for name in _REST_TRACE_NAMES:
        src = _frame_column(raw, raw_headers, name)
        # Older raw tables spell the datapoint column ``data_point``.
        if src is None and name == "datapoint_num":
            src = _frame_column(raw, raw_headers, "data_point")
        if src is not None and src not in wanted:
            wanted.append(src)
            rename[src] = name

    # Group the raw rows once: a mask over the whole raw frame for every step
    # is slow when a long test has thousands of steps.
    is_candidate = raw[raw_cycle].isin(selected[cycle_col]) & raw[raw_step].isin(selected[step_col])
    candidates = raw.loc[is_candidate, wanted].rename(columns=rename)
    # The row number in raw, used to count the visits below.
    candidates["visit"] = externals.numpy.flatnonzero(is_candidate)
    rows_of_step = dict(list(candidates.groupby(["cycle_num", "step_num"])))

    traces: list = []
    for step in selected.to_dict("records"):
        rows = rows_of_step.get((step[cycle_col], step[step_col]))
        if rows is None:
            continue
        trace = _rows_inside_step(
            rows,
            test_id=step.get(step_test),
            first=step.get(point_first),
            last=step.get(point_last),
        )
        if trace.empty:
            continue
        # A jump in the raw row number means that the tester did another step
        # in between.
        visit = (trace["visit"].diff() > 1).cumsum() + 1
        traces.append(
            trace.drop(columns="visit").assign(step_type=step[type_col], step_order=len(traces) + 1, visit=visit)
        )
    if not traces:
        return _empty_rest_trace()
    return externals.pandas.concat(traces, ignore_index=True)


def _rows_inside_step(rows, *, test_id, first, last) -> "externals.pandas.DataFrame":
    """The raw rows of one cycle and step number that belong to one step row.

    Another test can use the same cycle and step number, and so can a later
    ustep, so the test and the datapoint window are checked too. ``None`` or
    a missing value skips that check.
    """
    notna = externals.pandas.notna
    if "test_id" in rows.columns and notna(test_id):
        rows = rows.loc[rows["test_id"] == test_id]
    if "datapoint_num" in rows.columns and notna(first) and notna(last):
        rows = rows.loc[rows["datapoint_num"].between(min(first, last), max(first, last))]
    # Not step_time: it can start again each time a loop comes back to the step.
    for name in ("datapoint_num", "test_time"):
        if name in rows.columns:
            return rows.sort_values(name, kind="mergesort")
    return rows
