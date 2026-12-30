# Debugging artifacts

Every simplification run writes a standardized set of files into its output
directory (`user/output/TIMESTAMP/`, or wherever `--out-dir` points). This page
is the map: what each file is, which debugging question it answers, and which
backend produces it. Naming and layout are owned by
[`src/piano_learning/utils/run_artifacts.py`](../src/piano_learning/utils/run_artifacts.py)
so the names stay consistent and cannot drift silently.

The CLI preserves the original input. Most artifacts use the input stem as a
prefix. Run-level files use fixed names, so use a fresh output directory per run.

Before sharing diagnostics, review and redact private score data, titles, local
paths and any credentials. Use a synthetic or otherwise shareable fixture for a
public reproduction. Share only the relevant excerpts from logs and model artifacts.

## Check the source before simplifying

Open `source_validation_report.json` after PDF recognition or direct MusicXML
analysis, simplification or plan application. The CLI checks partwise XML and
compressed MXL before normalization. The scanned PDF workflow also saves the
original Audiveris bytes as `<export filename>.raw` before metadata backfill.

* `passed` allows processing to continue. Compare pitches and rhythms with the
  printed page when recognition is uncertain.
* `error` stops automatic processing. Check the XML or archive if unreadable. For timing
  errors, compare the observed and expected end positions in quarter notes.
  In 3/4, an end of 3.5 exceeds the bar by one eighth note.
* `review` stops automatic processing for ambiguous omissions or flagged chord beams. Confirm the missing
  notes or write an explicit rest if the staff really is silent.

Standalone `convert_pdf_to_musicxml` finishes metadata backfill and returns the
export with a warning if the scan completed with findings. An aborted scan
still fails. A blocked run records `stage` and `validation.status` in the run
summary. Standalone stages have a null `simplifier`. The source report includes
up to 500 findings. Use `ruleCounts` for totals when `truncated` is true.
`validationAborted` indicates an incomplete scan. Without a declared meter
the validator skips bar-length checks and counts these bars in
`measuresWithoutMeter`. A full-bar forward on a known staff accounts for silence.

For two-part scores, `measure_sequence_mismatch` marks the first place where
the parts disagree. Compare `referenceMeasure` with `measure` at that position
before editing either part. A numbering difference alone can trigger review.
For `invalid_duration`, check the reported staff, voice and observed value.
Timing checks resume at the next measure. An `orphan_chord` needs a preceding
note in the same voice before any backup or forward movement.

The validator accepts files up to 32 MiB. For MXL, the decompressed score
also has a 32 MiB limit and the container manifest has a 64 KiB limit.
Timing values must be positive decimals of at most 32 characters.

Use the one-based `measureIndex` within the part when printed measure numbers
repeat. Correct a copy of the score and rerun with that MusicXML file. The
run summary links to the source report even when validation blocks the run.

## Review an OMR repair

Run this optional step on a MusicXML or MXL file, including the export from
`convert_pdf_to_musicxml`. Use a fresh directory for each attempt.

```bash
python main.py --out-dir user/output/review repair_musicxml user/input/Song.musicxml
```

When `generate_simplified_pdf --pdf_path` stops at source validation after
recognition, the log includes a shell-quoted repair command for the actual
export and a fresh sibling output directory. Run it from the repository root
in a POSIX shell. Review any candidate against the original PDF, resolve
remaining findings and resume with `generate_simplified_pdf --musicxml_path`
pointing to the reviewed score in a new output directory. Validation still
blocks simplification until that score passes.

With Docker, use the MusicXML or MXL path from the suggestion as `INPUT`
and its fresh directory as `OUT`. For example, if recognition exported
`Song.mxl`, run the following from the repository root.

```bash
make fix-score INPUT=user/output/scan/Song.mxl OUT=user/output/review
```

This stops after repair. After the checks below, resume the PDF workflow
with `make pdf INPUT=user/output/review/Song_candidate.musicxml` only if
you approve the candidate.

1. Open `run_summary.json` and follow the links to the original
   `source_validation_report.json`, `source_repair.json` and
   `candidate_validation_report.json`. Its `repair` block counts the edits and
   all unresolved findings, even when the log shows only the first 500 details.
   It also gives the original report's status. An aborted source scan leaves no candidate.
1. Compare `Song_candidate.musicxml` with the page. Each beam edit records the part,
   printed measure label, one-based measure and note positions, staff, voice,
   beam level, before and after values and reason. A null after value means the
   secondary beam element was removed. The original stays byte-for-byte intact.
   The candidate is plain UTF-8 XML. Serialization can change whitespace, namespace
   prefixes and the XML declaration, and omits the document type and archive extras.
1. Check each `unresolved` question against the page. A nonzero exit blocks
   simplification. Correct a copy in a notation editor and rerun in a fresh
   directory. If diagnostics are truncated, repeat after resolving the first
   batch. Never infer silence from an empty staff.
