# Issue #1222: Metadata sources: map stored file URIs (smb://, share paths) to local paths

Source: https://github.com/jepegit/cellpy/issues/1222

## Original issue text

## Problem

`cellpy.get(source=..., ...)` opens `MetaRecord.files` directly (`_from_metadata_source` in `cellreader.py`: `filename = ref.uri`). A database that stores where a file lives on the lab share cannot be opened:

```text
cellpy.get(source="batbase", key="golden_pec", kind="tag")
ValueError: Remote scheme 'smb' is not supported by cellpy. Supported schemes: ssh, sftp, scp.
```

Found on a BatBase dev stack (PostgreSQL, cellpy worker) with the PEC exports in `testdata/data/pec_multiple_tests`, registered in BatBase as `smb://lab-share/pec/Test<N>.csv`. The same load works once the stored URI is a local path (checked with `kind="external_id"`), so the file pointers themselves work (cellpy/cellpy-connectors#11).

A database cannot store one path that is right on every machine: the share is `\\server\share` on Windows, `/mnt/share` on a Linux worker, `/Volumes/share` on a Mac.

## Proposal

A prefix map applied where `_from_metadata_source` turns `FileRef.uri` into `filename` / `cellpy_file`:

```text
CELLPY_URI_MAP="smb://lab-share/pec=/mnt/pec;smb://lab-share/arbin=/mnt/arbin"
```

- pairs separated by `;`, prefix and local folder by the first `=`, longest prefix first;
- also settable in the prms (e.g. `prms.Paths.uri_map`), env wins;
- a URI with an unsupported scheme and no matching prefix: the error names the setting;
- `used` / provenance keeps the stored URI, so `_file_ref_matches` and `ExternalLink` still compare like with like (to check: they compare `FileRef.uri` with `FileID.full_name`, which would then be the local path).

cellpy-connectors has the same logic for `cellpy connectors batbase process` (`CELLPY_BATBASE_PATH_MAP`, `parse_path_map` / `local_path` in `batbase_results.py`, longest prefix first, `file://` and plain paths pass through). Once cellpy has this, connectors can drop its own copy and both paths behave the same.

## Related

- Loader choice: without `instrument=`, `cellpy.get` uses the configured default (Arbin) for anything but `.cellpy` / `.h5`, so a `.ndax` without `instrument="neware_nda"` fails with "Reading Arbin .res on Linux/macOS needs mdbtools". Metadata sources should always send `FileRef.loader`; a suffix pick for unambiguous suffixes (`.ndax`, `.nda`, `.mpr`) would make direct loads friendlier too.
