# Batch processing

!!! abstract "In this tutorial"

    You will learn how to:

    - set up the database sheet the batch utility reads
    - load and summarise many cells as one job
    - compare summaries, cycles and ICA across cells

    **Data:** `cellpy_db.xlsx` and the files in `examples/batch_utility/data/`.

    [:material-github: Open the notebook on GitHub](https://github.com/jepegit/cellpy/blob/master/examples/batch_utility/cellpy_batch_processing.ipynb){ .md-button } — or get every notebook and its data with `cellpy pull --examples`.

The batch utility loads many cells as one job, so you can process and compare them together. It reads a list of cells (the *journal*) from a database, loads every cell, and keeps the result in one `Batch` object. This notebook shows how to set it up and use it with `cellpy.batch`.

## Setting up things properly

### Make sure you have a properly working config file
For `cellpy` to find stuff, it needs to know where to look. Settings live in `cellpy.toml` and are reached at runtime through `cellpy.config` — see [Setup and configuration](../../getting_started/configuration.md).

!!! note "Coming from cellpy 1.x"

    The old `prms.Paths.<name>` API was removed in 2.x; use `cellpy.config.paths.<name>`
    instead, as shown below.

For more details on the config file, have a look at [Setup and configuration](../../getting_started/configuration.md).


### The database file
The batch utility needs a database that says which cells belong to a batch. `cellpy` ships with a very simple one: an Excel file where the first row holds the column headers, the second row the type (*e.g.* string, bool), and each following row describes one cell. You can also write your own database reader.

A sample file (`cellpy_db.xlsx`) is in the [examples folder on GitHub](https://github.com/jepegit/cellpy/tree/master/examples/batch_utility). Fill in one row for each cell you want to load, and put the file where `config.paths.db_path` and `config.paths.db_filename` point. [Set up the cellpy database](../../guides/batch_database.md) describes the columns.

`cellpy` uses a *batch column* to pick the rows of one batch. If you load the batch named "paper01" with batch column "b01", it selects the rows that have "paper01" in the "b01" column:

```python
b = batch.load("paper01", "cool_project", batch_col="b01")
```

Always fill in the columns coloured green, and give every row a unique integer in the `id` column (the first one); it is used as the key for each row.

### Filenames
Make sure that the names of your experiment-files (for example your .res files) are of the form `date_something_that_describes_the_cell.res` (this is the name-format supported at the moment).

## Loading batch data


```python
import matplotlib.pyplot as plt
from rich import print

import cellpy.config as config
from cellpy import batch
from cellpy.collect import summary_collector, cycles_collector, ica_collector
```

Check and (if necessary) override some of the configuration parameters:


```python
config.paths.db_path = "."
config.paths.db_filename = "cellpy_db.xlsx"
config.paths.rawdatadir = "data/raw"
config.paths.cellpydatadir = "data/cellpyfiles"
config.paths.filelogdir = "out"
config.paths.notebookdir = "out"
config.paths.batchfiledir = "out"
config.paths.outdatadir = "out"
```

### Loading the batch
A batch is identified by its name, the project it belongs to, and the database column that lists it:


```python
project = "cool_project"
name = "paper01"
batch_col = "b01"
```

`batch.load` does the whole job in one call. It reads the rows for this batch from the database and writes them as journal pages, finds the raw files for each cell, and loads every cell. Then it saves a `.cellpy` file for each cell and the journal (`cellpy_batch_paper01.json`), here in the `out` folder:


```python
b = batch.load(name, project, batch_col=batch_col, journal_dir="out", progress=False)
```

The next time you run this cell, `batch.load` reuses the saved journal and opens the `.cellpy` files instead of the raw files, which is much faster. Some useful options:

- `allow_from_journal=False` builds the journal from the database again (for example after you edited the Excel file).
- `force_raw_file=True` reads the raw files again; `force_cellpy=True` only uses the `.cellpy` files.
- `force_recalc=True` remakes the step table and summary, which you need after changing, for example, the mass or nominal capacity in the journal.
- `executor="threads"` reopens many local `.cellpy` files in parallel.
- `progress=False` turns off the progress bars (used here to keep the page short).

Have a look at the journal pages (one row per cell):


```python
b.pages
```




<div><style>
.dataframe > thead > tr,
.dataframe > tbody > tr {
  text-align: right;
  white-space: pre-wrap;
}
</style>
<small>shape: (7, 20)</small><table border="1" class="dataframe"><thead><tr><th>filename</th><th>argument</th><th>mass</th><th>total_mass</th><th>nom_cap_specifics</th><th>file_name_indicator</th><th>loading</th><th>nom_cap</th><th>area</th><th>experiment</th><th>fixed</th><th>label</th><th>cell_type</th><th>instrument</th><th>comment</th><th>group</th><th>raw_file_names</th><th>cellpy_file_name</th><th>group_label</th><th>sub_group</th></tr><tr><td>str</td><td>object</td><td>f64</td><td>f64</td><td>str</td><td>str</td><td>f64</td><td>f64</td><td>f64</td><td>str</td><td>i64</td><td>str</td><td>str</td><td>str</td><td>str</td><td>i64</td><td>list[str]</td><td>str</td><td>null</td><td>i64</td></tr></thead><tbody><tr><td>&quot;20180418_sf033_2_cc&quot;</td><td>{}</td><td>0.337149</td><td>0.56</td><td>&quot;gravimetric&quot;</td><td>&quot;20180418_sf033_2_cc&quot;</td><td>0.190787</td><td>3118.817466</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf033_2&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter D micro-slurry&quot;</td><td>1</td><td>[&quot;data/raw/20180418_sf033_2_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180418_sf03…</td><td>null</td><td>1</td></tr><tr><td>&quot;20180418_sf033_3_cc&quot;</td><td>{}</td><td>0.343169</td><td>0.57</td><td>&quot;gravimetric&quot;</td><td>&quot;20180418_sf033_3_cc&quot;</td><td>0.194194</td><td>3118.817466</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf033_3&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter D micro-slurry&quot;</td><td>1</td><td>[&quot;data/raw/20180418_sf033_3_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180418_sf03…</td><td>null</td><td>2</td></tr><tr><td>&quot;20180418_sf033_4_cc&quot;</td><td>{}</td><td>0.288984</td><td>0.48</td><td>&quot;gravimetric&quot;</td><td>&quot;20180418_sf033_4_cc&quot;</td><td>0.163532</td><td>3118.817466</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf033_4&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter D micro-slurry&quot;</td><td>1</td><td>[&quot;data/raw/20180418_sf033_4_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180418_sf03…</td><td>null</td><td>3</td></tr><tr><td>&quot;20180418_sf033_5_cc&quot;</td><td>{}</td><td>0.295005</td><td>0.49</td><td>&quot;gravimetric&quot;</td><td>&quot;20180418_sf033_5_cc&quot;</td><td>0.166939</td><td>3118.817466</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf033_5&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter D micro-slurry&quot;</td><td>1</td><td>[&quot;data/raw/20180418_sf033_5_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180418_sf03…</td><td>null</td><td>4</td></tr><tr><td>&quot;20180420_sf036_2_cc&quot;</td><td>{}</td><td>0.572383</td><td>0.95</td><td>&quot;gravimetric&quot;</td><td>&quot;20180420_sf036_2_cc&quot;</td><td>0.323902</td><td>3122.348698</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf036_2&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter 1 micro-slurry&quot;</td><td>2</td><td>[&quot;data/raw/20180420_sf036_2_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180420_sf03…</td><td>null</td><td>1</td></tr><tr><td>&quot;20180420_sf036_3_cc&quot;</td><td>{}</td><td>0.716985</td><td>1.19</td><td>&quot;gravimetric&quot;</td><td>&quot;20180420_sf036_3_cc&quot;</td><td>0.40573</td><td>3122.348698</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf036_3&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter 1 micro-slurry&quot;</td><td>2</td><td>[&quot;data/raw/20180420_sf036_3_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180420_sf03…</td><td>null</td><td>2</td></tr><tr><td>&quot;20180420_sf036_4_cc&quot;</td><td>{}</td><td>0.584433</td><td>0.97</td><td>&quot;gravimetric&quot;</td><td>&quot;20180420_sf036_4_cc&quot;</td><td>0.330721</td><td>3122.348698</td><td>1.767146</td><td>&quot;cycling&quot;</td><td>0</td><td>&quot;sf036_4&quot;</td><td>&quot;anode&quot;</td><td>&quot;arbin_res&quot;</td><td>&quot;SF12 Filter 1 micro-slurry&quot;</td><td>2</td><td>[&quot;data/raw/20180420_sf036_4_cc_01.res&quot;]</td><td>&quot;data/cellpyfiles/20180420_sf03…</td><td>null</td><td>3</td></tr></tbody></table></div>



**Note:** you can also make the pages yourself without the database, from a dataframe: `batch.load(name, project, frame=my_dataframe)`.

### The same thing, step by step
If you want to look at or edit the journal before loading any data, do the steps yourself:

```python
b = batch.Batch.from_db(name, project, batch_col=batch_col)  # read the database
b.pages                                                      # check (or edit) the journal pages
b.paginate()                                                 # make the output folders
b.update()                                                   # load the cells
b.save("out/cellpy_batch_paper01.json")                      # save the journal
```

A saved journal can also be run from the command line, for example from a scheduler:

```console
cellpy run -j out/cellpy_batch_paper01.json
cellpy run -f out          # every journal in the folder
```

## Exploring batch data

`report()` gives an overview of all the cells in the batch:


```python
b.report()
```




<div><style>
.dataframe > thead > tr,
.dataframe > tbody > tr {
  text-align: right;
  white-space: pre-wrap;
}
</style>
<small>shape: (7, 11)</small><table border="1" class="dataframe"><thead><tr><th>cell</th><th>empty</th><th>n_raw</th><th>n_steps</th><th>n_summary</th><th>n_cycles</th><th>max_cap</th><th>min_cap</th><th>avg_cap</th><th>std_cap</th><th>pass</th></tr><tr><td>str</td><td>bool</td><td>i64</td><td>i64</td><td>i64</td><td>i64</td><td>f64</td><td>f64</td><td>f64</td><td>f64</td><td>bool</td></tr></thead><tbody><tr><td>&quot;20180418_sf033_2_cc&quot;</td><td>false</td><td>160059</td><td>1578</td><td>304</td><td>304</td><td>2079.481739</td><td>0.0</td><td>1567.198001</td><td>209.150717</td><td>true</td></tr><tr><td>&quot;20180418_sf033_3_cc&quot;</td><td>false</td><td>160980</td><td>1587</td><td>304</td><td>304</td><td>2103.339517</td><td>0.0</td><td>1597.665927</td><td>205.046181</td><td>true</td></tr><tr><td>&quot;20180418_sf033_4_cc&quot;</td><td>false</td><td>155754</td><td>1567</td><td>304</td><td>304</td><td>1952.530597</td><td>0.0</td><td>1493.788287</td><td>189.297846</td><td>true</td></tr><tr><td>&quot;20180418_sf033_5_cc&quot;</td><td>false</td><td>169567</td><td>1588</td><td>304</td><td>304</td><td>2302.442797</td><td>0.0</td><td>1741.579324</td><td>227.149486</td><td>true</td></tr><tr><td>&quot;20180420_sf036_2_cc&quot;</td><td>false</td><td>157750</td><td>1586</td><td>304</td><td>304</td><td>2319.709751</td><td>0.0</td><td>1479.043916</td><td>474.42122</td><td>true</td></tr><tr><td>&quot;20180420_sf036_3_cc&quot;</td><td>false</td><td>134496</td><td>1571</td><td>304</td><td>304</td><td>2323.285459</td><td>0.0</td><td>1062.506245</td><td>622.550951</td><td>true</td></tr><tr><td>&quot;20180420_sf036_4_cc&quot;</td><td>false</td><td>128547</td><td>1561</td><td>304</td><td>304</td><td>2608.773865</td><td>0.0</td><td>880.014288</td><td>889.235451</td><td>true</td></tr></tbody></table></div>



To get a visual overview over all cells in your cellpy batch object, we can use the convenient `b.plot()` function. This plots the charge capacity, coulombic efficiency and resistance vs. cycle number. Setting `rate=True` adds a plot of C-rates.


```python
b.plot(rate=True)
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_22_0.png)
    


## Working with batch objects
The *collectors* in `cellpy.collect` are meant to simplify plotting and exporting when working with batch objects: `summary_collector`, `cycles_collector` and `ica_collector` (plus `dva_collector`). Each returns a `Collection` that you inspect with `.plot()` and write out with `.save()`.

!!! note "Coming from cellpy 1.x / 2.0"

    The old `collectors.BatchSummaryCollector` / `BatchCyclesCollector` / `BatchICACollector`
    classes were retired in 2.1 and now raise `NotImplementedError`. The functions below
    replace them; `.show()` became `.plot()`. See the
    [collect API reference](../../api/collect.md).

### Summaries
`summary_collector` collects and shows summaries, including, e.g., the option to show statistical variations in the data (`spread=True`):


```python
group_labels = {1: "starts ok", 2: "starts best"}
discharge_cap_summaries_full = summary_collector(
    b,
    columns=("discharge_capacity_gravimetric",),
    max_cycle=100,
    group_it=True,
    custom_group_labels=group_labels,
)
discharge_cap_summaries_full.plot(spread=True, height=600)
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_25_0.png)
    


These summaries can be saved for later:


```python
# discharge_cap_summaries_full.save(directory="out")
```

Summary data can also be accessed from `b.summaries`. This is a `polars` DataFrame in long (tidy) form — one row per cell and cycle — so pick columns explicitly and pivot to get one column per cell:


```python
discharge_capacity = b.summaries.pivot(
    values="discharge_capacity_gravimetric", index="cycle_num", on="cell"
)
coulombic_efficiency = b.summaries.pivot(
    values="coulombic_efficiency", index="cycle_num", on="cell"
)
discharge_capacity.head()
```




<div><style>
.dataframe > thead > tr,
.dataframe > tbody > tr {
  text-align: right;
  white-space: pre-wrap;
}
</style>
<small>shape: (5, 8)</small><table border="1" class="dataframe"><thead><tr><th>cycle_num</th><th>20180418_sf033_2_cc</th><th>20180418_sf033_3_cc</th><th>20180418_sf033_4_cc</th><th>20180418_sf033_5_cc</th><th>20180420_sf036_2_cc</th><th>20180420_sf036_3_cc</th><th>20180420_sf036_4_cc</th></tr><tr><td>i64</td><td>f64</td><td>f64</td><td>f64</td><td>f64</td><td>f64</td><td>f64</td><td>f64</td></tr></thead><tbody><tr><td>1</td><td>2410.344052</td><td>2470.919948</td><td>2319.703848</td><td>2738.528722</td><td>2741.669006</td><td>2716.346428</td><td>3025.053861</td></tr><tr><td>2</td><td>2084.742948</td><td>2113.488897</td><td>1991.10792</td><td>2351.284743</td><td>2359.465284</td><td>2365.12461</td><td>2631.741818</td></tr><tr><td>3</td><td>2063.335009</td><td>2089.558613</td><td>1975.797964</td><td>2328.242558</td><td>2359.648097</td><td>2348.338226</td><td>2612.730491</td></tr><tr><td>4</td><td>1963.377783</td><td>1987.847841</td><td>1879.833318</td><td>2215.186859</td><td>2251.088259</td><td>2235.185286</td><td>2475.062489</td></tr><tr><td>5</td><td>1940.375824</td><td>1959.532358</td><td>1864.076532</td><td>2190.237154</td><td>2199.538629</td><td>2186.971316</td><td>2423.963912</td></tr></tbody></table></div>



and plotted using matplotlib (converting to pandas so the cycle number becomes the index):


```python
fig, (ax1, ax2) = plt.subplots(2, 1, sharex=True)
ax1.plot(discharge_capacity.to_pandas().set_index("cycle_num"))
ax1.set_ylabel("capacity")
ax2.plot(coulombic_efficiency.to_pandas().set_index("cycle_num"))
ax2.set_xlabel("cycle")
ax2.set_ylabel("coulombic efficiency (%)")
```




    Text(0, 0.5, 'coulombic efficiency (%)')




    
![png](cellpy_batch_processing_files/cellpy_batch_processing_31_1.png)
    


### Cycles
`cycles_collector` creates a collection of capacity plots, including several different options for customization. Two examples are shown here:


```python
cells_collected = cycles_collector(b, cycles=tuple(range(1, 11)))
cells_collected.plot()
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_33_0.png)
    



```python
cycles_collected = cycles_collector(
    b,
    cycles=(1, 2, 3, 10, 100, 200),
    method="forth-and-forth",
)
cycles_collected.plot(layout="per_cycle")
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_34_0.png)
    


### Incremental capacity analysis (ICA)
Similarly, `ica_collector` creates a collection of ICA (dQ/dV) plots:


```python
icas_collected = ica_collector(b, cycles=(2, 3, 4))
icas_collected.plot()
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_36_0.png)
    


## Looking at individual cells in a batch
A batch is a collection of `CellpyCell` objects, and you can pick one out and look at it on its own.

The cell names are in `b.cell_names`:


```python
cell_labels = b.cell_names
print(cell_labels)
```


<pre style="white-space:pre;overflow-x:auto;line-height:normal;font-family:Menlo,'DejaVu Sans Mono',consolas,'Courier New',monospace"><span style="font-weight: bold">[</span>
    <span style="color: #008000; text-decoration-color: #008000">'20180418_sf033_2_cc'</span>,
    <span style="color: #008000; text-decoration-color: #008000">'20180418_sf033_3_cc'</span>,
    <span style="color: #008000; text-decoration-color: #008000">'20180418_sf033_4_cc'</span>,
    <span style="color: #008000; text-decoration-color: #008000">'20180418_sf033_5_cc'</span>,
    <span style="color: #008000; text-decoration-color: #008000">'20180420_sf036_2_cc'</span>,
    <span style="color: #008000; text-decoration-color: #008000">'20180420_sf036_3_cc'</span>,
    <span style="color: #008000; text-decoration-color: #008000">'20180420_sf036_4_cc'</span>
<span style="font-weight: bold">]</span>
</pre>



Select one cell to look at:


```python
label = cell_labels[0]
c = b.cells[label]
```

Now that you have selected one cell, you can use all the standard cellpy routines available for CellpyCells, e.g. view the available info on this cell:


```python
# c
```

And use the `get_cap` method to extract and plot voltage curves:


```python
cap = c.get_cap(categorical_column=True, method="forth-and-forth")
cap.head(2)
```




<div>
<style scoped>
    .dataframe tbody tr th:only-of-type {
        vertical-align: middle;
    }

    .dataframe tbody tr th {
        vertical-align: top;
    }

    .dataframe thead th {
        text-align: right;
    }
</style>
<table border="1" class="dataframe">
  <thead>
    <tr style="text-align: right;">
      <th></th>
      <th>potential</th>
      <th>capacity</th>
      <th>direction</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th>266</th>
      <td>2.721604</td>
      <td>0.000054</td>
      <td>-1</td>
    </tr>
    <tr>
      <th>267</th>
      <td>2.708690</td>
      <td>0.002016</td>
      <td>-1</td>
    </tr>
  </tbody>
</table>
</div>




```python
fig, ax = plt.subplots()
ax.plot(cap.capacity, cap.potential)
ax.set_xlabel("capacity")
ax.set_ylabel("voltage");
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_45_0.png)
    


Cleaning up the plot a bit...


```python
voltage_capacity_100 = c.get_cap(
    cycle=100, method="forth-and-forth", interpolated=True, number_of_points=80
)
voltage_capacity_200 = c.get_cap(
    cycle=200, method="forth-and-forth", interpolated=True, number_of_points=80
)

fig, ax = plt.subplots()
ax.set_xlabel(
    f"capacity ({c.cellpy_units.charge}/{c.cellpy_units.specific_gravimetric})"
)
ax.set_ylabel(f"voltage ({c.cellpy_units.voltage} vs. Li/Li+)")
ax.plot(
    voltage_capacity_100.capacity,
    voltage_capacity_100.potential,
    "o-",
    label="cycle 100",
)
ax.plot(
    voltage_capacity_200.capacity,
    voltage_capacity_200.potential,
    "o-",
    label="cycle 200",
)
ax.legend();
```


    
![png](cellpy_batch_processing_files/cellpy_batch_processing_47_0.png)
    


## Removing cells from a batch
If a cell is bad, you can remove it from the batch now with `b.drop(label)`. To leave it out of later loads as well, mark it and save the journal; the next `batch.load` drops it before loading:

```python
b.mark_as_bad("20180418_sf033_2_cc")
b.save()
```
