# Testing

The suite uses `unittest`. See [local checks](../AGENTS.md#local-checks) for setup. This
page covers what's in [`tests/`](../tests/) and why, so regressions in LH simplification stay
caught instead of relying on manual inspection.

## Before adding music

Start with metadata only. Follow the [score sourcing guide](SCORE_SOURCING.md),
[review checklist](SCORE_SOURCING.md#review-checklist) and
[notice template](SCORE_SOURCING.md#notice-template) before any upload.
Use only inputs approved for the intended use, including public CI or a live API call.

## Running the tests

```bash
# Full suite
.venv/bin/python -m unittest discover -s tests -v

# One module / class / method
.venv/bin/python -m unittest tests.test_simplification_plan.SimplificationPlanTests.test_validate_plan_rejects_missing_measure

# Check files changed for the PR
.venv/bin/python scripts/check_pr.py

# After changing a runtime pin (pins must match across requirements.txt and the hooks)
.venv/bin/python scripts/check_dependency_pins.py

# After editing .dockerignore, the Dockerfile copy scope or files under src/,
# tests/ and scripts/ (needs git, rsync and a running Docker daemon)
scripts/check_docker_context.sh

# Everything pre-commit enforces (lint + pyright + tests)
.venv/bin/pre-commit run --all-files
```

## Verify the PR head

After a push or during review, record the full PR head SHA and changed paths.
With a GitHub connector, fetch the PR and its changed files, then list
`pull_request` runs for that head SHA. Match the runs to the PR and inspect
the latest attempt's jobs, steps, logs and artifacts. Refresh until all
applicable jobs finish or you can explain what blocks verification.

With GitHub CLI, start in the repository and substitute the open PR number.

```bash
pr=123  # replace with the PR number
head=$(gh pr view "$pr" --json headRefOid --jq .headRefOid)
echo "$head"
gh pr diff "$pr" --name-only
gh run list --event pull_request --commit "${head:?Missing PR head}" --limit 50 \
  --json databaseId,workflowName,status,conclusion,url
gh pr checks "$pr" --watch
```

Compare the full PR diff with each workflow's `pull_request` trigger.
The watch command follows the live PR and can miss checks that have yet to
start. Repeat the run lookup for the recorded SHA and inspect each run with
`gh run view RUN_ID --verbose`. Use `gh run view RUN_ID --log` to find the
commit at the end of checkout. GitHub normally tests a temporary merge of
the PR head into its base. A PR with merge conflicts gets no such runs, so
check `gh pr view "$pr" --json mergeable` before waiting on checks. A push run
on `main` covers a different event.

| Workflow | When to expect it | Jobs to verify |
| --- | --- | --- |
| [pre-commit](../.github/workflows/pre-commit.yml) | Every PR, including docs only | Five changed-file jobs (Python 3.11 through 3.15) and a separate full suite under coverage on 3.13. Individual hooks can skip unrelated files. |
| [dependencies](../.github/workflows/dependencies.yml) | Changes to `requirements.txt` or this workflow | Five clean installs with tests and the Pyright job |
| [PDF smoke](../.github/workflows/pdf-smoke.yml) | Paths listed in the workflow, including `src/**`, Docker inputs and smoke scripts | One offline job covering direct and rasterized inputs and six clean scores |

Mark a workflow **not applicable** only when its trigger excludes the diff.
For example, a docs-only PR needs pre-commit and coverage but neither filtered
workflow. Keep queued or running checks pending. Report a missing expected
run, access restriction or required approval as unverified. Record skipped,
cancelled, timed-out and failed jobs explicitly. Only success counts as a pass.

- For a failure, open the first failing step (`gh run view RUN_ID --log-failed`)
  and any diagnostics. Reproduce with the [focused checks](#checks-by-change-type)
  on the branch and base. When authorized, fix regressions in scope, rerun
  local checks and verify the new push. During review, report the finding.
  If blocked, name the job, link the run and explain what remains unresolved.
- For score changes, [inspect the synthetic outputs](#review-a-pdf-smoke-run-on-github)
  when available. Match the artifact to the run, attempt and SHA printed by
  checkout. Report automated results, visual inspection and pianist feedback
  separately, including any review still needed.

Before reporting, fetch the PR again (`gh pr view "$pr" --json headRefOid`).
If the head changed, start over with the new diff and runs. Otherwise report
the head SHA, linked runs and conclusions, local commands and results, skips
and gaps. Record the tested merge SHA from checkout separately.

For example, on [#146](https://github.com/robert-7/piano-sheet-music-simplifier/pull/146)
the [first smoke run](https://github.com/robert-7/piano-sheet-music-simplifier/actions/runs/53105200895)
tested merge `4c34b2c` for head `cff6470`. After the boundary tests landed,
head `6c65de3` needed its [own run](https://github.com/robert-7/piano-sheet-music-simplifier/actions/runs/53161791051)
on merge `f407b89`.

## Checks by change type

Use the rows that apply. Update documentation when the behavior it describes
changes. Record the commands, results and skipped checks in the [PR template](../.github/pull_request_template.md).

| Change | Review together | Focused checks |
| --- | --- | --- |
| Python package | `requirements.txt`, both isolated hook environments in `.pre-commit-config.yaml`, Docker build | `scripts/check_dependency_pins.py` and the `dependencies` workflow check the pins and the clean install. Follow [dependency updates](#dependency-updates) and exercise the affected command |
| CLI or backend selection | `main.py`, command handlers, README examples | `test_main`, help output, a valid invocation and an invalid flag combination |
| PDF recognition or input validation | Audiveris integration, `source_validation.py`, setup and debugging guides | `test_audiveris`, `test_convert_pdf_to_musicxml`, `test_source_validation`, `test_source_repair`. Check a valid score and a blocked input |
| Left-hand reduction or export | Reducer, rewriter, score utilities, reports | `test_generate_simplified_musicxml_using_music21`, `test_musicxml_roundtrip`, `test_pickup_handling`, `test_repeat_preservation` |
| Plan schema or prompts | [Schema checklist](../.claude/skills/changing-the-plan-schema/SKILL.md), compact analysis, templates | `test_simplification_plan`, `test_generate_simplified_ai`, `test_musicxml_rewriter`. Inspect manual prompts and apply a saved plan |
| Run artifacts or reports | `ARTIFACT_SPECS`, `run_summary.json` readers, `compare_runs`, `run_e2e.sh`, `scripts/smoke_pdf.py`, [artifact map](DEBUGGING.md) | `test_run_artifacts`, `test_simplification_report`, `test_compare_runs`, `test_smoke_pdf`. Open a prior run and a fresh run |
| External tools or rendering | Dockerfile, Compose build arguments, [setup](SETUP.md), renderer command | Run the [PDF smoke test](#end-to-end-checks), inspect the resulting PDF and check failure reporting. The smoke test renders with MuseScore only, so also run the affected stage for a LilyPond change (`--convert-with-lilypond`) |
| Docker build context or image contents | `.dockerignore`, Dockerfile `COPY` sources, the Compose `environment` list, [image contents](SETUP.md#what-the-docker-image-contains) | `test_docker_packaging`, then `scripts/check_docker_context.sh`. A tracked file the image needs must be allowlisted, and no private file may reach the context |

### Bug fixes

1. Reproduce the failure on the base revision. Reduce it to a synthetic fixture
   and identify the expected result at the affected public entry point.
1. Add a regression test and show it fails for the original reason. Include a
   nearby valid case to catch overcorrection.
1. Apply the fix, rerun the focused test, then run the suite and changed-file
   checks above. For an export, reopen the written score. Compare right-hand
   pitches, onsets and durations, meter, repeats and bar lengths against the
   source. Check the intended left-hand change in the affected measures.
1. For a rejected input, inspect the exit status, source report and run summary
   in a fresh output directory. Verify the diagnostic identifies the problem.

### Dependency updates

1. Capture the baseline test results and a representative output. Keep unrelated
   upgrades separate so a behavior change can be traced to its cause.
1. Update the direct runtime pins in `requirements.txt` and the matching
   `additional_dependencies` of both the `pyright` and `unittests` hooks in
   `.pre-commit-config.yaml`. The hook environments are isolated and cannot
   reference the requirements file, so each pin is declared three times.
   `python scripts/check_dependency_pins.py` compares them (the
   `dependency-pins` hook runs it when either file changes) and names the
   package, both files and both line numbers of any disagreement. Review the
   resolved dependency changes, including packages imported directly via a
   transitive dependency. The Dockerfile installs the requirements file.
1. Run the verification for each package that affects score output (table
   below), then open the PR. The checks that follow are automatic.

What CI runs for a PR that changes `requirements.txt`:

| Check | What it verifies |
| --- | --- |
| `dependencies` workflow, Python 3.11 to 3.15 | A clean `pip install -r requirements.txt`, the resolved `pip freeze` list, `pip check` and the verbose unit suite. Any failure fails that Python version's job |
| `dependencies` workflow, type check | The `pyright` hook on all of `src/` with the pinned packages. The `pre-commit` workflow skips it on a PR that changes no Python file |
| `pre-commit` workflow | `dependency-pins` (copies agree) and `unittests` (the hook environment resolves and passes), on each Python version |
| `coverage` | The suite under coverage on 3.13 |

The `dependencies` workflow runs when `requirements.txt` or its own workflow file
changes. A PR that changes only `.pre-commit-config.yaml` still gets
`dependency-pins` and `unittests` from the `pre-commit` workflow, but no clean
install matrix or type check.

To reproduce the workflow locally, in a fresh virtual environment per Python version:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/check_dependency_pins.py
```

`pyright` is the only tool-only entry allowed in a hook list. A new tool-only
dependency needs an entry in `TOOL_ONLY` in `scripts/check_dependency_pins.py`.
Only `NAME==VERSION` pins are supported. Another form fails the check and asks
for the script to be extended first.

Automatic checks prove that the packages install together and that the suite
passes. They do not prove that the arrangement is still correct. For packages
that shape the output, also run the focused checks below on the base revision
and on the branch, and compare musical content (generated identifiers and
metadata can vary).

| Package | Used for | Also verify |
| --- | --- | --- |
| `music21` | Parsing, reducing and exporting every score | `test_musicxml_roundtrip`, `test_pickup_handling`, `test_repeat_preservation`, `test_generate_simplified_musicxml_using_music21`. Run one real MusicXML through `generate_simplified_musicxml` before and after. Compare right-hand pitches, onsets and durations, meter, repeats and bar lengths, and check the left hand in the changed measures |
| `pdf2image`, `opencv-python-headless` | Page rasterization for recognition (`--rasterize`) | Run the [PDF smoke test](#end-to-end-checks) for real Poppler and OpenCV coverage. Use `test_smoke_pdf` for the page and recognition checks |
| `pypdf` | Recovering title, composer and tempo from the PDF | `test_metadata_utils`. Run one PDF and confirm the title in the MusicXML |
| `openai-agents` (and the `openai` it brings) | The AI backend and the experimental agent path | `test_generate_simplified_ai`, `test_openai_utils`. Run `--simplifier openai --manual` and inspect the rendered prompts. With an API key, apply one live plan |
| `Jinja2` | Rendering the prompt templates | The `--manual` prompt render above |
| `python-dotenv` | Loading `.env` | `test_openai_utils`, and a run with a `.env` that sets `LOG_LEVEL` |

Record any version of Python 3.11 to 3.15 that you could not run locally. CI
covers the clean install on all five.

### End-to-end checks

Run the PDF smoke test from the repository root with Docker running.
The build needs network access and support for Linux amd64 containers.
No local score, Python installation, Compose configuration or API key is needed.

```bash
scripts/smoke_pdf.sh
```

The script builds the checkout and runs that image with networking disabled.
LilyPond engraves the original four-bar [exercise](../tests/data/pdf_smoke.ly)
as `exercise.pdf`. In `direct/`, the public `generate_simplified_pdf` command runs Audiveris, local
music21 simplification and the default MuseScore renderer. The check reparses
both the simplified score and the MusicXML music21 passes to MuseScore.
Expect four bars in order, 16 unchanged right-hand notes and 32 left-hand
eighth notes reduced to 16 two-note quarter chords, plus a readable PDF.

The same container then runs `convert_pdf_to_musicxml exercise.pdf --rasterize --dpi 300`
in a separate output directory, `rasterized/`. This resolution is specific to the
exercise. The CLI default remains 400 DPI. Check `rasterized/images/page-001.png`
for a single channel containing only black and white after OpenCV preprocessing.
The smoke test requires one page export, a passing `source_validation_report.json`
for that export and the same four bars, 16 melody notes and 32 bass eighths as
the direct input. Only the direct run simplifies and renders the exercise.
The same container then runs the [offline score checks](#offline-score-checks)
with rendering enabled.

Each run prints a fresh `user/output/pdf-smoke.*` directory, which is yours to
delete (`rm -rf user/output/pdf-smoke.*`). The container runs as your user, as
in Compose, so the files are not root-owned. On failure, start with `smoke.log`,
then check `audiveris.log` and `piano_learning.log` in the failing stage's directory.
For a PDF job, `run_summary.json` is written after rendering, so `outcome`
`success` means the PDF was produced and `render` records that stage.

`run_e2e.sh` remains a local check for `user/input/Kakariko_Village.pdf`.
Even with `--test-simplify`, it renders the original export. Use
`scripts/smoke_pdf.sh` to verify the simplified PDF.

### Offline score checks

To isolate arrangement changes from recognition, run the six synthetic scores
from the repository root. This needs only the Python environment.

```bash
out=$(mktemp -d)
echo "$out"
.venv/bin/python -m scripts.check_scores "$out"
```

Each case under `scores/` goes through `generate_simplified_musicxml` with
music21. The check reparses both files, comparing the melody (including
timing and ties), bar lengths, meter, repeats and expected bass events.
Add `--render` with MuseScore installed to check the wide chord's PDF and
the MusicXML sent to the renderer.

Read `score_summary.md` or `score_metrics.json` in the output directory.
An attack is a distinct left-hand onset. A chord counts as one attack and
one note per pitch. Tied continuations count once with their initial note.
Span includes pitches still sounding at each attack. Jump compares the lowest
sounding pitches at consecutive attacks. Both maxima show the first bar and
beat where they occur, using the destination for jumps. The pickup starts
at bar 0, beat 4. In 6/8 each dotted quarter is one beat.

### Review a PDF smoke run on GitHub

In **Actions** > **PDF smoke**, open the successful run for the PR and select
the matching attempt. Under **Artifacts**, download
`pdf-smoke-review-<run-id>-<attempt>-<sha>` within seven days. The run ID is
the number after `/runs/` in the URL. Match the SHA to the commit printed at
the end of the checkout step. For a PR this is the tested merge commit, which
can differ from the branch tip shown on the PR.

1. Compare `exercise.pdf` with `direct/exercise_simplified.MuseScore.pdf`.
   Check that all four bars are readable and the melody stays intact.
1. Open `direct/exercise.xml` (Audiveris recognition) and
   `direct/exercise_simplified.musicxml`. Check the pitches and timing of the
   16 right-hand notes and the change from 32 bass eighths to 16 two-note
   quarter chords.
1. In `direct/run_summary.json`, check for a successful local music21 run and
   rendering. Confirm `measuresChanged` is 4 in
   `direct/exercise_simplification_report.json`.
1. Check the Actions summary or `score_summary.md` for six passes and the time
   spent on the additional checks. In `score_metrics.json`, the arpeggio should
   go from 32 attacks to eight three-note chords spanning seven semitones.
1. In `scores/wide/`, compare `wide.musicxml` with `wide_simplified.musicxml`
   and `wide_simplified.MuseScore.pdf`. The first chord should shrink from 19
   to nine semitones. Check the unchanged inversion, melody tie and repeats.

All checks must pass. The review ZIP omits rasterized intermediates
and logs. On failure or cancellation, look for the separate `pdf-smoke`
artifact with the available diagnostics, also retained for seven days.
Build errors appear in the job log.

## Shared fixtures ([`tests/fixtures.py`](../tests/fixtures.py))

Score builders used across multiple test modules, so a new regression test doesn't need to hand-roll
a `music21.stream.Score`:

| Builder | Shape | Exercises |
| --- | --- | --- |
| `two_measure_broken_arpeggio_score` | 2 measures, busy 16th-note LH arpeggio | Beat-window reduction collapsing a dense texture |
| `alberti_bass_score` | 2 measures, classic low-high-mid-high LH | Reduction leaving an already-beat-aligned texture intact |
| `wide_chord_score` | Repeated 3/4 bar with tied melody | Compact a wide chord and leave a playable inversion intact |
| `held_bass_score` | Half note, rest and quarter note followed by walking bass | Preserve the sustain and intentional silence |
| `inherited_compound_score` | Two 6/8 bars with one meter marking | Reduce to two dotted quarters in each bar |
| `walking_bass_score` | 2 measures, single-note-per-beat LH line | Reduction being a no-op on an already-simple texture |
| `pickup_measure_score` | 1-beat pickup (measure 0) + one full 4/4 measure | Anacrusis measure-duration and plan handling |
| `score_with_repeat_barlines` | 2 measures, repeat-start on m1 / repeat-end on m2 | Repeat barlines surviving an LH-only rewrite |
| `two_voice_rh_score` | 1 measure, two simultaneous RH voices over a busy bass | RH voices being left alone (flattening them scrambles the melody) |
| `reversible_staff_score(bass_first)` | 2 measures, explicit clefs, tied treble melody + busy 16th-note bass; staff order swappable | Hand detection by clef/register, RH preservation and LH-only rewriting in both staff orders |

### Real OMR fixtures ([`tests/data/`](../tests/data))

`tests/data` holds small trimmed slices of real Audiveris files
(each header describes the transformation and pathology). They are listed in
`fixtures.REAL_OMR_FIXTURES`, and the local export regression runs on all four.
The directory also holds `pdf_smoke.ly`, a synthetic exercise for the
[PDF smoke test](#end-to-end-checks) rather than a real Audiveris file.
`scripts/smoke_pdf.py` repeats its notes, so edit the two together.
Source validation blocks `omr_bar_overshoot` and `omr_overfull_bar` at the public command.
Tests exercise the export layer separately on those inputs. The other two fixtures
lack a time signature, so bar-length checks cannot determine their meter.

| File | Pathology |
| --- | --- |
| `omr_voice_overshoot` | A voice overshoots the barline and the next bar lacks its id: music21 export raises `KeyError('2')` |
| `omr_bar_overshoot` | A note ends past the 3/4 barline: export clips it and spills the rest into the next bar |
| `omr_overfull_bar` | A bar holds more beats than its time signature: export moves later notes |
| `omr_overshooting_last_bar` | The last bar overshoots: export invents a bar the source lacks |

Prefer an independently written synthetic reproduction. If real OMR is essential,
obtain approval for the source and the exact trimmed fixture before pushing.
Confirm the regression fails without the fix and passes with it.

Add a new builder here (not inline in a test) when a fixture is likely to be reused, per the
project's [reusable-fixtures convention](https://github.com/robert-7/piano-sheet-music-simplifier/issues/71).

## What's covered, and why

- **Dependency pins** (`test_check_dependency_pins.py`) -- the checker that keeps the `pyright` and
  `unittests` hook environments on the same runtime pins as `requirements.txt`. Synthetic text
  covers each rule: a version mismatch in one hook, a change in `requirements.txt` only, a pin
  missing from a hook, an unlisted hook dependency, the tool-only allowance, name normalization,
  comments, quotes and CRLF, and a missing hook or empty list failing instead of passing. Cases
  on the checked-in files prove the parser really finds all seven pins in both hooks and detects
  a mutated one. They skip outside a checkout.
- **Source validation** (`test_source_validation.py`) covers part alignment, pickups,
  staff-specific meter, chord voices, compressed input limits, bounded reports
  and CLI failure paths. PDF tests supply simulated Audiveris results.
- **Source repair** (`test_source_repair.py`) runs the `repair_musicxml` command on small synthetic
  scores. It checks the original bytes, the one removable beam start, a second pass with no edits,
  each blocked ambiguity, bounded edit logs, refusal to reuse an output directory and that a
  reviewed candidate simplifies.
- **Truncated / partial model output** (`test_simplification_plan.py`) -- a model response containing
  a truncation marker (`TRUNCATED`, `[...continued`, a trailing ellipsis) is rejected before it ever
  reaches the rewriter. Regression for issue #81, where a legitimate ellipsis *inside* a JSON string
  value was misread as truncation.
- **Measure parity** (`test_simplification_plan.py`, `test_musicxml_rewriter.py`) -- a plan missing a
  source measure, or referencing one that doesn't exist, is rejected; `validate_musicxml_against_source`
  checks the written output's measure numbering matches the source per part.
- **Pickup / anacrusis measures** (`test_pickup_handling.py`) -- a pickup measure is conventionally
  numbered 0 with a notated duration shorter than its time signature's bar length. Two related bugs
  are guarded here: `_measure_duration_ql` previously reported the full bar duration for a pickup
  (ignoring `paddingLeft`), and the plan validator previously rejected measure number 0 outright,
  making it impossible to ever simplify a pickup's LH.
- **Repeat preservation** (`test_repeat_preservation.py`) -- start/end repeat barlines on both hands
  must survive an LH-only rewrite. The rewriter only ever clears `Voice`/`GeneralNote`/`Chord`
  elements from a measure, so barlines are untouched by construction; this test guards that invariant
  explicitly rather than relying on that implementation detail staying true.
- **Round-trip parseability** (`test_musicxml_roundtrip.py`) -- output written by
  `write_simplified_musicxml_from_plan` must re-parse as a `music21.stream.Score` with the same part
  count and measure numbering as the source. Complements the hard MusicXML validation added for
  issue #66, which runs during the write itself.
- **Common LH textures** (`test_generate_simplified_musicxml_using_music21.py`) -- broken-arpeggio,
  Alberti bass, and walking-bass patterns fed through the local `music21` backend's beat-window
  reduction, checking it collapses busy textures without disturbing textures that are already
  beginner-appropriate.
- **Hand detection** (`test_score_utils.py`) -- `locate_hands` picks the LH by clef, then register,
  then last-part-with-warning, and rejects anything but two parts. Regression for issue #101, where
  the local backend assumed the last staff was the LH and rewrote the melody when the bass staff was
  listed first. `test_generate_simplified_musicxml_using_music21.py`, `test_generate_analysis.py`,
  `test_simplification_report.py` and `test_musicxml_rewriter.py` each assert the same behavior for
  their consumer (reducer, analysis, report, rewriter) in both staff orders.
- **RH preservation and staged output** (`test_score_utils.py`, `test_musicxml_rewriter.py`,
  `test_generate_simplified_musicxml_using_music21.py`) -- `sounding_events` merges ties and ignores
  voice layout; `validate_musicxml_against_source` rejects a changed RH pitch, shifted onset or lost
  tie but accepts an LH-only change; the local backend stages its export, validates it against the
  original source, and a failed validation leaves a previous good output untouched. Real-validator
  cases cover a two-voice RH (`two_voice_rh_score`), OMR voice mismatches in either staff
  (`mismatched_voice_ids_score(voices_in_lh=...)`, which really raises `KeyError('2')` on export
  without `dissolve_voices`). A unison with one tied and one untied voice and per-bar positioning
  are unit tests of `sounding_events` in `test_score_utils.py`; the real-OMR fixtures below cover
  bars whose length differs between source and export.
- **Real raw OMR through both backends** (`RealOmrScoreTests`, `RealOmrRoundTripTests`) -- the
  trimmed Audiveris files above must complete, keep the RH, and (music21 backend) leave no gap in
  the LH. The plan rewriter also splits a 2.5-beat plan event into tied notes
  (`test_plan_event_with_a_complex_duration_is_written_as_tied_notes`).

## Style

Follow `test_simplification_plan.py`: plain `unittest.TestCase`, one behavior per test, real
`music21` objects rather than mocks except at the OpenAI API boundary (see
`test_generate_simplified_ai.py` for that pattern). Follow the
[score change checklist](../AGENTS.md#score-changes) when adding regression tests.
