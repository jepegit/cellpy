# Remote paths (SSH / SFTP)

cellpy can load raw data (and read cellpy files) from a remote host using
`ssh://`, `sftp://`, or `scp://` URIs. Remotes are handled by
`cellpy.internals.otherpath.OtherPath`, a thin wrapper around
[`universal_pathlib.UPath`](https://github.com/fsspec/universal_pathlib)
(fsspec + Paramiko). Instrument loaders still receive a **local** file: cellpy
copies the remote object to a temporary directory first.

Remote paths need the `remote` extra: `pip install "cellpy[remote]"`. The conda
package includes it.

## Supported schemes

| Scheme | Notes |
| --- | --- |
| `ssh://` | Supported (Paramiko via fsspec) |
| `sftp://` | Supported |
| `scp://` | Accepted as an alias; implemented as SFTP |

Other URI schemes (HTTP, FTP, SMB, cloud object stores, …) are **not** supported
as `rawdatadir` / path inputs and raise a clear error.

Example URI:

```text
sftp://user@hostname/home/user/lab/raw/20160805_test001_45_cc_01.res
```

## Credentials

Set one of these environment variables (or in your `.env_cellpy` file):

| Variable | Purpose |
| --- | --- |
| `CELLPY_KEY_FILENAME` | Path to an SSH private key (preferred) |
| `CELLPY_PASSWORD` | Password fallback if no key is set |
| `CELLPY_HOST` / `CELLPY_USER` | Optional helpers used by some tools/tests |

Paramiko may also use your SSH agent for keys that the agent already holds.
Do not put passwords in the cellpy YAML config file.

### OpenSSH `Host` aliases

A URI may use the short name from `~/.ssh/config`:

```text
scp://odin/home/user/projects
```

```text
Host odin
  HostName d1-odin-01.example.org
  User jepe
  IdentityFile ~/.ssh/id_odin
```

cellpy reads that file when it connects (Paramiko, including `Include`).
The URI text stays `scp://odin/...`; the connection uses the real host.

| SSH config key | Effect |
| --- | --- |
| `HostName` | DNS name or IP used for the connection |
| `User` | Used when the URI has no `user@`. A user in the URI wins |
| `Port` | Used when the URI has no port. A port in the URI wins |
| `IdentityFile` | Used when `CELLPY_KEY_FILENAME` and `CELLPY_PASSWORD` are both unset |

`CELLPY_KEY_FILENAME` wins over `IdentityFile`. `CELLPY_PASSWORD` is used only
when no key file is set. `ProxyJump` and `ProxyCommand` are not applied.

`check_connection` prints the rewrite (`odin` → the resolved authority)
before it tries the network. A short name with no `HostName` in that file
is still used as a DNS name, and the diagnostic says so.

If an earlier failed listing left journal `raw_file_names` empty, recreate
the journal after the alias resolves.

## Configuring a remote raw-data directory

In the config / parameters paths section:

```yaml
Paths:
  rawdatadir: sftp://user@hostname/home/user/lab/raw
  cellpydatadir: C:/data/cellpyfiles
```

Then normal discovery and load APIs work:

```python
from cellpy import get
from cellpy.internals.connections import OtherPath
from cellpy import filefinder

raw = OtherPath("sftp://user@hostname/home/user/lab/raw")
files = filefinder.find_in_raw_file_directory(raw_file_dir=raw, extension="res")
c = get(files[0])  # copies remote → local temp, then loads
```

Use `cellpy.utils.helpers.check_connection()` (or
`cellpy.internals.connections.check_connection`) to diagnose a remote path.

## Cellpy files

- **Read** from a remote `.cellpy` / `.h5` path is supported: the file is copied
  locally before HDF5/v9 open. `load_raw=False` needs a local file.
- **Save** to a remote path is **not** supported and raises `ValueError`. Save
  locally, then upload with your own tools if needed.

## Behaviour notes

- `exists` / `is_file` / `is_dir` query the remote filesystem (they no longer
  assume “always true”).
- `OtherPath.copy()` downloads to a new temporary folder (or a directory you
  pass) and returns a local `pathlib.Path`. Two files with the same name never
  share a copy, so loads can run in parallel. You remove the folder yourself;
  `with path.as_local() as local:` does it for you.
- `cellpy.get` and the other loads remove their temporary copy when they are
  done.
- If the server has closed the connection (a restart, an idle timeout), the next
  load connects again. A load that is running when the connection closes fails.
- `OtherPath` is **not** a subclass of `pathlib.Path`. Prefer
  `isinstance(x, OtherPath)` or `os.fspath(x)` for local paths.
- Remote `OtherPath.rglob` (and deep `listdir`) **follows directory symlinks**
  when walking a tree, with a cycle guard. This matters when `rawdatadir` is a
  shared projects root and each project folder is a symlink (common on some
  lab file servers). Plain fsspec/UPath `rglob` does not follow those links.
  Shallow `glob` / `listdir(levels≤1)` stay non-recursive and do not add extra
  follow behaviour.
- **`Batch.auto_use_file_list` / `find_in_raw_file_directory`:** dumping an
  entire shared `rawdatadir` (all projects) over SFTP can still be expensive
  even though cellpy follows symlinks. Give the batch a `project`, or point
  `rawdatadir` at the project folder, or set `auto_use_file_list: false`.
  Remote dumps use a
  file-only listing (`files_only`) and, when the SSH session allows it, a
  single remote `find -L … -type f` for speed, with a walk fallback. A warning
  is logged if the dump returns thousands of paths. The recommended layout is
  one shared `rawdatadir` with a folder per project, named exactly as the batch
  `project`: the dump then only covers that folder. If the folder does not
  exist, the error suggests folders with a similar name. The default is
  `auto_use_file_list: false`; when enabled, batch dumps the directory **once**
  (project-scoped when the batch has a `project`) and matches every cell
  against that list instead of searching per cell — wiring it into the v3
  journal path is tracked in issue #900.
- **Batch load executor.** `batch.load(..., executor="threads")` overlaps cell
  loads and mainly helps *reopening* local `.cellpy` files; a first load of
  remote raw files does not overlap on the wire. See
  [Using cellpy from an agent](../agents/index.md#recipe-loading-many-cells-batch-and-its-speed-knobs).

## Live SFTP tests (Docker)

Property tests against a real SFTP server live in
`tests/test_otherpaths_sftp.py` (marker `onlylocal`, deselected by default).
They start `docker/sftp-test/compose.yml` automatically when Docker is available:

```bash
uv run pytest tests/test_otherpaths_sftp.py -m onlylocal
```

See `docker/sftp-test/README.md`.
