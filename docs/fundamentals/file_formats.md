# File formats

The `cellpy`-file format stores the contents of the **Data** object (frames +
metadata) together with a file-version stamp.

## Default: v9 `.cellpy`

In cellpy **2.x**, `save()` writes **v9** by default: a zip archive of parquet
tables (`raw` / `steps` / `summary`, and optional file-id members) plus typed
metadata in `meta.json`. The usual extension is `.cellpy`.

```python
c.save("my_run.cellpy")                 # v9 zip-of-parquet
c.load("my_run.cellpy")                 # sniffs v9 vs HDF5
```

## Legacy HDF5

Older **v8** (and, with care, earlier) **HDF5** layouts remain readable.

!!! warning "Deprecated since 2.5"
    Opening or saving an HDF5 (v8) cellpy file directly gives a
    `DeprecationWarning` (once per session). Convert old files with
    `cellpy convert old.h5 new.cellpy`. Direct reading and writing goes away
    after 2027-07-26; `cellpy convert` keeps reading v8.

To write HDF5 explicitly:

```python
c.save("my_run.h5")                     # extension selects HDF5
c.save("out.cellpy", cellpy_file_format="hdf5")
```

On pip, reading/writing legacy HDF5 needs the optional extra
`cellpy[legacy-files]` (PyTables). Conda packages still ship `pytables`.
Prefer converting once to v9 (`cellpy convert old.h5`) if you can drop the
extra.

!!! warning "Only open HDF5 files you trust"
    Reading an HDF5 file goes through pandas and PyTables, which unpickle
    stored Python objects. A crafted `.h5` file can therefore run code on
    your machine when cellpy opens it
    ([GHSA-3r7g-mq96-7hhc](https://github.com/advisories/GHSA-3r7g-mq96-7hhc)).
    No PyTables release fixes this yet, and turning unpickling off breaks
    reading pandas HDF5 stores, including cellpy's own. Open `.h5` cellpy
    files and raw HDF5 exports only from sources you trust, and convert old
    files to v9 (`cellpy convert old.h5`). v9 `.cellpy` files (zip of
    parquet + JSON) do not use pickle.

Full support matrix and convert recipes:
[Migrating from cellpy 1.x to 2.x](../getting_started/migration_v1_to_v2.md#support-matrix-files).

## Tabular exports

Simple exports to CSV (`c.to_csv(out_folder)` — a **directory**) or Excel
(`c.to_excel("cell.xlsx")` — a **file**) are also available, along with a
Battery Data Format export (`c.to_bdf(...)`) for sharing. What each one keeps
and what it drops: [Get your data out](../guides/exporting.md).
