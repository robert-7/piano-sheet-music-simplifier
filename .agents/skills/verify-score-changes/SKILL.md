---
name: verify-score-changes
description: Use when a piano simplifier change can affect MusicXML or PDF output, musical preservation, or playability.
---

# Verify score changes

State the expected change and the bars that should stay unchanged. Pick a
shareable [fixture](../../../docs/TESTING.md#shared-fixtures-testsfixturespy)
that exercises the issue. Include an easy control such as `walking_bass_score`
and repeat the comparison with it.
For PDF recognition or rendering also follow the PDF smoke test in that guide.

## Compare local exports

Use separate base and candidate checkouts with their dependencies installed.
From the candidate root set `base` to the absolute path of the base checkout.
This example uses the default music21 backend and one identical input.

```bash
work=$(mktemp -d)
PYTHONPATH=tests .venv/bin/python - "$work/input.musicxml" <<'PY'
import sys
from fixtures import two_measure_broken_arpeggio_score
two_measure_broken_arpeggio_score().write("musicxml", fp=sys.argv[1])
PY
(cd "${base:?Set base to the base checkout}" && .venv/bin/python main.py \
  --out-dir "$work/before" generate_simplified_musicxml "$work/input.musicxml")
.venv/bin/python main.py --out-dir "$work/after" \
  generate_simplified_musicxml "$work/input.musicxml"
.venv/bin/python main.py --out-dir "$work/diff" \
  compare_runs "$work/before" "$work/after"
```

Run the commands in order and stop at the first nonzero exit. In the failing
run directory read `run_summary.json` (`outcome`, `stage`),
`source_validation_report.json` and `piano_learning.log`, as described in the
[debugging guide](../../../docs/DEBUGGING.md). A music21 run can publish its
export and still lack `*_simplification_report.json`, and `compare_runs` then
fails with `FileNotFoundError`. Record that gap and compare the exports
directly. For AI plan changes, replay the same validated plan where possible
and record backend differences.

## Inspect the music

1. Use `runs_comparison.json` to locate texture changes. It diffs only each
   measure's plan texture, so an empty `divergentMeasures` does not show that
   the exports match. Check both exports against the input using the
   [score constraints](../../../AGENTS.md#score-changes). This command raises
   if a right-hand pitch, onset, duration or tie changed:

   ```bash
   for out in before after; do
     .venv/bin/python -c 'import sys; from src.piano_learning.utils.musicxml_rewriter import validate_musicxml_against_source as v; v(*sys.argv[1:])' \
       "$work/input.musicxml" "$work/$out/input_simplified.musicxml"
   done
   ```

   Check meter, repeats and measure boundaries by hand, measure by measure,
   even if the reports agree.
2. In affected bars inspect simultaneous left-hand spans and jumps between
   attacks in semitones, rests, bass motion and harmony. Check adjacent
   bars and confirm the easy control stays playable. Fewer notes alone
   cannot establish that a passage is easier.
3. Report revisions, fixture, command, backend and expected versus observed
   results by measure. Separate measured differences from questions for a
   pianist. Keep private scores, credentials and model logs out of the PR.

For example, with `two_measure_broken_arpeggio_score` the current reducer
turns 32 separate attacks into eight C2-G2-E3 chords, a 16-semitone stretch
(figures may change as the reducer evolves). Flag that tradeoff for a pianist
even when the report shows a lower note count.