1. Approve a passing candidate by explicitly selecting it in a separate run.
   The normal validation gate checks the score again. To discard it, remove
   the review directory and keep your original.

```bash
python main.py generate_simplified_musicxml user/output/review/Song_candidate.musicxml
```

Ordinary validation flags `duplicate_beam_start` without editing the input.
Repair removes a repeated `begin` only on a contiguous pitched chord member
with matching voice, staff, duration and beam level. The chord marker supplies
the shared onset. An omitted beam number means level 1. Conflicts, extra beam
attributes, grace-note ambiguity and incomplete evidence produce
`uncertain_chord_beam`. Check these manually. The default repair preserves
all pitches, durations and rests.

### PDF-assisted repair

When only overfull bars or missing staves remain, supply the matching
original PDF in a fresh run. Use either command below. **This sends the
entire PDF, findings and affected staff events to OpenAI and may incur
charges.** Use a PDF you can share, set `OPENAI_API_KEY` and choose an
`OPENAI_MODEL` that supports PDF input and structured responses.

```shell
make fix-score INPUT=user/input/Song.xml OUT=user/output/assisted ARGS="--ai-pdf user/input/Song.pdf"
python main.py --out-dir user/output/assisted repair_musicxml user/input/Song.xml --ai-pdf user/input/Song.pdf
```

The local beam pass runs first. A clean candidate needs no key or request.
For supported findings the command makes one request with SDK retries
disabled. A proposal must cover every requested staff exactly once. This
includes a partial accompaniment in a flagged bar when gaps hid lost notes.
A complete companion staff stays intact. Local code rebuilds the measure
cursor and checks the whole staged score before replacing the local candidate.

* Use a PDF up to 10 MiB and at most 12 affected bars in a single unnamespaced
  two-staff part. Use regular measures with integer divisions and a shared meter.
  A bar with timed sixteenth notes needs `divisions` of at least 4. Audiveris often
  exports `divisions` of 2, so such a proposal is rejected. Repair that bar by hand.
* Each replacement has one sequential voice. Notes, chords, rests, single
  augmentation dots and sixteenth grace notes are supported. Review ties,
  tuplets, lyrics, mid-bar markings and fully silent replacements manually.
* Inspect `repair.ai` in `run_summary.json` and the `ai_staff_repair` entries in
  `source_repair.json`. They show the outcome, staff, before and after events
  and the model's evidence. `ai.status` is `applied`, `rejected` or `skipped`.
  A `reason` explains a rejection or skip. `requested` says whether the PDF was
  sent. A rejection records the exception class and any HTTP status, never the
  provider's message. On rejection the local candidate and questions
  remain available. The command exits nonzero when findings remain.
* An applied repair sets `requiresHumanReview` and logs a warning that names each
  changed measure index and staff. Compare every changed staff with the page
  before simplifying. A passing rhythm check cannot confirm the pitches.
  Replacement staves can lose engraving details such as beams and slurs. Grace
  notes are written at cue size. A missed ornament in a bar without findings
  stays outside this repair.

## The artifact map

`<stem>` is the input file's base name (`Kakariko_Village` for
`Kakariko_Village.musicxml`).

