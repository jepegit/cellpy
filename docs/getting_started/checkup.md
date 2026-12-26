---
description: "Confirm the cellpy command is on your PATH and the install looks healthy."
---

# Check your installation

Confirm the CLI is on your `PATH` and the install looks healthy.

## Version and sanity check

```console
cellpy info --version
cellpy info --check
```

!!! hint
    Some checks can fail while day-to-day features still work. Fix reported
    issues if you need the full feature set (for example Arbin `.res` drivers
    or mdbtools).

Config path and resolved settings:

```console
cellpy info --configloc
cellpy info --config
```

`-l` is short for `--configloc`; `-C` is short for `--config`. For a dump of
legacy-style parameters, `cellpy info --params` / `-p` is still available.

## Useful commands

```console
cellpy --help
```

Typical subcommands:

| Command | Role |
| --- | --- |
| `setup` | Create / refresh `cellpy.toml` and folders |
| `info` | Version, config location, checks |
| `edit` | Open the config, database or environment file |
| `new` | Start a batch experiment from a template |
| `run` | Run a batch job from the shell |
| `serve` | Start Jupyter |
| `pull` | Download examples or tests (needs git) |
| `convert` | Upgrade a legacy cellpy file |
| `mcp` | Run cellpy as an MCP server — [connect an agent IDE](../agents/mcp.md) |

Help for a subcommand:

```console
cellpy info --help
```

Every sub-command and option is listed in the
[command-line reference](../reference/cli.md). Note that
`cellpy setup migrate` (legacy `.conf` → `cellpy.toml`) is a sub-command of
`setup`, not a top-level command.

## Upgrade

```console
uv pip install --upgrade cellpy        # or: python -m pip install --upgrade cellpy
```

Or with conda:

```console
conda update -c conda-forge cellpy
```

## Pre-releases

```console
python -m pip install cellpy==X.Y.ZrcN    # the pre-release version you want
```

A plain install skips pre-releases, so name the version you want to test (the
[release history](https://pypi.org/project/cellpy/#history) lists them). `--pre`
works too, but it also installs pre-releases of the packages cellpy depends on.

## Still not working?

[Troubleshooting](../troubleshooting.md) is indexed by symptom —
error messages, files that will not load, and numbers that look wrong.
