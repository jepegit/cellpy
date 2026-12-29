# Get impedance spectra (EIS) out of a cell

Some testers write the impedance points of an EIS step into the same file as
the cycling data. cellpy finds those points, splits them into sweeps and says
where each sweep sits in the life of the cell. It does not fit them: the
sweeps are handed to an EIS library as plain arrays or csv-files.

```python
import cellpy
from cellpy import eis

c = cellpy.get("cell.mpr", instrument="biologics_mpr")

eis.has_eis(c)                    # True if the raw data has impedance points
points = eis.get_eis(c)           # one row per frequency point
spectra = eis.get_eis_spectra(c)  # one row per sweep
```

## What you get

`get_eis` returns one row per frequency point:

| Column | Unit | What |
| --- | --- | --- |
| `spectrum` | | sweep number, from 1, in time order |
| `cycle_num`, `step_num`, `datapoint_num`, `test_time` | | where the point sits in the raw data |
| `frequency` | Hz | |
| `z_real`, `z_imag` | Ohm | `z_imag` is signed: negative for a capacitive response |
| `potential`, `current` | raw units | as measured during the point |

`get_eis_spectra` returns one row per sweep, indexed by `spectrum`:

| Column | What |
| --- | --- |
| `cycle_num`, `step_num` | the step the sweep was run in |
| `test_time_start`, `duration`, `n_points`, `frequency_max`, `frequency_min` | the sweep itself |
| `potential_before`, `charge_before`, `discharge_before` | the last row before the sweep: the state the cell was in |
| `z_real_at_frequency_max`, `z_real_at_frequency_min` | real part at the two ends of the sweep (Ohm) |
| `z_abs_at_1khz` | `|Z|` at 1 kHz (Ohm), empty if 1 kHz is outside the sweep |
| `frequency_at_top` | frequency where `-z_imag` is largest (Hz) |

The last four need no model, so they can be followed from cycle to cycle:

```python
spectra.plot(x="cycle_num", y="z_real_at_frequency_min", marker="o")
```

A new sweep starts in a new step, and when the frequency turns back inside a
step: a sweep runs one way, so a jump back to the start frequency and a
sweep in the opposite direction both open a new one.

## In the step table

A step where more than half of the rows are impedance points gets the step
type `eis`. Such a step is neither a charge nor a discharge, so it adds
nothing to the capacities in the summary. Step types you give yourself are left as
they are: the step numbers in `override_step_types`, and every step when you
pass `step_specifications`.

## Hand the sweeps to an EIS library

```python
from cellpy.exporters import to_eis_arrays, to_eis_csv

frequencies, z = to_eis_arrays(c, spectrum=1)   # float64 (Hz), complex128 (Ohm)
```

These two arrays are the input of the open source EIS libraries:

```python
# impedance.py
from impedance.models.circuits import CustomCircuit

circuit = CustomCircuit("R0-p(R1,CPE1)", initial_guess=[0.01, 0.01, 1.0, 0.9])
circuit.fit(frequencies, z)

# pyimpspec (the library behind DearEIS)
import pyimpspec

data = pyimpspec.DataSet(frequencies=frequencies, impedances=z)
test = pyimpspec.perform_kramers_kronig_test(data)
```

Neither library is installed with cellpy.

For programs that read files, write one csv-file per sweep:

```python
paths = to_eis_csv(c, "spectra")                 # frequency, z_real, z_imag
paths = to_eis_csv(c, "spectra", header=True)    # with column names
paths = to_eis_csv(c, "spectra", spectra=[1, 5])
```

Without a header the files are what `impedance.preprocessing.readCSV` reads.

## What is not read yet

- Tried on Bio-Logic Modulo Bat files (`freq`, `|Z|` and `Phase(Z)` in the
  cycling file). Other testers that write a frequency, an impedance modulus
  and a phase angle per row should work, but have not been tried.
- Files that hold only an EIS technique (Bio-Logic PEIS and GEIS) do not load.
- Spectra from another instrument cannot be attached to a cell.
- The sweeps are not saved as tables of their own in a `.cellpy` file; they
  are found again in the raw data when the file is opened.
