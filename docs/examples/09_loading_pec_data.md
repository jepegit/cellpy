# PEC CSV data

!!! abstract "In this tutorial"

    You will learn how to:

    - load a PEC CSV export with the `pec_csv` loader
    - merge several PEC tests of the same cell

    **Data:** `pec.csv` and `pec_multiple_tests/` in `examples/data/` (falls back to the bundled example data).

    [:material-github: Open the notebook on GitHub](https://github.com/jepegit/cellpy/blob/master/examples/09_loading_pec_data.ipynb){ .md-button } — or get every notebook and its data with `cellpy pull --examples`.


This notebook shows a minimal PEC workflow with the built-in `pec_csv` loader. It uses the example export that ships with `cellpy`, inspects the raw file header, loads the cycling data, and generates step and summary tables.


```python
from pathlib import Path
import re

import cellpy
```


```python
local_pec_file = Path("data/pec.csv").resolve()
if local_pec_file.is_file():
    pec_file = local_pec_file
    print(f"Using local PEC file: {pec_file}")
else:
    from cellpy.utils import example_data

    pec_file = example_data.pec_file_path()
    print(f"Using example PEC file: {pec_file}")

pec_file
```

## Look at the raw file

Look at the first few lines of the PEC file to understand its structure.



```python
with open(pec_file, encoding="utf-8-sig") as handle:
    for line_number, line in zip(range(1, 13), handle):
        print(f"{line_number:02d}: {line.rstrip()}")

```

## Load the data

Load the PEC data with the built-in `pec_csv` loader. The `mass` value can be adjusted for the dataset.



```python
c = cellpy.get(
    filename=pec_file,
    instrument="pec_csv",
    mass=1.0,
    auto_summary=False,
)
c

```

The raw table is a pandas DataFrame. Prefer `c.schema` so column names track the native 2.1 headers.



```python
raw = c.data.raw
r = c.schema.raw
raw[[r.datapoint_num, r.cycle_num, r.step_num, r.test_time, r.current, r.potential]].head()

```

## Build the step table and summary

Build the step table and summary so cycle and step information is available.



```python
c.make_step_table()
c.make_summary()

print(f"Loaded rows: {len(c.data.raw)}")
print(f"Cycles: {c.get_cycle_numbers()[:10]}")
print(f"Start time: {c.data.start_datetime}")

```


```python
c.data.steps.head()

```


```python
c.data.summary.head()

```

## Save the cell

Save in HDF5 / cellpy format.



```python
c.save("pec_data.h5")

```

## Load several tests for the same cell
In PEC testers setup at IFE, have LotID to differentiate between cells and tests performed on that cell in terms of TestID.

By default, cellpy allows merging up to **20 files** in a single `cellpy.get()` call. This limit exists to catch accidental over-selection (e.g. a glob matching hundreds of files). If you genuinely need to merge more files, raise the limit before loading — either in your script or in your config file.


```python
# Raise the merge limit if you need to combine more than 20 files.
# Option A - change it for the current session only:
from cellpy import config

config.reader.max_raw_files_to_merge = 50  # or whatever you need

# Option B - set it permanently in your cellpy.toml:
#   [reader]
#   max_raw_files_to_merge = 50

```

A multi-file `cellpy.get()` keeps every raw row in memory, which does not scale
to a cell with dozens of large exports. To build (or later grow) a `.cellpy` file
from many files in bounded memory, use the streaming builder instead. It has no
file-count limit:

```python
from cellpy.readers.streaming import build_cellpy_file, append_to_cellpy_file

build_cellpy_file(files, "my_cell.cellpy", instrument="pec_csv", mass=1.0)
# later, when new exports arrive (only unrecorded files are read):
append_to_cellpy_file("my_cell.cellpy", sorted(raw_dir.glob("Test*.csv")))
c = cellpy.get("my_cell.cellpy", load_raw=False)  # steps / summary only
```

Pass `mode="campaign"` if every file is a separate test (each gets its own
`test_id`).

An export of a test that was set up but never ran holds only a header. It stops
the build with `cellpy.exceptions.EmptyRawFile`. Pass `skip_empty=True` to leave
such files out instead. cellpy warns with their names, and adds them to the list
you give as `skipped`:

```python
skipped = []
build_cellpy_file(files, "my_cell.cellpy", instrument="pec_csv", mass=1.0, skip_empty=True, skipped=skipped)
```

`append_to_cellpy_file` takes the same two arguments. A skipped file is not
recorded in the `.cellpy` file, so it is appended by a later call once it has
rows. Files that are missing or cannot be read still raise.

Commercial PEC exports often carry ~70 columns (temperatures, peak power,
test-regime variables, ...), and a single export can be over a GiB. If you only
need the electrochemical data, pass `passthrough_columns=[]` so the other
columns are never parsed. Steps and summary are the same; peak memory drops to
about 2–2.5× the file size instead of ~7.5×. List the extra columns you want to
keep, by original header or sanitised name:

```python
c = cellpy.get("Test17868.csv", instrument="pec_csv", passthrough_columns=["temp_degc"])
build_cellpy_file(files, "my_cell.cellpy", instrument="pec_csv", passthrough_columns=[])
append_to_cellpy_file("my_cell.cellpy", files, passthrough_columns=[])  # same value as the build
```

An export can be too big to load whole even so. Then let the streaming
builder read it in chunks with `chunk_rows`. polars first parses the whole
CSV once, on all cores, into a temporary parquet file (a local file is read
where it is, not copied). The rows are then handed on that many at a time.
A chunk can end in the middle of a cycle or a step, so the steps are made
from per-step statistics that are merged chunk by chunk. Raw and summary are
the same as for a whole-file build, and so are the steps (their means and
standard deviations can differ in the last digits), but peak memory follows
`chunk_rows` instead of the file size, however long the cycles are. A
4.1 GiB export with `passthrough_columns=[]` builds in about a minute at
200 000 rows with under 1 GiB peak RSS; a whole-file load of a 1.4 GiB
export needs about 11 GiB. Smaller chunks use a little less memory but
take longer. Since 2.4.0b2 the default engine (`config.reader.chunk_engine
= "stream"`) skips the temporary parquet copy: it reads the csv in blocks
and keeps the chunks as polars frames, which builds the same file about
twice as fast for one big export. `config.reader.chunk_engine = "polars"`
goes back to the parquet copy, and `"pandas"` to the older parse with
pandas, chunk by chunk.

The same chunked read is available from `cellpy.get`. It returns the cell
(full raw, steps, and summary, matching a load without `chunk_rows` for one
file). The CSV is still parsed in chunks; the cell then holds the frames. Use
the builder when the cell itself is too big to keep in memory, and open it
with `load_raw=False`.

```python
c = cellpy.get("Test17868.csv", instrument="pec_csv", chunk_rows=200_000)
build_cellpy_file(["Test17868.csv"], "my_cell.cellpy", instrument="pec_csv", chunk_rows=200_000)
append_to_cellpy_file("my_cell.cellpy", files, chunk_rows=200_000)
```

You often don't need to ask: a local `pec_csv` file of at least
`config.reader.auto_chunk_mib` MiB (256 by default) is read in chunks of
`config.reader.auto_chunk_rows` rows (200 000) when you give no `chunk_rows`,
by `cellpy.get`, `build_cellpy_file` and `append_to_cellpy_file`. If the
chunked read refuses the file (see below), it is read whole instead, with a
`UserWarning`. Set `config.reader.auto_chunk_mib = None` to always read whole
files.

`chunk_rows` is only for raw `pec_csv` files. Another instrument, a `.cellpy`
file, `step_kwargs` (including `usteps`), or `cycle_opening` raises
`ValueError`. `max_raw_files_to_merge` does not apply to this path.
`batch.load` does not take `chunk_rows`.

A chunked read refuses (with a `LoaderError`) files that it cannot split
into the same frames as a whole read: rows without a cycle number or cycle
numbers that go back. With the pandas engine, a text column that is empty
in the first chunks is refused too (leave it out with
`passthrough_columns`). Read such files without `chunk_rows`.

Multiple files can be loaded at once by passing a list of file paths to `cellpy.get()`. The files are sorted by the test number extracted from the file name.



```python
def test_number(path):
    """Extract the test number from the file name. Expects file names in the format "TestXXXXX.csv"."""
    return int(re.search(r"Test(\d+)\.csv$", path.name).group(1))

files = [
    Path("data/pec_multiple_tests/Test25195.csv"),
    Path("data/pec_multiple_tests/Test25205.csv"),
    Path("data/pec_multiple_tests/Test25209.csv"),
]

files = sorted(files, key=test_number)

c = cellpy.get(files, instrument="pec_csv")
c.make_step_table()
c.make_summary()

```
