"""Merge cells: the code behind ``CellpyCell.merge``.

Works on native column names. ``Data`` objects with cellpy 1 names
(``native_schema=False``) are translated to native before the merge, and the
target back to its own names afterwards (`_native_names`, `_as_native`); that
goes with the legacy runtime (X3).

**Continuation** (`continuation_fold`): the files are the same test, resumed.
Cycles, data points and test time go on from the ones before.

**Campaign** (`campaign_fold`, `campaign_fold_many`): the sources are different
tests, folded into one multi-test ``Data`` object:
each source keeps its identity via a distinct compact ``test_id`` stamped on the
raw frame, and its metadata becomes a record in the per-test collection
(``Data.tests``). Cycle numbers are renumbered to be globally
unique by default; with ``renumber_cycles=False`` (unblocked by
cellpycore 0.2.2 carrying ``test_id`` through the bridge) the sources keep
their original cycle numbers and the identifying key becomes
``(test_id, cycle)`` — cycle-keyed consumers then see the union of matching
cycles. Data points are always offset to stay globally unique.
``test_time`` / ``date_time`` are *not* shifted — campaign sources have
independent timelines (mirrors ``cellpycore.merge.merge_data``).

This intentionally mirrors the semantics of ``cellpycore.merge.merge_data`` +
``cellpycore.metadata.io.merge_test_meta``; those cannot replace it: the first
returns a bare ``Data`` without metadata and carries cumulative summary columns
forward when cycles are renumbered, and the metadata helper does not return the
``test_id`` remap needed to keep frames and records consistent.

Note the compact-key policy: the raw ``test_id`` column is overwritten with
compact keys (0, 1, 2, ...) at merge time — tester-assigned ids (e.g. Arbin's
``Test_ID``) remain available as provenance in
``meta_test_dependent.test_ID`` / ``TestMeta.cell``-level metadata.
"""

import contextlib
import copy
import dataclasses
import datetime
import logging
from typing import TYPE_CHECKING, Any, Dict, List, Union

from cellpy.parameters.cell_schema import default_schema

from cellpy.parameters.internal_settings import get_headers_normal
from cellpy.readers import data_structures as ds
from cellpy.readers import curation, test_meta
from cellpy.readers.cellpy_file import translate

from . import externals as externals

if TYPE_CHECKING:
    from cellpy.readers.cellreader import CellpyCell

logger = logging.getLogger(__name__)


def merge(cell: "CellpyCell", cells, mode="campaign", renumber_cycles=True, **kwargs) -> "CellpyCell":
    """Merge other cells into ``cell``. See `cellpy.readers.cellreader.CellpyCell.merge`."""
    if cells is None:
        raise TypeError(
            "merge() requires the cells/datasets to merge into this one (a CellpyCell/Data or a sequence of them)"
        )
    if mode not in ("campaign", "continuation"):
        raise ValueError(f"unknown merge mode: {mode!r}")
    if isinstance(cells, (type(cell), ds.Data)):
        cells = [cells]
    sources = [c if isinstance(c, ds.Data) else c.data for c in cells]
    for data in (cell.data, *sources):
        curation.refuse_cleaned(data, "merge()")

    cccv_split = _joined_cccv_split([cell.data, *sources])

    logger.info(f"Merging ({mode})")
    if mode == "continuation":
        for source in sources:
            cell.data = continuation_fold(cell.data, source, tester=cell.tester, **kwargs)
    else:
        campaign_fold_many(cell.data, sources, renumber_cycles=renumber_cycles, **kwargs)
    cell.data.cccv_split = cccv_split

    if cell.native_schema:
        # Native frames always have a test_id; also covers a native cell that was given legacy-named data.
        translate.to_native(cell.data)
    else:
        # An empty legacy cell can have taken over a native source.
        translate.to_legacy(cell.data, injected_test_id=False)
    if mode == "campaign":
        _warn_if_mixed_cycle_modes(cell.data)
    return cell


def _joined_cccv_split(sources) -> Union[bool, List[int]]:
    """The ``cccv_split`` that splits every step that at least one of the ``Data`` objects splits."""
    choices: List[Any] = [data.cccv_split for data in sources]
    if any(choice is True for choice in choices):
        return True
    return sorted({number for choice in choices if choice for number in choice}) or False


