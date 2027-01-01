# Piano sheet music simplifier

Help an intermediate pianist play a difficult piece. Judge left-hand changes by
playability and musical fidelity. Give those priority when they conflict with
technical elegance. Keep source files intact.

## Local checks

From the repository root, use Git, Python 3.11 through 3.15 and system Ruby with
RubyGems (on Ubuntu install ruby-full and build-essential). Run these commands
in a fresh checkout. Use the project virtual environment for Python and
pre-commit commands. The first hook run downloads its dependencies.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pre-commit
# Smoke test for the plan contract
.venv/bin/python -m unittest discover -s tests -p test_simplification_plan.py
```

Use [checks by change type](docs/TESTING.md#checks-by-change-type) for dependency
updates, bug fixes and pipeline changes. Before handing off changes, run `.venv/bin/python scripts/check_pr.py`. Fetch the
latest base with `git fetch origin main` before opening a PR. The script checks
current file contents against the merge base with `origin/main`, including
committed, staged, unstaged and new non-ignored files.
Pass another ref as a positional argument for a different target. Review any
hook fixes and rerun. Use `.venv/bin/pre-commit run --all-files` for repository-wide
changes such as hook updates, to verify hooks in a fresh checkout, and to
reproduce the main branch check. When changing runtime dependencies, update the pins in `requirements.txt` and
in both local hooks' `additional_dependencies`. `scripts/check_dependency_pins.py`
(the `dependency-pins` hook) reports a mismatch, and the `dependencies` workflow
runs a clean install, `pip check` and the unit suite on Python 3.11 through 3.15,
plus a Pyright pass, for any PR touching `requirements.txt`. Follow
[dependency updates](docs/TESTING.md#dependency-updates) for the extra checks
that packages affecting score output need.

Python changes trigger the unit suite. Run it directly with
`.venv/bin/python -m unittest discover -s tests -v`. Unit tests and local checks
require no API key. PDF recognition needs Audiveris and rendering needs MuseScore
or LilyPond. See [setup](docs/SETUP.md) for end-to-end dependencies. Report the
checks you ran, any skips and their reasons. Use the [PR template](.github/pull_request_template.md)
to link the issue and record verification. Update the affected examples or
artifact documentation when changing flags, outputs, or run diagnostics.

## Post-push CI checks

1. Record the PR head SHA. Follow [the applicable checks](docs/TESTING.md#verify-the-pr-head)
   through completion for that revision, including every Python version and coverage.
1. Inspect failing steps and diagnostics. For score changes, review the available
   synthetic outputs. Fix in-scope regressions when authorized.
1. Recheck the head before reporting. Repeat for any new commit. Link the runs,
   distinguish the tested merge SHA from the head, and report local results,
   skipped checks and unresolved gaps. Leave merging to the maintainer.

## Score changes

Before pushing or attaching a score, follow the [score sourcing guide](docs/SCORE_SOURCING.md),
including its [review checklist](docs/SCORE_SOURCING.md#review-checklist)
and [notice template](docs/SCORE_SOURCING.md#notice-template). Start with metadata only.

* Preserve right-hand pitches and timing, meter, repeats and measure boundaries
  when simplifying the left hand. Honor measures marked `preserve`.
* The AI may emit only a JSON plan. Local code validates it and writes the
  MusicXML. See the [plan contract](docs/ARCHITECTURE.md#plan-contract).
  For schema changes follow the [plan checklist](.claude/skills/changing-the-plan-schema/SKILL.md).
* Cover behavior changes with unittest regressions. For imports and exports,
  exercise the public command with a small synthetic score and inspect the
  resulting MusicXML or diagnostics. Reuse builders in `tests/fixtures.py`.
  Keep private scores and credentials out of fixtures. See [testing](docs/TESTING.md).

## Where to look

* See the [README](README.md) for backend selection and CLI flags.
* Start with [architecture](docs/ARCHITECTURE.md) for pipeline changes.
  Keep the Mermaid diagram current and the CLI dispatcher in `main.py` thin.
* Register artifacts in `ARTIFACT_SPECS` in `run_artifacts.py`. Preserve filenames
  consumed by `compare_runs` and `run_e2e.sh`. See [debugging](docs/DEBUGGING.md).
* Follow [documentation conventions](docs/DOCUMENTING.md) for comments and docstrings.

## Reusable workflows

In Codex, use the examples below with the relevant issue, PR or change.
Claude Code finds the same skills through symlinks in `.claude/skills/`, so
`/review-pr` works there too. Another client can read and follow the linked
file directly. Edit each workflow only in its SKILL.md under `.agents/skills/`
and do not copy it here.

* [Implement an issue](.agents/skills/implement-issue/SKILL.md) with `$implement-issue #126`.
* [Review a PR](.agents/skills/review-pr/SKILL.md) with `$review-pr #127`.
* [Verify score changes](.agents/skills/verify-score-changes/SKILL.md) with
  `$verify-score-changes compare this branch with origin/main`.
