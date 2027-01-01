"""Make the step table: the code behind ``CellpyCell.make_step_table``.

Functions take the ``CellpyCell`` as their first argument; the class keeps thin
methods with the public signatures and docstrings (see also `cellpy.readers.slicing`).

The table itself is computed in cellpy-core. This module finds the absolute
nominal capacity and the raw limits to hand over, and renumbers the cycles of a
cell that has a ``cycle_opening``.
"""

import logging
import time
import warnings
from numbers import Integral
from typing import TYPE_CHECKING, Iterable, List, Union

import numpy as np

import cellpy.config as config
from cellpy import eis
from cellpy.readers import cell_metadata, externals, summaries

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)


def make_step_table(
    cell: "CellpyCell",
    step_specifications=None,
    short=False,
    override_step_types=None,
    override_raw_limits=None,
    profiling=False,
    all_steps=False,  # should be deprecated
    usteps=False,
    add_c_rate=True,
    skip_steps=None,
    sort_rows=True,
    from_data_point=None,
    nom_cap_specifics=None,
    cccv_split=None,
):
    """Make the step table of ``cell`` (see ``CellpyCell.make_step_table``)."""
    # TODO: @jepe - include option for omitting steps
    # TODO: @jepe  - make it is possible to update only new data

    if all_steps:
        warnings.warn("all_steps will be deprecated, use usteps instead", FutureWarning, stacklevel=3)
        usteps = True

    cell_metadata.guard_mixed_cycle_modes(cell)

    time_00 = time.time()

    if profiling:
        print("PROFILING MAKE_STEP_TABLE".center(80, "="))

    # cellpy-core seam: delegate the per-step table computation to the core
    # (``make_core_step_table`` -> ``summarizers.make_step_table``). cellpy keeps
    # orchestration here: deprecation handling above, resolving the absolute
    # nominal capacity for the C-rate, and supplying the instrument resolution
    # limits (``cell.raw_limits``). Both ``nom_cap`` (absolute) and
    # ``raw_limits`` are passed across the seam by value.
    if cccv_split is not None:
        cell.data.cccv_split = checked_cccv_split(cccv_split)
    nom_cap_abs = None
    if add_c_rate:
        # remark that no unit conversion is done with the current values!
        logger.debug("resolving nominal capacity for c-rate")
        nom_cap_abs = summaries.absolute_nominal_capacity(cell, cell.data, nom_cap_specifics=nom_cap_specifics)

    core_kwargs = dict(
        raw_limits=cell.raw_limits,
        step_specifications=step_specifications,
        short=short,
        override_step_types=override_step_types,
        override_raw_limits=override_raw_limits,
        usteps=usteps,
        add_c_rate=add_c_rate,
        nom_cap=nom_cap_abs,
        skip_steps=skip_steps,
        sort_rows=sort_rows,
        from_data_point=from_data_point,
        **cccv_split_kwargs(cell),
    )
    if usteps and cell.cycle_opening is not None:
        raise ValueError("cycle_opening does not support usteps=True")
    earlier_steps = cell.data.steps
    result = cell.core.make_core_step_table(cell.data, **core_kwargs)
    # Step types the caller gave are left as they are.
    label_eis = from_data_point is None and step_specifications is None
    if label_eis:
        eis.label_eis_steps(cell, keep_step_numbers=override_step_types or ())

    if from_data_point is None and cell.cycle_opening is not None:
        try:
            renumbered = _renumber_cycles(cell, cell.cycle_opening)
        except ValueError:  # refused: leave the cell as it was
            cell.data.steps = earlier_steps
            raise
        if renumbered:
            cell.core.make_core_step_table(cell.data, **core_kwargs)
            if label_eis:
                eis.label_eis_steps(cell, keep_step_numbers=override_step_types or ())

    logger.debug(f"(dt: {(time.time() - time_00):4.2f}s)")

    if from_data_point is not None:
        return result

    return cell


def checked_cccv_split(value) -> Union[bool, List[int]]:
    """``value`` as it is stored on the cell: a bool or a list of step numbers."""
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        numbers = list(value)
        if all(isinstance(number, Integral) and not isinstance(number, bool) for number in numbers):
            return [int(number) for number in numbers] or False
    raise ValueError(f"cccv_split must be True, False or a list of step numbers (got {value!r})")