def _warn_if_mixed_cycle_modes(data) -> None:
    modes = test_meta.cycle_modes_in_data(data)
    if len(modes) > 1:
        logger.warning(
            f"merged object stores tests with different cycle_modes "
            f"{sorted(modes)}; computing steps/summary will raise "
            f"MixedCycleModesError until per-test engine polarity lands"
        )


# --- cellpy 1 column names (goes with the legacy runtime, X3) -------------------


def _has_legacy_names(data) -> bool:
    return get_headers_normal().data_point_txt in data.raw.columns


def _as_native(data):
    """A copy of ``data`` with its own frames, under native names. The rows are shared until changed."""
    native = copy.copy(data)
    native.raw = translate.raw_to_native(data.raw)
    native.steps = translate.steps_to_native(data.steps)
    native.summary = translate.summary_to_native(data.summary)
    return native


@contextlib.contextmanager
def _native_names(data):
    """Give ``data`` native column names inside the block, and its own names back afterwards."""
    if not _has_legacy_names(data):
        yield
        return
    data.raw = translate.raw_to_native(data.raw)
    data.steps = translate.steps_to_native(data.steps)
    data.summary = translate.summary_to_native(data.summary)
    try:
        yield
    finally:
        translate.to_legacy(data, injected_test_id=False)


# --- continuation ----------------------------------------------------------------


def max_or(frame, column, previous):
    """Running max of ``column`` over the frames seen so far (``None`` = none yet)."""
    if column not in frame.columns or not len(frame):
        return previous
    current = frame[column].max()
    return current if previous is None else max(previous, current)


def shift_continuation_raw(
    raw, *, last_data_point, last_cycle, diff_time, data_point_col, cycle_col, test_time_col
) -> None:
    """Offset a continuation file's raw (in place) to follow the frames before it.

    Data points and cycles continue from the last ones seen; test time is
    shifted by the difference between the two files' start times. Same
    arithmetic as a multi-file ``from_raw`` / ``merge(mode="continuation")``.
    """
    raw[data_point_col] = raw[data_point_col] + (last_data_point or 0)
    raw[cycle_col] = raw[cycle_col] + (last_cycle or 0)
    raw[test_time_col] = raw[test_time_col] + diff_time


def continuation_time_shift(start_time_1, start_time_2, *, tester=None) -> float:
    """Seconds between two files' start times (test-time offset of the second).

    Accepts the loader values (datetimes; Excel day numbers for arbin_res)
    and the ISO strings a cellpy-file round trip gives back.
    """

    def as_datetime(value):
        if isinstance(value, str):
            return datetime.datetime.fromisoformat(value)
        if tester in ["arbin_res"]:
            return ds.xldate_as_datetime(value)
        return value

    diff_time = (as_datetime(start_time_2) - as_datetime(start_time_1)).total_seconds()
    if diff_time < 0:
        logger.warning("Wow! your new dataset is older than the old!")
    logger.debug(f"diff time: {diff_time}")
    return diff_time


def continuation_fold(left, right, *, tester=None, merge_summary=False, merge_step_table=False, recalc=True):
    """Fold ``right`` into ``left`` as the next file of the same test, and return the result.

    Changes ``left`` in place; never changes ``right``. When ``left`` has no
    raw data the result is a copy of ``right`` instead.

    Args:
        left: the ``Data`` object to add to.
        right: the ``Data`` object that follows it.
        tester: the instrument name; Arbin ``.res`` start times are Excel day numbers.
        merge_summary: also join the summaries (cumulative columns are not carried forward).
        merge_step_table: also join the step tables.
        recalc: renumber cycles and data points, and shift test time, to go on from ``left``.
    """
    if left.raw.empty:
        logger.debug("the first dataset is empty: the result is the second")
        return _independent_copy(right)

    if right.raw.empty:
        logger.debug("the second dataset is empty: nothing to add")
    else:
        with _native_names(left):
            _continue_frames(
                left,
                _as_native(right),
                tester=tester,
                merge_summary=merge_summary,
                merge_step_table=merge_step_table,
                recalc=recalc,
            )
        if not isinstance(left.loaded_from, (list, tuple)):
            left.loaded_from = [left.loaded_from]
        left.loaded_from.append(right.loaded_from)  # type: ignore[union-attr]

    left.raw_data_files.extend(right.raw_data_files)
    left.raw_data_files_length.extend(right.raw_data_files_length)
    return left


