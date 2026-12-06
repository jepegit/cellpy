# Issue #888: handle Reference Performance Tests

Source: https://github.com/jepegit/cellpy/issues/888

Labels: `new feature`, `cellpy2-stage5`. Milestone on GitHub is still `v.2.2`.
The 2026-12-05 task list moves this to 2.3 after the `v2.2.0` tag. Do not
move the milestone from a worker branch.

Jan's comment on 2026-12-04: the sketch's `rpg` is a typo. The name is RPT.

## Original issue text

A typical lifetime test of a commercial cell consists of a set of tests, where particular tests typically are called reference performance tests  (RPT), typically a highly controlled, standardized test sequence used to measure a cell's baseline capacity, internal resistance, and health at regular intervals during a long-term aging experiment.

A reference performance test is typically performed at given intervals (though, not necessarily consistent intervals). One such test can in principle consist of a collection of separate sub-tests/cycles.

We need a way to allow for users to filter on RPTs; this will most likely involve a specific combination of filters together. It might also include filtering on a specific temperature (note that due to inaccuracies in both measurements and settings, we need some "slack" or "delta" on the filters).

Could for example implement something allow for this work-flow:

```python

rpg = ReferencePerformanceTest(
     something1=something1,
     something2=something2,
     ....
)

rpg_2 = ReferencePerformanceTest(
     something1=something3,
     something4=something4,
     ....
)

# OR/AND

rpg = c.meta.something.rpg...

# also consider including it in users config (default rpg).

my_slow_capacity_cycles = c.get_cap(filter=rpg)
my_cycle_summary_of_ir_char_test = c.get_cycle_summary(filter=rpg)

```

Note that we should also allow users to filter on simpler criterias (i.e. only c-rate). So, filter machinery should be able to take single filters, several filters, and structured filters (like RPG).

The IFE library VLT (only private repository, so ask IFE developer to give access if you dont have it available) contains a solution used for filtering that we migh draw inspiration / copy parts of.

Additional bonus task: ability to show which cycles are contained in a RPG (raw plot with RPG, or summary plots labelling RPGs) - this will make it much easier for users to "tune" their "rpg-filters".
