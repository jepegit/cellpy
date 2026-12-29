---
description: "For Python developers: which names are stable, how to handle errors, settings, logging and types, and how to extend cellpy."
icon: material/language-python
---

# Use cellpy in your own Python code

For you who already write Python and want cellpy inside a script, a package or
an app. It covers what the tutorials leave out: what you can rely on, what can
go wrong, and where to plug in your own code.

The examples use a cell from the bundled example data:

```python
import cellpy
from cellpy.utils import example_data

c = example_data.raw_file()
c.save("my_cell.cellpy")
```

## What you can rely on

- Names in the [API reference](../api/index.md) are public. Names that start
  with `_` can change at any time.
- Names that are on their way out give a `DeprecationWarning` that says what to
  use instead. They are listed in [Deprecations](../reference/deprecations.md).
  Turn the warnings into errors in your tests, and you will notice in time:

```toml
# your package's pyproject.toml
[tool.pytest.ini_options]
filterwarnings = ["error::DeprecationWarning:your_package"]
```

- Limit the version to one minor series, e.g. `cellpy>=2.4,<2.5`. Defaults can
  change between minor versions, as they
  [did in 2.4](../getting_started/migration_v2.3_to_2.4.md#defaults-profiles).

## Say what you mean when you load

A default can depend on the instrument and on the user's config file. In code
that others will run, give the values that change the numbers:

```python
c = cellpy.get(
    "my_cell.res",
    instrument="arbin_res",
    cycle_mode="anode",
    mass=0.704,                     # mg
    nominal_capacity="3579 mAh/g",  # the unit also says "per gram"
)
```

A missing nominal capacity, mass or area gives a `PlaceholderMetadataWarning`,
since the C-rates and specific capacities are then computed from a placeholder.

## Tables and column names

`c.data.raw`, `c.data.steps` and `c.data.summary` are pandas DataFrames. Take
the column names from `c.schema`, so that a typing mistake is an
`AttributeError` and not an empty plot:

```python
names = c.schema.summary
efficiency = c.data.summary[[names.cycle_num, names.coulombic_efficiency]]
```

For polars, convert with `polars.from_pandas(c.data.summary)`. A batch is
already polars: `b.summaries` is a polars DataFrame.

## Read only what you need

Loading a whole file to show its name in a list is slow. These read parts of a
`.cellpy` file:

| You need | Use |
| --- | --- |
| mass, name and other metadata | `cellpy.read_meta(path)` |
| also column names and number of cycles | `cellpy.peek(path)` |
| only the summary | `cellpy.read_frames(path, frames=("summary",))` |

```python
cellpy.peek("my_cell.cellpy").cycle_count
summary = cellpy.read_frames("my_cell.cellpy", frames=("summary",)).data.summary
```

## Errors

cellpy's own errors are in `cellpy.exceptions` and derive from `CellpyError`.
The ones you are most likely to handle:

| Error | When |
| --- | --- |
| `NoDataFound` | the raw file does not exist, or holds no data |
| `EmptyRawFile` | the raw file has a header but no data rows; also a `NoDataFound` |
| `LoaderError` | the file is not what the loader expects |
| `OptionalDependencyError` | an extra is missing; the message says which one |

`CellpyError` does not cover everything. A `.cellpy` file that is not there
gives an `OSError`, and an unknown instrument name gives a `ValueError`. When
you go through many files, catch those too:

```python
from cellpy.exceptions import CellpyError

failed = {}
for path in ["my_cell.cellpy", "not_here.cellpy"]:
    try:
        cell = cellpy.get(path)
    except (CellpyError, OSError, ValueError) as error:
        failed[path] = error
```

## Settings

`cellpy.config` holds the settings, and is shared by the whole process. To
change one for a part of your code, use `override`. It puts the old value back,
and it only affects the thread or asyncio task it is used in:

```python
from cellpy import config

with config.override(reader={"cycle_mode": "full_cell"}):
    print(config.reader.cycle_mode)   # full_cell
```

An assignment such as `config.reader.cycle_mode = "full_cell"` stays until the
process ends. It suits a notebook, not a library.

`config.sources()` tells where each value comes from: the defaults, a file, or
the environment. All keys are in
[Configuration settings](../reference/configuration.md).

## Logging

cellpy logs to the standard logger named `cellpy` and adds no output of its
own, so your logging setup decides what is shown:

```python
import logging

logging.basicConfig(level=logging.WARNING)
logging.getLogger("cellpy").setLevel(logging.INFO)
```

`logging_mode=` in `cellpy.get` is for notebooks. It attaches cellpy's own
handlers, so leave it out in an app.

## Types

cellpy ships type hints (`py.typed`), so mypy and pyright read them. The hints
are not complete: `cellpy.get`, for instance, has no declared return type. Add
the type yourself where you want the checker's help:

```python
from cellpy.readers.cellreader import CellpyCell

c: CellpyCell = cellpy.get("my_cell.cellpy")
```

## Add your own parts

Your package can add to cellpy through entry points, with no change in cellpy:

| You want to add | Entry-point group | Guide |
| --- | --- | --- |
| support for a new instrument | `cellpy.loaders` | [Write an instrument loader plugin](writing_a_loader_plugin.md) |
| a place to get mass, area and so on from | `cellpy.metadata_sources` | [Pull cell metadata from a lab database](metadata_sources.md) |
| a `cellpy ...` command | `cellpy.cli_plugins` | [Write a CLI plugin](writing_a_cli_plugin.md) |

For one text format in one lab, a
[YAML description](../examples/07_custom_loaders.md) is less work than a plugin.

## See also

- [Use with AI agents](../agents/index.md) goes through more of the API, for
  apps and running tests. It is written for coding agents, but is just as
  useful to read yourself.
- [The data structure](../fundamentals/data_structure.md)
- [API reference](../api/index.md)
