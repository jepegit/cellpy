# Issue #270: Add support for Biologic mpr data version 3

Source: https://github.com/jepegit/cellpy/issues/270

Labels: new feature, v2, cellpy2-stage5
Milestone: v.2.2
Stage 5 item: I1

## Body

**Is your feature request related to a problem? Please describe.**
I have mpr data version 3 files

**Describe the solution you'd like**
Adapt the Biologic reader to handle data version 3 files

**Describe alternatives you've considered**
None

**Additional context**
Already solved in Galvani (echemdata/galvani#36).
This issue is different from #87 and #187.

## Comment

jepegit (2024-03-12): "Hi. I have updated the biologic reader a bit."
The version gate in `biologics_mpr.py` still accepts only data-module
versions 0 and 2.
