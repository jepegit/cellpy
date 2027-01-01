"""Read raw data, step numbers, cycle numbers and rates from a cell.

Functions take the ``CellpyCell`` as their first argument; the class keeps
thin methods for the public ones, and those methods hold the documentation.
Nothing here changes the cell, except that ``get_step_numbers`` makes a missing
step table when the cell is set up to do so.
"""

import collections
import logging
from typing import TYPE_CHECKING, Any, Iterable, List, Optional, Union

import numpy as np

import cellpy.config as config
from cellpy.exceptions import DeprecatedFeature
from . import externals as externals

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)


def get_step_numbers(
    cell: "CellpyCell",
    steptype: str = "charge",
    allctypes: bool = True,
    pdtype: bool = False,
    cycle_number: int | None = None,
    trim_taper_steps: int | None = None,
    steps_to_skip: Optional[list] = None,
    steptable: Any = None,
    usteps: bool = False,
) -> Union[dict, Any]:
    """See ``CellpyCell.get_step_numbers``."""
    # TODO: @jepe - include sub_steps here
    # TODO: @jepe - include option for not selecting taper steps here
    # TODO: @jepe - refactor this method!
    if trim_taper_steps is not None and usteps:
        logger.warning("Trimming taper steps is not possible when using usteps. Not doing any trimming.")
        trim_taper_steps = None

    if steps_to_skip is None:
        steps_to_skip = []

    if steptable is None:
        if not cell.data.has_steps:
            logger.debug("step-table is not made")

            if cell.force_step_table_creation or cell.force_all:
                logger.debug("creating step-table for")
                logger.debug(cell.data.loaded_from)
                cell.make_step_table()

            else:
                logger.info("ERROR! Cannot use get_step_numbers: you must create your step-table first")
                return None

    # check if steptype is valid
    steptype = steptype.lower()
    steptypes = []
    helper_step_types = ["ocv", "charge_discharge"]
    valid_step_type = True
    if steptype in cell.list_of_step_types:
        steptypes.append(steptype)
    else:
        if steptype in helper_step_types:
            if steptype == "ocv":
                steptypes.append("ocvrlx_up")
                steptypes.append("ocvrlx_down")
            elif steptype == "charge_discharge":
                steptypes.append("charge")
                steptypes.append("discharge")
        else:
            valid_step_type = False
    if not valid_step_type:
        return None

    # in case of selection `allctypes`, then modify charge, discharge
    if allctypes:
        add_these = []
        for st in steptypes:
            if st in ["charge", "discharge"]:
                st1 = st + "_cv"
                add_these.append(st1)
                st1 = "cv_" + st
                add_these.append(st1)
        for st in add_these:
            steptypes.append(st)

    if steptable is None:
        st = cell.data.steps
    else:
        st = steptable
    shdr = cell.schema.steps

    # Retrieving cycle numbers (if cycle_number is None, it selects all cycles)
    if cycle_number is None:
        cycle_numbers = cell.get_cycle_numbers(steptable=steptable)
    else:
        if isinstance(cycle_number, collections.abc.Iterable):
            cycle_numbers = cycle_number
        else:
            cycle_numbers = [cycle_number]

    if trim_taper_steps is not None:
        trim_taper_steps = -trim_taper_steps
        logger.debug("taper steps to trim given")

    if pdtype:
        if trim_taper_steps:
            logger.info(
                "Trimming taper steps is currently not"
                "possible when returning externals.pandas.DataFrame. "
                "Do it manually instead."
            )
        out = st[st[shdr.step_type].isin(steptypes) & st[shdr.cycle_num].isin(cycle_numbers)]
        return out

    out = dict()
    # ustep is legacy-only (no native column); kept as a literal name
    step_hdr = "ustep" if usteps else shdr.step_num
    for cycle in cycle_numbers:
        steplist = []
        for s in steptypes:
            mask_type_and_cycle = (st[shdr.step_type] == s) & (st[shdr.cycle_num] == cycle)
            if not any(mask_type_and_cycle):
                logger.debug(f"Cycle {cycle} | StepType {s}: Not present!")
            else:
                # Get the step numbers
                step = st[mask_type_and_cycle][step_hdr].tolist()
                for newstep in step[:trim_taper_steps]:
                    if newstep in steps_to_skip:
                        logger.debug(f"skipping step {newstep}")
                    else:
                        steplist.append(int(newstep))

        if not steplist:
            steplist = [0]
        out[cycle] = steplist
    return out