def _independent_copy(data):
    """A copy of ``data`` that later changes do not carry back from. The rows are shared until changed."""
    frames = (data.raw, data.steps, data.summary)
    return copy.deepcopy(data, memo={id(frame): frame.copy(deep=False) for frame in frames})


def _continue_frames(left, right, *, tester, merge_summary, merge_step_table, recalc) -> None:
    """Join the frames of ``right`` (a copy, may be changed) to those of ``left``. Native names."""
    schema = default_schema()
    last_data_point = last_cycle = 0
    diff_time: float = 0
    if recalc:
        diff_time = continuation_time_shift(
            left.meta_common.start_datetime, right.meta_common.start_datetime, tester=tester
        )
        last_data_point = max_or(left.raw, schema.raw.datapoint_num, None) or 0
        last_cycle = max_or(left.raw, schema.raw.cycle_num, None) or 0
        shift_continuation_raw(
            right.raw,
            last_data_point=last_data_point,
            last_cycle=last_cycle,
            diff_time=diff_time,
            data_point_col=schema.raw.datapoint_num,
            cycle_col=schema.raw.cycle_num,
            test_time_col=schema.raw.test_time,
        )
    left.raw = externals.pandas.concat([left.raw, right.raw], ignore_index=True)

    if merge_summary:
        summary_cols = schema.cycle
        if _summary_mergeable(left.summary) and _summary_mergeable(right.summary):
            if recalc:
                # The summary's own last cycle, also for the step table below.
                last_cycle = max(left.summary[summary_cols.cycle_num])
                shift_continuation_raw(
                    right.summary,
                    last_data_point=last_data_point,
                    last_cycle=last_cycle,
                    diff_time=diff_time,
                    data_point_col=summary_cols.datapoint_num_last,
                    cycle_col=summary_cols.cycle_num,
                    test_time_col=summary_cols.last_test_time,
                )
            left.summary = externals.pandas.concat([left.summary, right.summary], ignore_index=True)
        else:
            logger.info("The summary is not complete - run make_summary()")

    if merge_step_table:
        if left.has_steps and right.has_steps:
            if recalc:
                right.steps[schema.step.cycle_num] = right.steps[schema.step.cycle_num] + last_cycle
            left.steps = externals.pandas.concat([left.steps, right.steps], ignore_index=True)
        else:
            logger.debug("could not merge step tables (non-existing) - create them first!")


# --- campaign --------------------------------------------------------------------


def _next_free(used) -> int:
    candidate = 0
    while candidate in used:
        candidate += 1
    return candidate


def normalize_test_id_column(data) -> None:
    """Stamp the compact ``test_id`` key onto ``data.raw`` (in place).

    For a non-campaign object (no extra test records) the column is created or
    *overwritten* with ``data.active_test_id`` — tester-assigned ids that some
    loaders (e.g. arbin_res) put in this column are provenance, not the
    grouping key. Campaign objects already carry compact ids; left untouched.
    """
    hdr = default_schema().raw.test_id
    if data._extra_tests:
        if hdr not in data.raw.columns:
            raise ValueError("campaign object without a test_id column in raw - cannot merge")
        return
    data.raw[hdr] = data.active_test_id


def fold_test_metadata(left, right) -> Dict[int, int]:
    """Fold ``right``'s per-test records into ``left`` and return the id map.

    Mirrors ``cellpycore.metadata.io.merge_test_meta`` priority semantics
    (earlier records keep their ids; colliding later ids get the next free
    one), but returns the ``{old_id: new_id}`` map so the raw frames can be
    remapped consistently. ``right`` is never mutated (records are copied via
    ``dataclasses.replace``).
    """
    used = set(left.tests.test_ids)
    id_map: Dict[int, int] = {}
    for record in right.tests:
        target = record.test_id if record.test_id not in used else _next_free(used)
        id_map[record.test_id] = target
        left.set_test_meta(dataclasses.replace(record, test_id=target))
        used.add(target)
    return id_map


