# cellpy

## What this project is

Python library + `cellpy` CLI for battery/cell cycling data (no hosted GUI).
Researchers and other libraries ingest tester files, build step/summary tables,
plot, and persist `.cellpy` archives.

## Stack / runtime

- Python 3.13, package manager **uv** (`uv.lock`, hatchling, git-tag version).
- Local interpreter: `.venv` from `uv sync`. Always `uv run …` — never bare
  `python`, and never conda for day-to-day pytest.
- Conda (`environment*.yml`, `github_actions_environment.yml`, feedstock) is
  **only** for conda-forge packaging and scheduled Tier-3 CI. Use it when the
  issue is specifically "does conda install / that env file work?"
- Issue-flow's generic "if conda is documented, don't substitute uv" does
  **not** apply: this file is the toolchain source of truth.

## How to run / test

```bash
uv sync
uv run pytest                              # full suite (default marker deselection in pyproject.toml)
uv run pytest -m essential                 # fast smoke — same subset as PR CI Tier 1
```

See also [testing-and-coverage.md](testing-and-coverage.md) and [ci-tiers.md](ci-tiers.md).

## Conventions

- **PR merge gates:** `.github/workflows/ci.yml` runs `pytest -m essential` and
  the full Linux suite with plotting extras (`uv`). The full conda/platform
  matrix is Tier 3 in `ci-scheduled.yml` (weekly + manual). The benchmark
  compare (warn +20%, fail +100%, ubuntu/`uv`, same committed baseline) runs
  in that scheduled workflow, not on pull requests (#1178).
- **Lint:** PR CI runs `uv run ruff check src` (pyflakes, bugbear, logging rules; config in
  `pyproject.toml`). Findings that predate it are baselined in `[tool.ruff.lint.per-file-ignores]`;
  when you touch a listed file, fix its findings and shorten its entry. Formatting is still black.
  Log through `logger = logging.getLogger(__name__)`, never the root logger (`LOG015`).
- **`@pytest.mark.essential`:** Any test that must block a merge **must** carry this marker.
  Add it when the test guards read → step table → summary, cellpy-core parity, golden-fixture
  oracles, or other regressions you cannot leave to the scheduled run only. Keep the set
  small so Tier 1 stays fast. Document new suites in `tests/README.md` when they use goldens.
- **Paths in tests (cross-platform):** CI runs on Linux; local dev is often Windows. When
  tests or committed golden artifacts store file paths (e.g. `metrics.json` `source` fields),
  normalize to **forward slashes** — use `pathlib.Path(...).as_posix()` or
  `path.replace("\\", "/")`, not raw `str(path)` on Windows. Parquet/frame comparisons are
  unaffected; string metadata in JSON is where `\` vs `/` bites (see #433).
- **Agent usage docs (#682):** When a change alters the public `cellpy.get` /
  `CellpyCell` / `schema` / CLI surface that app-building agents rely on, update
  [`docs/agents/index.md`](../../docs/agents/index.md) and the
  short **Using cellpy (for agents)** section in root `AGENTS.md` in the same PR.
  Do not put long recipes inside the managed issue-flow block of `AGENTS.md`.
- **Local pytest:** `uv run pytest` / `uv run pytest -m essential`. Do not
  activate `cellpy_dev_313` or other conda envs unless the issue is conda
  packaging / scheduled CI.

## Entry points

- Main package: `src/cellpy/` (Python library).
- Issue-flow: `.issueflows/` (current issue under `01-current-issues/`).
- **cellpy 2 plans:** sibling repo `../cellpy-design-and-development/` (start at `CURRENT.md`; not `code-reviews/`).
- v2 epic: [cellpy-v2-epic.md](cellpy-v2-epic.md).
- cellpy-core integration: `../cellpy-core/.issueflows/04-designs-and-guides/`.

## Documentation

- Edit docs on **`master`** (same PRs as code). Do **not** use `v2-docs-stable`
  — that branch is retired (#768). See [docs-on-master.md](docs-on-master.md).
- Local preview: `uv run --group docs zensical serve` (more in
  `docs/contributing/developers_guide/dev_docs.md`).
- Read the Docs: **latest** ← `master`; **stable** ← latest release tag
  (e.g. `v2.1.0`).

## Release & version bump

**Strategy: git-tag derived** via `uv-dynamic-versioning` (see
[build-and-versioning.md](build-and-versioning.md) and
[release-procedure.md](release-procedure.md)).

- Do **not** edit a version into `pyproject.toml`.
- Latest tag → next pre-release on the same channel by default
  (e.g. after alphas, plan `v2.0.0rc1`; after soak, `v2.0.0`).
- Day-to-day cutter: source `.aliases`, then `release` (prints **last tag** +
  planned next post) or `release post` / `release patch` / `release vX.Y.Z…`.
- Create the tag **after** HISTORY is promoted and the tree is clean on
  `master` (prefer a PR for HISTORY; then cut the release):

```bash
git switch master && git pull --ff-only
# after HISTORY.md is merged:
gh release create v2.1.1.post4 --target master --generate-notes
# or: source .aliases && release post
```

- `/iflow-close bump` only **plans** the tag (records it in the status file);
  `/iflow-cleanup` (or a yolo close after merge) creates it on `master`.

## How to continue

Current work is **cellpy 2.5**, tracked in
[jepegit/cellpy#1420](https://github.com/jepegit/cellpy/issues/1420)
(milestone `v.2.5`). The plan is
`../cellpy-design-and-development/roadmap/stages/stage7-github-issues.md`.

### Record from 2026-12-05 (before 2.2.0)

Kept for history. The 2.2 tracking issue #783 is closed, and its open items
moved to #1420.

The grouped list is [task-list.md](task-list.md) in this folder. Plans and the
open decisions live in the sibling design repo:

`../cellpy-design-and-development/CURRENT.md`

Checked against GitHub 2026-12-05. J2 and J3 are decided.

1. **2.2.0** is the next release. It is not tagged. Closed and unreleased, so
   they ship in that tag: #270, #313, #687, #1226 (cellpy slice), #359, #1222,
   #1223. Still open and in 2.2.0: #1256 (`cellpy_units` on v9 reopen), #1255
   (`cell_name` on `cellpy.get`), #1178 (flaky benchmark onto the scheduled
   suite). #1254 is the probe duplicate of #1256; close it by hand.
2. The maintainer creates the GitHub release
   (`gh release create v2.2.0 --target master`). This environment's token
   cannot. PyPI follows `release.yml`. Then tick finished boxes on #783 and
   move #312, #888, #338, #306, #827, #691 and #352 to milestone `v.2.3`.
   They are still on `v.2.2`. CEL-21 (the #1226 90-file PEC run) goes with
   that 2.3 set. Connectors already call the streaming builders.
3. After the tag, confirm Stage 6 (still undecided: §9 decisions 1–8, including
   P0 and the X1/F3 amendments), then SPEED-30 F1 in cellpy-core and the X1
   legacy inventory in this repo. Those rows are not filed. Do not file
   coupling-review items 9–12 a second time; they are P0, P1–P4, X1, and
   "leave `internal_settings.py` until F1".
4. Do not invent answers for the undecided items: Δ verdicts for #1149 and
   #1131 (both issues are closed), Stage 6, and the `max_raw_files_to_merge`
   default (stays 20).
5. Eight refactoring proposals in
   [coupling-cohesion-review.md](coupling-cohesion-review.md) (PR #1261) are
   fileable and are not Stage 6. The task list schedules them as later. Read
   the review before filing them.

**Conventions.** One pull request per item. The maintainer decides what is
merged. For releases, see [release-procedure.md](release-procedure.md).
Boxes are ticked on #1420. Until 2026-12-04, workers defaulted to Grok 4.7 and demanding
work used Opus 5.5. Only Auto is available now; do not set a model override.

## Non-goals / known limitations

- TODO: Scope boundaries, known caveats, or things this project intentionally does not do.
