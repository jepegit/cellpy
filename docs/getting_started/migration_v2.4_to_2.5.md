# Migrating from cellpy 2.4 to 2.5

cellpy **2.5** removes the names that warned *"removed in 2.5"*. **If your code
runs on 2.4 without `DeprecationWarning`s, these removals do not affect it**,
except for the six `prms` settings below, which now stop working silently. What
still warns, and when it goes, is listed in
[`DEPRECATIONS.md`](../reference/deprecations.md).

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
