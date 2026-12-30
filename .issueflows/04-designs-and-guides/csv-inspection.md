# Opt-in inspection of cycling exports

[Issue #338](https://github.com/jepegit/cellpy/issues/338) asks how a user can choose a reader before loading a text export. Several readers accept CSV and some model names are aliases. A wrong automatic choice can silently change the interpretation of a column.

## Decision

Expose a separate helper in `cellpy.readers.csv_inspection`. Inspect up to 100 physical lines within 64 KiB and reserve one byte for detecting a truncated sample. Use the existing PEC header and cell-block rules and the built-in model configurations. Resolve unit placeholders before comparing columns in a single header record. Report physical lines before any blank-line removal. Require first-record width as a structural check and leave values and all loading decisions to the caller.

Group model aliases by their configuration module. Two separate modules with the same visible fields remain ambiguous. Restrict suggestions to the established text configurations and exclude the unfinished Maccor ZERO template. A multi-cell PEC file requires a separate cell choice. Keep filenames, metadata and sample rows out of the returned object.

## Alternatives

Suffix-based routing cannot distinguish vendors or layouts. Calling every loader would read the measurement data, run preprocessors and change the cost of opening a file. An opt-in helper leaves automatic routing, custom loaders and existing import defaults unchanged.