def get_raw(
    cell: "CellpyCell",
    header,
    cycle: Optional[Union[Iterable, int]] = None,
    with_index: bool = True,
    with_step: bool = False,
    with_time: bool = False,
    additional_headers: Optional[list] = None,
    as_frame: bool = True,
    scaler: Optional[float] = None,
) -> Union["externals.pandas.DataFrame", List["externals.numpy.array"]]:
    """See ``CellpyCell.get_raw``."""
    y_header = header  # Consider including some lookup handling here
    cycle_index_header = cell.schema.raw.cycle_num
    time_header = cell.schema.raw.test_time
    step_index_header = cell.schema.raw.step_num

    if not as_frame:
        with_time = False
        with_index = True
        with_step = False
        additional_headers = None

    y_headers = [y_header]
    if with_time:
        y_headers.append(time_header)
    if with_step:
        y_headers.append(step_index_header)
    if with_index:
        y_headers.append(cycle_index_header)

    y_headers = list(reversed(y_headers))
    if additional_headers is not None:
        y_headers.extend(additional_headers)

    data = cell.data.raw

    if cycle is None:
        cycle = cell.get_cycle_numbers()
    else:
        if not isinstance(cycle, collections.abc.Iterable):
            cycle = [cycle]

    logger.debug(f"getting current for cycles {cycle}")
    c = data.loc[(data[cycle_index_header].isin(cycle)), y_headers]

    if scaler is not None:
        c[y_header] = c[y_header] * scaler

    if not as_frame:
        gb = c.groupby(cycle_index_header)
        c = [gb.get_group(x) for x in gb.groups]
        c = [x[y_header].values for x in c]
    return c


def get_voltage(cell: "CellpyCell", cycle=None, with_index=True, with_time=False, as_frame=True):
    """See ``CellpyCell.get_voltage``."""

    y_header = cell.schema.raw.potential
    return cell.get_raw(
        y_header,
        cycle=cycle,
        with_index=with_index,
        with_time=with_time,
        as_frame=as_frame,
        with_step=False,
        additional_headers=None,
        scaler=None,
    )


def get_current(cell: "CellpyCell", cycle=None, with_index=True, with_time=False, as_frame=True):
    """See ``CellpyCell.get_current``."""

    y_header = cell.schema.raw.current
    return cell.get_raw(
        y_header,
        cycle=cycle,
        with_index=with_index,
        with_time=with_time,
        as_frame=as_frame,
        with_step=False,
        additional_headers=None,
        scaler=None,
    )


def get_datetime(cell: "CellpyCell", cycle=None, with_index=True, with_time=False, as_frame=True):
    """See ``CellpyCell.get_datetime``."""

    y_header = "date_time"
    return cell.get_raw(
        y_header,
        cycle=cycle,
        with_index=with_index,
        with_time=with_time,
        as_frame=as_frame,
        with_step=False,
        additional_headers=None,
        scaler=None,
    )


def get_timestamp(cell: "CellpyCell", cycle=None, with_index=True, as_frame=True, in_minutes=False, units="raw"):
    """See ``CellpyCell.get_timestamp``."""

    y_header = cell.schema.raw.test_time

    if in_minutes:
        units = "minutes"

    if units == "raw":
        scaler = None
    else:
        scaler = cell.unit_scaler_from_raw(units, "time")

    return cell.get_raw(
        y_header,
        cycle=cycle,
        with_index=with_index,
        with_time=False,
        as_frame=as_frame,
        with_step=False,
        additional_headers=None,
        scaler=scaler,
    )


def sget_voltage(cell: "CellpyCell", cycle, step):
    """See ``CellpyCell.sget_voltage``."""
    header = cell.schema.raw.potential
    return _sget(cell, cycle, step, header)


def sget_current(cell: "CellpyCell", cycle, step):
    """See ``CellpyCell.sget_current``."""
    header = cell.schema.raw.current
    return _sget(cell, cycle, step, header)


def sget_steptime(cell: "CellpyCell", cycle, step):
    """See ``CellpyCell.sget_steptime``."""

    header = cell.schema.raw.step_time
    return _sget(cell, cycle, step, header)


