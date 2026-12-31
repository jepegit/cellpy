# Clean raw data

Real data has voltage spikes, uneven logging and more rows than you need.
`c.clean` fixes that **without losing the original**: each step gives you a new
cell, and the measured data stays with it in memory.

```python
cleaned = c.clean.remove_spikes(threshold=0.05)
smaller = cleaned.clean.downsample(every=60)
```

`c` is not changed. The step table and summary of the new cell are made again
from the cleaned data, the way `cellpy.get` makes them.

## The steps

| Step | What it does |
| --- | --- |
| `remove_spikes(threshold, column=None, window=5)` | Drops rows where the value is more than `threshold` from the median of the `window` rows around it. The threshold is in the unit of the column. The default column is the voltage. |
| `interpolate(every)` | Puts the data on an even time grid, `every` seconds between the rows. Decimal numbers and dates are interpolated linearly in test time; other columns take the value of the row before. The data points are numbered again. |
| `downsample(every)` | Keeps the first row in each interval of `every` seconds. Rows are picked, not averaged. |

All of them work inside one step at a time and keep its first and last row
as measured. The end capacities and end voltages of the steps are therefore the
same as before.

A few things to know about `remove_spikes`:

- A steady rise or fall is never a spike, however steep.
- With `window=5`, spikes of up to two rows are found. Use a larger window for
  longer ones.
- The first and last `window // 2` rows of each step are not checked, because
  the jump at a step change looks just like a spike.
- A short pulse *inside* one step number can be taken for a spike. Compare
  before and after if your protocol has those.

And about `interpolate` and `downsample`:

- `interpolate` stops with an error if the test time goes backwards inside a
  step. Arbin files can have this where the tester was restarted.
  `downsample` works on such files.
- They thin out impedance sweeps too. Get the [spectra](eis.md) from the
  original cell.

## See what was done, and undo it

```python
smaller.is_original()      # False
for step in smaller.history():
    print(step)
# remove_spikes(threshold=0.05, column='potential', window=5)
# downsample(every=60.0)

original = smaller.revert_to_original()   # a new cell with the measured data
```

The same steps on the same raw data always give the same result.

## A test that is still running

`update()` and `append_raw()` work on a cleaned cell. The new rows are added to
the original data and all the steps are done again, so the result is the same as
loading the whole file and cleaning it then.

## Saving

A cellpy-file cannot hold both the original data and the cleaning steps yet, so
`save()` on a cleaned cell raises an error. Choose one:

```python
cleaned.revert_to_original().save("cell.cellpy")            # the measured data
cleaned.save("cell_cleaned.cellpy", only_processed=True)    # the cleaned data
```

A file saved with `only_processed=True` remembers its `history()`, but the
original data is not in it: a cell opened from it cannot be reverted, updated or
cleaned again. cellpy does not let it replace a file with original data.

## Do this before you clean

- Correct cycle numbers and counters: `cycle_opening`, `reset_counters_at`,
  `mod_raw_split_cycle`.
- Merge cells: `merge`.
- Open the file with its raw data. A cell opened with `load_raw=False` has
  nothing to clean.