| Category | File | What it answers | Backend |
| --- | --- | --- | --- |
| Repair | `<stem>_candidate.musicxml` | Separate score for inspection | repair_musicxml |
| Repair | `source_repair.json` | Edits and unresolved questions | repair_musicxml |
| Repair | `candidate_validation_report.json` | Findings on the written candidate | repair_musicxml |
| Source | `source_validation_report.json` | Timing, staff and part findings before simplification | both |
| Source | `<export filename>.raw` | Audiveris output before metadata backfill | PDF input |
| Prompt inputs | `<stem>_prompt_system.txt` | The system instructions sent to the model | openai |
| Prompt inputs | `<stem>_prompt_user.txt` | The full user prompt (schema + compact analysis) sent to the model | openai |
| Prompt inputs | `<stem>_prompt_compact_analysis.json` | The compact analysis the model was asked to plan from | openai |
| Prompt inputs | `<stem>_prompt_plan_schema.json` | The plan JSON schema the output must validate against | openai |
| Model output | `<stem>_model_output_raw.txt` | Exactly what the model returned, before any parsing | openai |
| Model output | `<stem>_model_reasoning.txt` | The model's reasoning summary, when available | openai |
| Validation | `<stem>_validation_report.json` | Whether the plan passed validation, and the error if not | openai |
| Structured plan | `<stem>_simplification_plan.json` | The extracted, validated LH plan that drove the rewrite | openai |
| Final output | `<stem>_analysis.json` | The harmony analysis of the source score | both\* |
| Final output | `<stem>_simplified.musicxml` | The simplified score that was actually written | both |
| Final output | `<stem>_simplification_report.json` | How much the LH actually changed (issue #47) | both |
| Comparison | `runs_comparison.json` | Per-measure `planTexture` differences (`divergentMeasures`) plus pct changed and LH note delta for two runs. Empty `divergentMeasures` does not show the exports match | compare_runs |
| Run-level | `run_summary.json` | One-glance index of the whole run (see below) | both |
| Run-level | `piano_learning.log` | Full run log, including which backend ran | both |

\* `<stem>_analysis.json` is written by the `generate_analysis_of_musicxml`
sub-command / end-to-end flow, not by the simplifier backends themselves.

The model output and reasoning are written **before** the plan is validated, so a
run that fails extraction or validation still leaves the raw response and a
`validation_report.json` explaining why it failed.

Load-bearing names -- `<stem>_analysis.json`, `<stem>_simplified.musicxml`, and
`<stem>_simplification_report.json` -- are consumed by `run_e2e.sh`, the
`compare_runs` sub-command and `scripts/smoke_pdf.py`, which also reads the keys
`outcome`, `simplifier`, `mode` and `input.path` of `run_summary.json`. They are
pinned in `run_artifacts.ARTIFACT_SPECS` and guarded by
`tests/test_run_artifacts.py`; renaming them breaks those consumers.

## Answering common questions

* **What was sent to the model?** `_prompt_system.txt`, `_prompt_user.txt`,
  `_prompt_compact_analysis.json`, `_prompt_plan_schema.json`.
* **What did the model return?** `_model_output_raw.txt` (and
  `_model_reasoning.txt`).
* **What failed validation?** `_validation_report.json` (`status: failed` with the
  error), alongside the raw output that produced it.
* **What was finally written?** `_simplified.musicxml`, summarized by
  `_simplification_report.json`.
* **What did this run do overall?** `run_summary.json`.

## `run_summary.json`

Read `outcome` for the result of the requested command. The `request` field
records the local reduction window or OpenAI request settings. When source
validation blocks either backend, `validation` summarizes the source findings.
For an OpenAI plan, it records the plan checks instead.

A PDF job removes the previous `run_summary.json` before it starts. It writes
the new summary after rendering or when a stage fails. The command exits nonzero
on failure and logs the original path, failed `stage` and traceback in
`piano_learning.log`. After recognition, `input.path` points to the score used
by the simplifier and `pdfPath` records the original PDF.

* The OpenAI plan report and `validation` in the summary agree. `planShape`
  covers extraction, structure and measure membership. `sourceTiming` checks
  event coverage against each source bar. A short bar gives `stage` of
  `source_timing`, with shape passed, timing failed and no new validated plan.
* `export` covers writing, checking and publishing the simplified MusicXML.
  A plan can pass even if the exported score fails verification.
* `render` covers producing the PDF. MuseScore renders in a fresh directory.
  The pipeline checks that the new PDF parses and has at least one page before
  replacing the destination. If rendering fails, any previous PDF and the
  validated MusicXML remain available. Check `render` before using an existing PDF.
* These checks use `passed`, `failed` or `not_run`. A MusicXML-only job leaves
  `render` as `not_run`. A source rejection keeps its own findings and
  `validation.status` as described above, and does not carry `pdfPath`.

```json
{
  "schemaVersion": 1,
  "input": {"source": "musicxml", "path": "user/input/Song.musicxml", "stem": "Song"},
  "simplifier": "openai",
  "mode": "responses_background",
  "model": "gpt-5.5",
  "request": {"timeoutSeconds": 900, "maxOutputTokens": 24000, "reasoningEffort": "medium", "reasoningSummary": "detailed"},
  "outcome": "success",
  "error": null,
  "reportHighlights": {"measuresTotal": 20, "measuresChanged": 12, "pctChanged": 60.0, "lhNoteDelta": -40, "unmodifiedFlag": false, "lhPartIndex": 1, "handDetection": "clef"},
  "validation": {"status": "passed", "error": null, "planShape": "passed", "sourceTiming": "passed"},
  "export": "passed",
  "render": "passed",
  "artifacts": [
    {"role": "prompt_system", "file": "Song_prompt_system.txt", "exists": true}
  ]
}
```

* `mode` is `responses_background` or `agent` (OpenAI), `manual` (prompt rendering
  only), or `local` (music21).
* `outcome` is `success` or `failed`. On failure, `error` carries the message and
  `stage` identifies the failed step.
* `artifacts` describes files present on disk. In a reused directory, an earlier
  good export can still exist after a failure. Check `export` for this run.

## Reserved: targeted repair (#70)

The targeted-repair flow is not implemented yet. When it lands, per-attempt plans
use the reserved name `<stem>_repair_attempt_NN.json` (see
`run_artifacts.repair_attempt_filename`) so they slot into this same flat layout
without another rename.
