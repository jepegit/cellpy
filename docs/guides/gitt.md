# Diffusivity and equilibrium voltage from GITT

GITT (galvanostatic intermittent titration technique) applies short pulses of
constant current with a long rest after each. [`gitt.pulses`][cellpy.gitt.pulses]
finds the pulses in a loaded cell and gives the equilibrium voltage and the
diffusivity for each of them.

```python
from cellpy import gitt

table = gitt.pulses(c, cycles=5, radius=1.8e-6)   # particle radius in metres

table[["direction", "capacity", "v_eq", "diffusivity"]]
```

There is one row per pulse, for charge and discharge. Use
`direction="charge"` to keep one of them. All values are in SI units, except
`capacity`, which is in Ah, and `rest_drift`, which is in V/h.

```python
charge = table[table.direction == "charge"]
charge.plot(x="capacity", y="v_eq")
charge.plot(x="capacity", y="diffusivity", logy=True)
```

A worked example of finding the GITT cycles in a file is in the
[GITT tutorial](../examples/05_GITT.md).

## What counts as a pulse

A pulse is current in one direction for at most `max_pulse` seconds
(default 3600), with a rest of at least `min_rest` seconds (default 300)
before and after. Use `cycles=` to pick the GITT cycles: a short ordinary
charge between two long rests also fits this description.

Pulses are found from the measured current. The step table is not used,
because it has one row for all the repeats of a looped step.

## How the diffusivity is calculated

The method is that of
[Weppner and Huggins (1977)](https://doi.org/10.1149/1.2133112), for spherical
particles with radius *R*:

```text
D = 4 / (9 π) · (R · (ΔE_s / τ) / (dE / d√t))²
```

`ΔE_s / τ` is the change in rest voltage over the pulse, divided by the length
of the pulse. `dE / d√t` is the slope of a straight line fitted to the voltage
against √t between `tmin` and `tmax` (default 1 and 60 seconds into the pulse).

Without `radius` you still get `d_over_r2`, the diffusivity divided by R². For a
flat electrode of thickness *L*, use `radius=3 * L`.

## Check these before you trust the numbers

| Look at | It should be | Otherwise |
| --- | --- | --- |
| `t_over_tau` | much smaller than 1 | the √t law does not hold: use a smaller `tmax` |
| `r_squared` | close to 1 | the voltage is not a straight line against √t: change `tmin` and `tmax` |
| `n_fit` | well above 3 | the data were logged too seldom at the start of the pulse |
| `rest_drift` | close to 0 | the rest was too short, and `v_eq` is not at equilibrium |

The method gives a somewhat low value also when these are fine. Tested on
an exact solution for a sphere, it is 8 % low at `t_over_tau` = 0.0014 and 23 %
low at 0.012.

`diffusivity` is NaN when it has no meaning: too few records for the fit, a
current that was not constant, or a voltage that moved against the current.

!!! warning "Full cells"
    The diffusivity is for one electrode with one particle radius. On a full
    cell without a reference electrode it mixes both electrodes.

## Compared with ampworks

The approach and the default fit window (1 to 60 s) follow the GITT analysis in
[ampworks](https://github.com/NatLabRockies/ampworks). ampworks finds the same
pulses and fits the same line. Two things differ:

- ampworks calculates dE/dt over two neighbouring pulses, and cellpy over the
  pulse itself. On the test cell the ratio between the two is close to 1 for
  the median pulse, and between about 0.7 and 1.4 for nine of ten pulses.
- `Eeq` in ampworks is the fitted voltage at the start of the pulse
  (`v_fit_start` in cellpy), which includes the voltage drop from the
  resistance. `v_eq` in cellpy is the last voltage of the rest.

## More analysis in ampworks

ampworks has more analyses than cellpy, such as ICI, HPPC and half-cell fits of
dQ/dV with loss of lithium and active material. cellpy can export a loaded cell
to it:

```python
import ampworks as amp
from cellpy.exporters import to_ampworks

data = to_ampworks(c, cycles=5, direction="charge")
params = amp.gitt.extract_params(data, radius=1.8e-6)
```

See [Export to ampworks](exporting.md#ampworks-gitt-ici-hppc-and-half-cell-fits)
for the other analyses and what to check.