def sget_timestamp(cell: "CellpyCell", cycle, step):
    """See ``CellpyCell.sget_timestamp``."""

    header = cell.schema.raw.test_time
    return _sget(cell, cycle, step, header)


def sget_step_numbers(cell: "CellpyCell", cycle, step):
    """See ``CellpyCell.sget_step_numbers``."""

    header = cell.schema.raw.step_num
    return _sget(cell, cycle, step, header)


def _sget(cell: "CellpyCell", cycle, step, header):
    """One raw column for one cycle and one step (or a list of steps)."""
    logger.debug(f"searching for {header}")

    cycle_index_header = cell.schema.raw.cycle_num
    step_index_header = cell.schema.raw.step_num

    test = cell.data.raw

    if not isinstance(step, (list, tuple)):
        step = [step]

    return test.loc[
        (test[cycle_index_header] == cycle) & (test[step_index_header].isin(step)),
        header,
    ].reset_index(drop=True)


def get_step_data(
    cell: "CellpyCell",
    cycle: Optional[Union[Iterable, int]] = None,
    step: Union[str, int, Iterable] = "charge",
    pick: Optional[int] = None,
    time_start: Optional[float] = 0.0,
) -> "externals.pandas.DataFrame":
    """See ``CellpyCell.get_step_data``."""
    if not cell.data.has_steps:
        raise ValueError("the cell has no step table; run make_step_table() first")

    raw, steps = cell.data.raw, cell.data.steps
    raw_hdr, steps_hdr = cell.schema.raw, cell.schema.steps

    # The old runtime (native_schema=False) has other names for these, or none.
    steps_test_id = getattr(steps_hdr, "test_id", None)
    raw_test_id = getattr(raw_hdr, "test_id", None)
    if cell.native_schema:
        window = [steps_hdr.datapoint_num_first, steps_hdr.datapoint_num_last]
    else:
        window = ["point_first", "point_last"]

    # With one test there is nothing to keep apart, and a cell from an old HDF5
    # file can have different test ids in the raw data and in the step table.
    has_several_tests = steps_test_id in steps.columns and steps[steps_test_id].nunique() > 1

    step_types, step_numbers = _split_step_selection(cell, step)
    is_wanted = steps[steps_hdr.step_type].isin(step_types) | steps[steps_hdr.step_num].isin(step_numbers)
    if cycle is not None:
        cycles = cycle if isinstance(cycle, collections.abc.Iterable) else [cycle]
        is_wanted &= steps[steps_hdr.cycle_num].isin(list(cycles))
    selected = steps.loc[is_wanted].sort_values(window[0])

    if pick is not None:
        per_cycle = [steps_test_id, steps_hdr.cycle_num] if has_several_tests else [steps_hdr.cycle_num]
        selected = selected.groupby(per_cycle).nth(pick)

    # Names for the step table that match the raw data, so that they can be joined.
    keys = {steps_hdr.cycle_num: raw_hdr.cycle_num, steps_hdr.step_num: raw_hdr.step_num}
    if has_several_tests:
        keys[steps_test_id] = raw_test_id
    selected = selected[[*keys, steps_hdr.step_type, *window]].rename(columns=keys)

    measured = [raw_hdr.step_time, raw_hdr.test_time, raw_hdr.potential, raw_hdr.current]
    ids = [name for name in (raw_test_id, raw_hdr.cycle_num, raw_hdr.step_num) if name in raw.columns]
    data = raw[[*ids, raw_hdr.datapoint_num, *measured]].merge(selected, on=list(keys.values()))

    # The same step number can be run again later in the cycle, as another step.
    first, last = (data[name] for name in window)
    data = data.loc[data[raw_hdr.datapoint_num].between(first, last)].reset_index(drop=True)

    time = data[raw_hdr.test_time]
    if time_start is not None:
        per_cycle = [raw_test_id, raw_hdr.cycle_num] if has_several_tests else [raw_hdr.cycle_num]
        time = time - data.groupby(per_cycle)[raw_hdr.test_time].transform("first") + time_start
    return data.assign(time=time)[[*ids, steps_hdr.step_type, "time", *measured]]