def campaign_fold(left, right, *, merge_steps=True, merge_summary=True, renumber_cycles=True) -> None:
    """Fold ``right`` (a ``Data`` object) into ``left`` as a distinct test.

    Mutates ``left`` in place; never mutates ``right``. See the module
    docstring for the semantics (compact test_id stamping, cycle renumbering
    by default / original per-test numbering with ``renumber_cycles=False``,
    no time shifting, per-test metadata records).
    """
    with _native_names(left):
        _campaign_fold(
            left,
            _as_native(right),
            merge_steps=merge_steps,
            merge_summary=merge_summary,
            renumber_cycles=renumber_cycles,
        )


def _campaign_fold(left, right, *, merge_steps, merge_summary, renumber_cycles) -> None:
    """`campaign_fold` on native names; ``right`` is a copy whose frames may be changed."""
    schema = default_schema()
    test_id_hdr = schema.raw.test_id
    cyc_steps_hdr = schema.step.cycle_num
    cyc_summary_hdr = schema.cycle.cycle_num
    dp_summary_hdr = schema.cycle.datapoint_num_last
    point_first = schema.step.datapoint_num_first
    point_last = schema.step.datapoint_num_last

    if right.raw.empty:
        logger.warning("campaign merge: skipping a source with empty raw data")
        return
    if left.raw.empty:
        raise ValueError("campaign merge: the target object has empty raw data")

    if dict(left.raw_units) != dict(right.raw_units):
        raise ValueError(
            f"campaign merge: raw_units differ between sources "
            f"({left.raw_units} vs {right.raw_units}); convert first"
        )
    if dict(left.raw_limits) != dict(right.raw_limits):
        logger.warning("campaign merge: raw_limits differ between sources; keeping the " "target's limits")

    normalize_test_id_column(left)
    id_map = fold_test_metadata(left, right)

    right_raw = right.raw
    if right._extra_tests:
        if test_id_hdr not in right_raw.columns:
            raise ValueError("campaign source without a test_id column in raw - cannot merge")
        right_raw[test_id_hdr] = right_raw[test_id_hdr].map(lambda v: id_map[int(v)])
    else:
        right_raw[test_id_hdr] = id_map[right.active_test_id]

    dp_hdr = schema.raw.datapoint_num
    cyc_raw_hdr = schema.raw.cycle_num
    dp_offset = int(left.raw[dp_hdr].max())
    # Data points must stay globally unique (fid / step lookups key on them).
    # Cycles are renumbered only when requested — with renumber_cycles=False
    # the key is (test_id, cycle) and cycle numbers repeat across tests (#529).
    cycle_offset = int(left.raw[cyc_raw_hdr].max()) if renumber_cycles else 0
    right_raw[dp_hdr] = right_raw[dp_hdr] + dp_offset
    right_raw[cyc_raw_hdr] = right_raw[cyc_raw_hdr] + cycle_offset

    left.raw = externals.pandas.concat([left.raw, right_raw], ignore_index=True)

    # steps: offset + stamp test_id when both sides carry a step table,
    # else clear so the user re-runs make_step_table on the merged object.
    if merge_steps and not left.steps.empty and not right.steps.empty:
        left_steps = left.steps
        if test_id_hdr not in left_steps.columns:
            left_steps = left_steps.copy()
            left_steps[test_id_hdr] = _steps_test_id_from_raw(left, left_steps, point_first)
        right_steps = right.steps
        right_steps[cyc_steps_hdr] = right_steps[cyc_steps_hdr] + cycle_offset
        for col in (point_first, point_last):
            if col in right_steps.columns:
                right_steps[col] = right_steps[col] + dp_offset
        right_steps[test_id_hdr] = _steps_test_id_from_raw(left, right_steps, point_first)
        left.steps = externals.pandas.concat([left_steps, right_steps], ignore_index=True)
    else:
        if merge_steps and not (left.steps.empty and right.steps.empty):
            logger.info("campaign merge: step tables incomplete - run make_step_table()")
        left.steps = externals.pandas.DataFrame()

    # summary: offset cycle/data_point; deliberately NO cumulative
    # carry-forward - per-test resets are the correct campaign semantics.
    summary_ok = (
        merge_summary
        and not left.summary.empty
        and not right.summary.empty
        and cyc_summary_hdr in left.summary.columns
        and cyc_summary_hdr in right.summary.columns  # arbin stats-frame guard
    )
    if summary_ok:
        right_summary = right.summary
        right_summary[cyc_summary_hdr] = right_summary[cyc_summary_hdr] + cycle_offset
        if dp_summary_hdr in right_summary.columns:
            right_summary[dp_summary_hdr] = right_summary[dp_summary_hdr] + dp_offset
        # test_id: bridge summaries carry it since cellpycore 0.2.2 (#136);
        # remap the right side onto its new ids (mirrors the raw handling).
        if test_id_hdr in right_summary.columns:
            if right._extra_tests:
                right_summary[test_id_hdr] = right_summary[test_id_hdr].map(lambda v: id_map[int(v)])
            else:
                right_summary[test_id_hdr] = id_map[right.active_test_id]
        left.summary = externals.pandas.concat([left.summary, right_summary], ignore_index=True)
    else:
        if merge_summary and not (left.summary.empty and right.summary.empty):
            logger.info("campaign merge: summaries incomplete - run make_summary()")
        left.summary = externals.pandas.DataFrame()

    # provenance bookkeeping
    left.raw_data_files.extend(right.raw_data_files)
    left.raw_data_files_length.extend(right.raw_data_files_length)
    if not isinstance(left.loaded_from, list):
        left.loaded_from = [left.loaded_from]
    left.loaded_from.append(right.loaded_from)  # type: ignore[union-attr]


