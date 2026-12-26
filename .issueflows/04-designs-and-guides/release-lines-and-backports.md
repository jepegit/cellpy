# Release lines, pre-releases and backports (from 2.3 on)

**Status:** accepted by the maintainer 2026-12-18, including the three
proposals under "Decisions" below. Tooling (items 1 to 4 under "Changes
needed") added in the follow-up PR. Companion to
[`cellpy-v2-branching.md`](cellpy-v2-branching.md) and
[`release-procedure.md`](release-procedure.md). Where this document and those
two disagree for 2.3 and later, this one wins.

## Why

Up to 2.2 every release was cut from `master`: features and fixes went into the
next `2.2.N` tag together (2.2.3 shipped four new opt-in features). That works
while there is only one live line. From 2.3 on we want two things the current
setup cannot give:

1. **2.4 is tested by users before it is stable.** Pre-releases (`a`, `b`, `rc`)
   go to PyPI, where `pip install cellpy` ignores them unless asked.
2. **A bug found in 2.3 is fixed in 2.3 *and* provably fixed (or provably not
   present) in the 2.4 family.** "Remember to cherry-pick" is not enough; a
   check must fail if a 2.3 fix never reached `master`.

2.3.0 itself is released the old way, from `master`, without pre-releases.

## The lines

| Branch | Role | Accepts | Tags |
|--------|------|---------|------|
| `master` | Next minor (2.5 since 2.4.0 on 2026-12-26) | Everything | `v2.5.0aN`, `v2.5.0bN`, `v2.5.0rcN`, `v2.5.0` |
| `v2.4.x` | 2.4 maintenance | Bug fixes, security, dependency pins a fix needs. No features, no refactors. | `v2.4.1`, `v2.4.2`, … |
| `v2.3.x` | 2.3 maintenance: one roll-up release, critical fixes until 2027-03-26, then frozen | Critical fixes only | `v2.3.2`, … |
| `v1.x` | 1.x maintenance until 2027-07-26 | unchanged | `v1.*` |

- `v2.3.x` is created **at the `v2.3.0` tag** (`git branch v2.3.x v2.3.0`), right
  after 2.3.0 is published. The name follows the existing `v1.x`.
- At `v2.4.0` the pattern repeats: create `v2.4.x` at the tag. `v2.3.x` then
  gets one last roll-up release of what is pending, then critical fixes only
  for three months, then it is frozen (see "Decisions" below).
- At most **two 2.x lines are open at once**: `master` and the newest `v2.Y.x`.

## Pre-releases for 2.4 (all from `master`)

| Stage | Tag | When | What master accepts afterwards |
|-------|-----|------|-------------------------------|
| Alpha (optional) | `v2.4.0a1`, `a2`, … | A large 2.4 feature has landed and needs outside testers | Everything |
| Beta | `v2.4.0b1`, … | **Feature freeze:** every issue in the 2.4 milestone is merged or moved out | Fixes, docs, tests. New features wait (keep the PR open, or target 2.5) |
| Release candidate | `v2.4.0rc1`, … | No known blocker; full test suite and benchmarks green | Only fixes for rc blockers |
| Stable | `v2.4.0` | The last rc has been out **7 days** with no new blocker | Everything (2.5 opens) |

Rules:

- Every pre-release is a GitHub release made with `--prerelease`. PEP 440 does
  the rest: `2.4.0b1` is a pre-release on PyPI, `pip install cellpy` skips it,
  `pip install --pre cellpy` / `uv pip install --prerelease=allow cellpy` picks
  it up.
- A fix during rc soak means a new `rcN+1` and a new 7-day clock. Tags are never
  reused or moved.
- Read the Docs "stable" follows the highest non-pre-release tag, so pre-releases
  do not change it. conda-forge follows **stable only**.
- `HISTORY.md` gets one `## [2.4.0]` section at stable. Pre-releases use GitHub's
  generated notes plus a short "what to test" paragraph.
- Pin `cellpycore==…` exactly in every pre-release commit, not only at stable,
  so a tester's bug report maps to a known core.
- If the freeze has to last longer than about three weeks, cut `v2.4.x` early at
  `rc1` instead of freezing `master` (and then the backport rules below apply to
  it during the soak).

## The bug-fix flow: master first, then backport

The default is **fix on `master`, cherry-pick to `v2.3.x`.** Because `master`
is where 2.4 lives, a fix that starts there cannot miss the 2.4 family.

```
issue (label affects-2.3)
  │
  ├─ write a regression test that fails on v2.3.x
  │
  ├─ A. test also fails on master (the normal case)
  │     PR → master (fix + test, Changelog trailers), label backport-2.3
  │     after squash-merge: cherry-pick -x the squash commit onto v2.3.x
  │     PR → v2.3.x (same commit message, same Changelog-Id)
  │
  └─ B. code on master has diverged so far that a cherry-pick is meaningless
        PR → v2.3.x with the fix + test
        AND either
          - a separate PR → master that fixes it there, reusing the
            *same* Changelog-Id trailer, or
          - a `Forward-port: not-needed (<reason>)` trailer on the v2.3.x
            commit, with the regression test showing master passes
```

Practical details:

- **Use `git cherry-pick -x`.** It keeps the message (so the `Changelog`,
  `Changelog-Date` and `Changelog-Id` trailers travel with the fix and land in
  both lines' `HISTORY.md`) and adds `(cherry picked from commit <sha>)`.
- Backport branch name: `<N>-backport-2.3-<slug>`. Resolve conflicts in favour of
  the 2.3 code; the 2.3 PR description links the master PR.
- The regression test goes into both lines. It is the evidence that the fix is
  in each family.
- During the 2.4 pre-release phase a case-A fix simply ships in the next
  `v2.4.0bN`/`rcN` as well as the next `v2.3.N`.
- Not every master fix needs a backport. Backport when a 2.3 user is affected
  (wrong numbers, crashes, data loss, install breakage). The `backport-2.3`
  label is the decision record.

## The safety net: a forward-port check

A small script, `dev/release_lines.py check`, compares the maintenance branch
with `master`:

1. List the commits on `v2.3.x` since its merge base with `master`.
2. Each must either
   - carry a `Changelog-Id` that also appears in a `master` commit after the
     branch point, or
   - say `(cherry picked from commit <sha>)` with `<sha>` on `master`, or
   - carry a `Forward-port: not-needed (<reason>)` trailer (release-prep
     commits such as a `HISTORY.md` roll-up use this too).
3. Anything else is printed as **missing on master** and the script exits
   non-zero.

Where it runs:

- **Hard gate in `release.yml`** before any `v2.4.*` tag (pre-release or stable)
  is published. A 2.4 pre-release cannot ship while a 2.3 fix is missing from
  it.
- On every PR to `v2.3.x` and in the weekly scheduled CI, as a report, so a
  missing forward-port shows up within days rather than at release time.

The same script offers `dev/release_lines.py backport <sha> --to v2.3.x`, which
creates the backport branch and runs `git cherry-pick -x`, so the mechanics are
one command.

## Changes needed to make this real

Items 1 to 4 are done in the follow-up PR. Items 5 to 7 are maintainer steps.

1. **`release.yml` validation.** Today every `v2.*` tag must be on `master`.
   New rule: a final or `.postN` tag `v2.Y.Z` is accepted on `master` *or* on
   `v2.Y.x`; a pre-release tag `v2.Y.Z{a,b,rc}N` only on `master`; and for tags
   on `master` the forward-port check must pass when a `v2.*.x` branch exists.
2. **`ci.yml` triggers.** CI runs only for `master` today. Add `v*.x` to the
   `push` and `pull_request` branch lists, so PRs to `v2.3.x` (and `v1.x`) are
   tested.
3. **`dev/release_lines.py`** with `check` and `backport`, plus tests on a
   throw-away git repo.
4. **`.aliases` `release` helper.** It takes the newest tag in the whole repo and
   targets `master` for every `v2.*` tag. On `v2.3.x` after `v2.4.0a1` exists,
   `release patch` would plan `v2.4.1`. It must use the newest tag reachable
   from `HEAD` (`git describe --tags --abbrev=0`) and target the current branch,
   and pass `--prerelease` for `a`/`b`/`rc`.
5. **Labels** `affects-2.3` and `backport-2.3` (and, later, `-2.4`).
6. **Branch protection on `v2.3.x`**: same rules and required check
   (`essential (linux / uv)`) as `master`. `release.yml` refuses to publish
   from a `v2.Y.x` branch that is not protected, so this step comes before the
   first 2.3.N release.
7. **Create `v2.3.x`** at `v2.3.0` right after the 2.3.0 release, and update
   [`release-procedure.md`](release-procedure.md) and
   [`cellpy-v2-branching.md`](cellpy-v2-branching.md) to point here.

Known side effects, checked:

- Version numbers come from the nearest tag reachable from `HEAD`
  (`uv-dynamic-versioning`). After the branch point, `master` builds as
  `2.3.0.postN.devM+g<sha>` until `v2.4.0a1` is tagged, and `v2.3.x` builds from
  its own `v2.3.N` tags. No configuration change is needed.
- Dependabot keeps targeting `master` only. A dependency bump reaches `v2.3.x`
  only when a fix needs it, as a normal backport.

## Who can publish to PyPI (hardening, 2026-12-20)

`release.yml` accepts a final or `.postN` tag from a `v2.Y.x` branch only when
that branch is listed in `.github/release-lines.txt` **as read from
`origin/master`** and GitHub reports it as protected. A branch that someone with
write access pushes and tags is refused until a reviewed change on `master`
adds it to the list. Tags must also be well-formed (`vX.Y.Z`,
`vX.Y.Z{a,b,rc}N`, `vX.Y.Z.postN`). Adding a line: create and protect
`v2.Y.x`, then add it to `.github/release-lines.txt` in a PR to `master`.

These checks are a guard against mistakes, not the security boundary. On a
`release` event GitHub runs `release.yml` **from the tagged commit**, so anyone
who can push a branch and publish a release can also ship a commit whose
`release.yml` skips validation. The real gate is in the repository settings,
outside the code:

1. **`pypi` environment** (Settings > Environments > pypi):
   - Required reviewers: the maintainer(s). Every publish then waits for a
     click in the Actions UI.
   - Deployment branches and tags: "Selected branches and tags", add the tag
     pattern `v*`.
2. **Tag ruleset** (Settings > Rules > Rulesets, target tags `v*`): restrict
   creations, updates and deletions, with only the maintainer role in the
   bypass list, so write collaborators cannot create release tags.
3. **PyPI trusted publisher** (pypi.org > cellpy > Publishing): the GitHub
   publisher names workflow `release.yml` **and** environment `pypi`, so no
   other workflow or environment can mint a PyPI token.

## Decisions (accepted 2026-12-18)

1. **Support window for 2.3 after 2.4.0.** One roll-up `v2.3.N` right
   after 2.4.0, then critical fixes only (data corruption, wrong numbers,
   install breakage) for three months, then `v2.3.x` is frozen.
2. **Freeze master vs. early `v2.4.x`.** Freeze `master` from `b1`;
   cut `v2.4.x` at `rc1` only if the freeze runs long.
3. **Alphas.** Optional, only when a big feature needs outside
   testers. Betas and at least one rc are mandatory for every minor release from
   2.4 on.