def _split_step_selection(cell: "CellpyCell", step: Union[str, int, Iterable]) -> tuple:
    """The step types and the step numbers in a selection of steps."""
    step_types, step_numbers = [], []
    for item in [step] if isinstance(step, (str, int, np.integer)) else step:
        if not isinstance(item, str):
            step_numbers.append(item)
        elif item == "ocv":
            step_types += ["ocvrlx_up", "ocvrlx_down"]
        elif item in cell.list_of_step_types:
            step_types.append(item)
        else:
            raise ValueError(f"unknown step type {item!r}; use 'ocv' or one of {cell.list_of_step_types}")
    return step_types, step_numbers


def select_step(cell: "CellpyCell", cycle, step):
    """The raw rows of one step in one cycle, or None if there are none."""
    # TODO: @jepe - insert sub_step here
    c_txt = cell.schema.raw.cycle_num
    s_txt = cell.schema.raw.step_num
    v = cell.data.raw[(cell.data.raw[c_txt] == cycle) & (cell.data.raw[s_txt] == step)]

    if is_empty_array(v):
        logger.debug("empty dataframe")
        return None
    else:
        return v


def select_usteps(cell: "CellpyCell", cycle: int, steps: Union[list, np.ndarray]):
    """The raw rows in one cycle of the steps with these ustep numbers, or None if there are none."""
    # TODO: @jepe - insert sub_step here
    s_hdr = cell.schema.steps.step_num
    us_hdr = "ustep"
    c_txt = cell.schema.raw.cycle_num
    s_txt = cell.schema.raw.step_num
    steps = cell.data.steps.loc[cell.data.steps[us_hdr].isin(steps), s_hdr].unique()
    v = cell.data.raw[(cell.data.raw[c_txt] == cycle) & (cell.data.raw[s_txt].isin(steps))]

    if is_empty_array(v):
        logger.debug("empty dataframe")
        return None
    else:
        return v


def has_usteps(cell: "CellpyCell"):
    """Check if the step table was made with ``usteps=True``."""
    if "ustep" in cell.data.steps.columns:
        return True
    return False


def is_empty_array(v):
    """Check if a selection is None or has no rows."""
    try:
        if not v:
            return True
        else:
            return False
    except Exception:
        try:
            if v.empty:
                return True
            else:
                return False
        except Exception:
            if v.isnull:
                return False
            else:
                return True


def get_number_of_cycles(cell: "CellpyCell", steptable=None):
    """See ``CellpyCell.get_number_of_cycles``."""
    if steptable is None:
        d = cell.data.raw
        number_of_cycles = externals.numpy.amax(d[cell.schema.raw.cycle_num])
    else:
        number_of_cycles = externals.numpy.amax(steptable[cell.schema.steps.cycle_num])
    return number_of_cycles


def get_rates(cell: "CellpyCell", steptable=None, agg="first", direction=None):
    """See ``CellpyCell.get_rates``."""

    if steptable is None:
        steptable = cell.data.steps
    rates = steptable[
        [
            cell.schema.steps.cycle_num,
            cell.schema.steps.step_type,
            cell.schema.steps.c_rate,
        ]
    ].dropna()

    if agg:
        rates = rates.groupby([cell.schema.steps.cycle_num, cell.schema.steps.step_type]).agg(agg).reset_index()

    if direction is not None:
        if not isinstance(direction, (list, tuple)):
            direction = [direction]
        rates = rates.loc[rates[cell.schema.steps.step_type].isin(direction), :]

    return rates


def get_cycle_numbers(
    cell: "CellpyCell",
    steptable=None,
    rate=None,
    rate_on=None,
    rate_std=None,
    rate_agg="first",
    inverse=False,
):
    """See ``CellpyCell.get_cycle_numbers``."""

    # TODO: add support for selecting cycles based on other criteria (for example, based on the
    #   existence of particular step-types, or max, min values of current, voltage, etc)

    logger.debug("getting cycle numbers")

    if steptable is None:
        d = cell.data.raw
        cycles = d[cell.schema.raw.cycle_num].dropna().unique()
        steptable = cell.data.steps
    else:
        logger.debug("steptable is given as input parameter")
        cycles = steptable[cell.schema.steps.cycle_num].dropna().unique()

    if rate is None:
        return cycles

    logger.debug("filtering on rate")

    if rate is None:
        rate = 0.05

    if rate_std is None:
        rate_std = 0.1 * rate

    if rate_on is None:
        rate_on = ["charge", "discharge"]
    rates = cell.get_rates(steptable=steptable, agg=rate_agg, direction=rate_on)
    rate_column = cell.schema.steps.c_rate
    cycles_mask = (rates[rate_column] < (rate + rate_std)) & (rates[rate_column] > (rate - rate_std))

    if inverse:
        cycles_mask = ~cycles_mask

    filtered_rates = rates[cycles_mask]
    filtered_cycles = filtered_rates[cell.schema.steps.cycle_num].unique()

    return filtered_cycles