def cccv_split_kwargs(cell: "CellpyCell") -> dict:
    """The keyword that makes cellpy-core split the CCCV steps of this cell; empty if it should not."""
    if not cell.data.cccv_split:
        return {}
    if not cell.native_schema:
        raise ValueError("cccv_split needs a native-schema cell (the cellpy 2 default)")
    return {"cccv_split": cell.data.cccv_split}


def _renumber_cycles(cell: "CellpyCell", opening: str) -> bool:
    """Renumber the raw cycles so each opens with ``opening``; True if any changed.

    Runs cellpy-core ``renumber_cycles`` on the schema columns of ``raw``
    and the current step table, then writes ``cycle_num`` and the
    cycle-cumulative capacity / energy columns back onto ``raw`` by row
    position. The caller rebuilds the step table; a summary made before is
    dropped.
    """
    import polars as pl
    from cellpycore import renumber_cycles
    from cellpycore.cell_core import Data as CoreData

    from cellpy.readers import curation
    from cellpy.readers.native_core import _core_raw

    if not cell.native_schema:
        raise ValueError("cycle_opening needs a native-schema cell (the cellpy 2 default)")
    schema = cell.core.schema
    raw = cell.data.raw
    tmp = CoreData()
    tmp.raw = _core_raw(raw, schema).with_row_index("__row")
    tmp.steps = pl.from_pandas(cell.data.steps)
    new_raw = renumber_cycles(tmp, schema=schema, opening=opening).raw.sort("__row")  # type: ignore[union-attr, arg-type]

    cycle_col = schema.raw.cycle_num
    if (new_raw[cycle_col].to_numpy() == raw[cycle_col].to_numpy()).all():
        return False
    curation.refuse_cleaned(cell.data, "renumbering the cycles (cycle_opening)")
    columns = [
        cycle_col,
        schema.raw.cumulative_charge_capacity,
        schema.raw.cumulative_discharge_capacity,
        schema.raw.cumulative_charge_energy,
        schema.raw.cumulative_discharge_energy,
    ]
    for column in columns:
        if column in raw.columns:
            values = externals.pandas.Series(new_raw[column].to_numpy(), index=raw.index)
            raw[column] = values.astype(raw[column].dtype)
    summary = cell.data.summary
    if summary is not None and not summary.empty:
        logger.info("cycle_opening: cycles renumbered; dropping the stale summary")
        cell.data.summary = externals.pandas.DataFrame()
    return True


def load_step_specifications(cell: "CellpyCell", file_name, short=False):
    """Make the step table with step types from a file (see ``CellpyCell.load_step_specifications``)."""
    step_specs = externals.pandas.read_csv(file_name, sep=config.reader.sep)
    if "step" not in step_specs.columns:
        logger.info("Missing column: step")
        raise IOError

    if "type" not in step_specs.columns:
        logger.info("Missing column: type")
        raise IOError

    if not short and "cycle" not in step_specs.columns:
        logger.info("Missing column: cycle")
        raise IOError

    cell.make_step_table(step_specifications=step_specs, short=short)


def validate_step_table(cell: "CellpyCell", simple=False) -> bool:
    """Check the step table against raw: the number of cycles and, unless ``simple``, of steps in each cycle."""
    step_index_header = cell.schema.raw.step_num
    logger.debug(f"-validating step table ({step_index_header=!r})")
    d = cell.data.raw
    s = cell.data.steps

    if not cell.data.has_steps:
        return False

    no_cycles_raw = externals.numpy.amax(d[cell.schema.raw.cycle_num])
    no_cycles_step_table = externals.numpy.amax(s[cell.schema.steps.cycle_num])

    if simple:
        logger.debug("  (simple)")
        if no_cycles_raw == no_cycles_step_table:
            return True
        else:
            return False

    else:
        validated = True
        if no_cycles_raw != no_cycles_step_table:
            logger.debug("  differ in no. of cycles")
            validated = False
        else:
            for j in range(1, no_cycles_raw + 1):
                cycle_number = j
                no_steps_raw = len(
                    externals.numpy.unique(
                        d.loc[
                            d[cell.schema.raw.cycle_num] == cycle_number,
                            cell.schema.raw.step_num,
                        ]
                    )
                )
                # unique: a split CCCV step has two rows with the same step number
                no_steps_step_table = len(
                    externals.numpy.unique(
                        s.loc[
                            s[cell.schema.steps.cycle_num] == cycle_number,
                            cell.schema.steps.step_num,
                        ]
                    )
                )
                if no_steps_raw != no_steps_step_table:
                    validated = False
        return validated