def _steps_test_id_from_raw(data, steps, point_first_col):
    """Look up each step row's ``test_id`` from the (merged) raw frame via the
    step's first data point."""
    cols = default_schema().raw
    mapping = (
        data.raw[[cols.datapoint_num, cols.test_id]]
        .drop_duplicates(subset=cols.datapoint_num)
        .set_index(cols.datapoint_num)[cols.test_id]
    )
    return steps[point_first_col].map(mapping)


def campaign_fold_many(left, rights, *, merge_steps=True, merge_summary=True, renumber_cycles=True) -> None:
    """`campaign_fold` of every source in ``rights`` into ``left``, in order, with one concat per frame.

    Gives the same ``left`` as calling `campaign_fold` once per source, but
    the raw, step and summary frames are joined once at the end instead of
    once per source (which copies the growing frames again for every source).
    """
    with _native_names(left):
        _campaign_fold_many(
            left,
            [_as_native(right) for right in rights],
            merge_steps=merge_steps,
            merge_summary=merge_summary,
            renumber_cycles=renumber_cycles,
        )


def _campaign_fold_many(left, rights, *, merge_steps, merge_summary, renumber_cycles) -> None:
    """`campaign_fold_many` on native names; ``rights`` are copies whose frames may be changed."""
    schema = default_schema()
    test_id_hdr = schema.raw.test_id
    dp_hdr = schema.raw.datapoint_num
    cyc_raw_hdr = schema.raw.cycle_num
    cyc_steps_hdr = schema.step.cycle_num
    cyc_summary_hdr = schema.cycle.cycle_num
    dp_summary_hdr = schema.cycle.datapoint_num_last
    point_first = schema.step.datapoint_num_first
    point_last = schema.step.datapoint_num_last

    rights = [right for right in rights if not _skip_empty(right)]
    if not rights:
        return
    if left.raw.empty:
        raise ValueError("campaign merge: the target object has empty raw data")

    normalize_test_id_column(left)
    steps_ok = merge_steps and not left.steps.empty and all(not right.steps.empty for right in rights)
    summary_ok = (
        merge_summary
        and _summary_mergeable(left.summary)
        and all(_summary_mergeable(right.summary) for right in rights)
    )

    raws = [left.raw]
    steps = []
    summaries = [left.summary] if summary_ok else []
    if steps_ok:
        left_steps = left.steps
        if test_id_hdr not in left_steps.columns:
            left_steps = left_steps.copy()
            left_steps[test_id_hdr] = _steps_test_id_from_raw(left, left_steps, point_first)
        steps.append(left_steps)
    dp_max = int(left.raw[dp_hdr].max())
    cycle_max = int(left.raw[cyc_raw_hdr].max())
    for right in rights:
        _check_units(left, right)
        id_map = fold_test_metadata(left, right)

        right_raw = right.raw
        if right._extra_tests:
            if test_id_hdr not in right_raw.columns:
                raise ValueError("campaign source without a test_id column in raw - cannot merge")
            right_raw[test_id_hdr] = right_raw[test_id_hdr].map(lambda v, id_map=id_map: id_map[int(v)])
        else:
            right_raw[test_id_hdr] = id_map[right.active_test_id]
        dp_offset = dp_max
        cycle_offset = cycle_max if renumber_cycles else 0
        right_raw[dp_hdr] = right_raw[dp_hdr] + dp_offset
        right_raw[cyc_raw_hdr] = right_raw[cyc_raw_hdr] + cycle_offset
        dp_max = max(dp_max, int(right_raw[dp_hdr].max()))
        cycle_max = max(cycle_max, int(right_raw[cyc_raw_hdr].max()))
        raws.append(right_raw)

        if steps_ok:
            right_steps = right.steps
            right_steps[cyc_steps_hdr] = right_steps[cyc_steps_hdr] + cycle_offset
            for col in (point_first, point_last):
                if col in right_steps.columns:
                    right_steps[col] = right_steps[col] + dp_offset
            # data points are unique across sources, so this source's raw is enough
            mapping = right_raw[[dp_hdr, test_id_hdr]].drop_duplicates(subset=dp_hdr).set_index(dp_hdr)[test_id_hdr]
            right_steps[test_id_hdr] = right_steps[point_first].map(mapping)
            steps.append(right_steps)

        if summary_ok:
            right_summary = right.summary
            right_summary[cyc_summary_hdr] = right_summary[cyc_summary_hdr] + cycle_offset
            if dp_summary_hdr in right_summary.columns:
                right_summary[dp_summary_hdr] = right_summary[dp_summary_hdr] + dp_offset
            if test_id_hdr in right_summary.columns:
                if right._extra_tests:
                    right_summary[test_id_hdr] = right_summary[test_id_hdr].map(lambda v, id_map=id_map: id_map[int(v)])
                else:
                    right_summary[test_id_hdr] = id_map[right.active_test_id]
            summaries.append(right_summary)

        left.raw_data_files.extend(right.raw_data_files)
        left.raw_data_files_length.extend(right.raw_data_files_length)
        if not isinstance(left.loaded_from, list):
            left.loaded_from = [left.loaded_from]
        left.loaded_from.append(right.loaded_from)  # type: ignore[union-attr]

    left.raw = externals.pandas.concat(raws, ignore_index=True)
    if steps_ok:
        left.steps = externals.pandas.concat(steps, ignore_index=True)
    else:
        if merge_steps and not (left.steps.empty and all(right.steps.empty for right in rights)):
            logger.info("campaign merge: step tables incomplete - run make_step_table()")
        left.steps = externals.pandas.DataFrame()
    if summary_ok:
        left.summary = externals.pandas.concat(summaries, ignore_index=True)
    else:
        if merge_summary and not (left.summary.empty and all(right.summary.empty for right in rights)):
            logger.info("campaign merge: summaries incomplete - run make_summary()")
        left.summary = externals.pandas.DataFrame()


def _skip_empty(right) -> bool:
    if right.raw.empty:
        logger.warning("campaign merge: skipping a source with empty raw data")
        return True
    return False


def _summary_mergeable(summary) -> bool:
    # the cycle column check guards against arbin stats frames
    return not summary.empty and default_schema().cycle.cycle_num in summary.columns


def _check_units(left, right) -> None:
    if dict(left.raw_units) != dict(right.raw_units):
        raise ValueError(
            f"campaign merge: raw_units differ between sources ({left.raw_units} vs {right.raw_units}); convert first"
        )
    if dict(left.raw_limits) != dict(right.raw_limits):
        logger.warning("campaign merge: raw_limits differ between sources; keeping the target's limits")
