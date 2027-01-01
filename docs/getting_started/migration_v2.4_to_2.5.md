# Migrating from cellpy 2.4 to 2.5

cellpy **2.5** removes the names that warned *"removed in 2.5"*. **If your code
runs on 2.4 without `DeprecationWarning`s, these removals do not affect it**,
except for the six `prms` settings below, which now stop working silently. What
still warns, and when it goes, is listed in
[`DEPRECATIONS.md`](../reference/deprecations.md).

## Numbers that can change

- **A new mass on a saved cell.** `cellpy.get("x.cellpy", mass=...)` now updates
  the summary to the new mass. In 2.4 the cell got the new mass, but the mAh/g
  values were still for the saved one. The same goes for `area`,
  `nominal_capacity`, `nom_cap_specifics`, `cycle_mode` and `units`, and for a
  batch whose journal has another mass than the saved cell. Pass
  `auto_summary=False` to keep the saved summary.
- **Arbin `.h5` exports with repeated data points** could give wrong capacities.
  Load such files from raw again; saved cells keep the old numbers.
- **`cellpy.get(raw_file, cellpy_file="x.cellpy")`** opens the `.cellpy` file when
  the raw file is unchanged, so changes you saved in it are kept. In 2.4 the raw
  file was read again every time.

## Packages that now need an extra

Plain `cellpy` no longer installs the packages that serve one instrument family
or a few commands. Add the extra if you use them:

| You use | Install |
|---|---|
| Arbin `.res` files on Windows, or Arbin SQL Server | `pip install "cellpy[arbin]"` |
| `cellpy new` or `cellpy pull` | `pip install "cellpy[cli]"` |
| `ssh://`, `sftp://` or `scp://` paths | `pip install "cellpy[remote]"` |

Extras combine, for example `"cellpy[batch,arbin]"`, and `cellpy[all]` has them
all. Reading `.res` files on Linux and macOS needs only `mdbtools`. An existing
environment keeps the packages when you upgrade with pip; a new one does not get them.
The conda package includes them.

## Removed names

| Removed in 2.5 | Use instead |
|---|---|
| `cellpy.utils.ica` (the whole module) | `cellpy.ica` (`from cellpy import ica`), the same functions |
| `cellpy.utils.collectors` (the whole module) | `cellpy.collect` for the collectors, `cellpy.plotting` for `load_figure`, `save_matplotlib_figure`, `legend_replacer`, `remove_markers` and `collected_plot` |
| `cellpy.collect.IcaOptions` | `cellpy.ica.IcaOptions`, with `cycles=` / `transforms=` given to `collect_ica` / `collect_dva` |
| `cellpy.utils.helpers.concat_summaries` | `cellpy.collect.collect_summaries` |

```python
# before
from cellpy.collect import IcaOptions, collect_ica
collect_ica(b, options=IcaOptions(cycles=(1, 2), voltage_resolution=0.005))

# now
from cellpy import ica
from cellpy.collect import collect_ica
collect_ica(b, options=ica.IcaOptions(voltage_resolution=0.005), cycles=(1, 2))
```

## Loader settings in `prms`

Six private settings in `cellpy.parameters.prms` are gone. Python lets you
assign to a name that does not exist, so a script that still sets one of them
**gets no error, and the value is ignored**. Set the config field instead:

| Removed from `cellpy.parameters.prms` | Set this |
|---|---|
| `_date_time_format` | `config.reader.date_time_format` |
| `_odbc` | `config.instruments.Arbin.odbc` |
| `_search_for_odbc_driver` | `config.instruments.Arbin.search_for_odbc_driver` |
| `_sort_if_subprocess` | `config.instruments.Arbin.sort_if_subprocess` |
| `_sub_process_path` | `config.instruments.Arbin.sub_process_path` |
| `_use_local_fastnda` | `config.instruments.Neware.use_local_fastnda` |

```python
from cellpy import config

config.instruments.Arbin.odbc = "pypyodbc"
```

## Old `.h5` cellpy files (v8)

Opening or saving a cellpy file in the old HDF5 layout (v8) still works, but
gives a `DeprecationWarning`, once per session. This is about cellpy's own old
files; raw `.h5` files from a tester are not affected. Rewrite old files once:

```console
cellpy convert old.h5 new.cellpy
```

Direct reading and writing of v8 goes away after 2027-07-26. `cellpy convert`
keeps reading v8 after that, and does not warn. To save in the current format,
use a `.cellpy` file name: `c.save("my_run.cellpy")`.