def get_ir(cell: "CellpyCell"):
    """See ``CellpyCell.get_ir``."""
    raise DeprecatedFeature(
        "CellpyCell.get_ir() was removed; the step table holds the IR "
        "(c.data.steps, internal_resistance_* columns) and the summary "
        "holds ir_charge / ir_discharge."
    )


def has_data_point_as_index(cell: "CellpyCell"):
    """See ``CellpyCell.has_data_point_as_index``."""
    return cell.data.raw.index.name == cell.schema.raw.datapoint_num


def has_data_point_as_column(cell: "CellpyCell"):
    """See ``CellpyCell.has_data_point_as_column``."""
    return cell.schema.raw.datapoint_num in cell.data.raw.columns


def has_no_full_duplicates(cell: "CellpyCell"):
    """See ``CellpyCell.has_no_full_duplicates``."""
    return not cell.data.raw.duplicated().any()


def has_no_partial_duplicates(cell: "CellpyCell", subset="data_point"):
    """See ``CellpyCell.has_no_partial_duplicates``."""
    if subset == "data_point":
        subset = cell.schema.raw.datapoint_num
    return not cell.data.raw.duplicated(subset=subset).any()


def total_time_at_voltage_level(
    cell: "CellpyCell",
    cycles=None,
    voltage_limit=0.5,
    sampling_unit="S",
    at="low",
):
    """See ``CellpyCell.total_time_at_voltage_level``."""

    from pandas.api.types import is_datetime64_any_dtype as is_datetime

    if at not in ["low", "high", "between"]:
        raise ValueError("at must be either 'low', 'high', or 'between'")

    if sampling_unit not in ["S"]:
        logger.critical("Only 'S' (seconds) has been tested so far.")
        logger.critical(
            f"It might work with sampling_unit='{sampling_unit}'"
            f"however, the result you get is probably in {sampling_unit} and not"
            f"seconds."
        )

    date_time_hdr = "date_time"
    cycle_index_hdr = cell.schema.raw.cycle_num
    voltage_hdr = cell.schema.raw.potential
    date_time_format = config.reader.date_time_format

    if cycles is not None:
        if not isinstance(cycles, (list, tuple)):
            cycles = [cycles]
        v = cell.data.raw.loc[
            cell.data.raw[cycle_index_hdr].isin(cycles),
            [date_time_hdr, cycle_index_hdr, voltage_hdr],
        ].copy()
    else:
        v = cell.data.raw[[date_time_hdr, cycle_index_hdr, voltage_hdr]].copy()

    # make sure data_time is datetime64[ns] (not sure if this works for all tester formats/loaders):
    col_has_date_time_dtype = is_datetime(v[date_time_hdr])
    duplicated = v[date_time_hdr].duplicated().any()

    if not col_has_date_time_dtype:
        logger.debug("converting date_time to datetime64[ns]")
        v[date_time_hdr] = externals.pandas.to_datetime(v[date_time_hdr], format=date_time_format)

    if duplicated:
        logger.debug("removing duplicated date_time values")
        v = v.loc[~v[date_time_hdr].duplicated(), :]

    v = v.set_index(date_time_hdr, drop=True)
    # Convert 'S' to 's' to avoid pandas FutureWarning about deprecated frequency alias
    resample_unit = "s" if sampling_unit == "S" else sampling_unit
    v = v.resample(resample_unit).ffill().bfill()
    v["is_at_target"] = 0

    if at == "low":
        v.loc[v[voltage_hdr] < voltage_limit, "is_at_target"] = 1
    elif at == "high":
        v.loc[v[voltage_hdr] > voltage_limit, "is_at_target"] = 1
    elif at == "between":
        v.loc[
            (v[voltage_hdr] > voltage_limit[0]) & (v[voltage_hdr] < voltage_limit[1]),
            "is_at_target",
        ] = 1
    else:
        # This will never occur, but keeping it here for completeness
        raise ValueError("at must be either 'low' or 'high'")

    # missing option - convert to seconds
    return v.is_at_target.sum()
