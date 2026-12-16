# Testing

The suite uses `unittest`. See [local checks](../AGENTS.md#local-checks) for setup. This
page covers what's in [`tests/`](../tests/) and why, so regressions in LH simplification stay
caught instead of relying on manual inspection.

## Running the tests

```bash
# Full suite
.venv/bin/python -m unittest discover -s tests -v

# One module / class / method
.venv/bin/python -m unittest tests.test_simplification_plan.SimplificationPlanTests.test_validate_plan_rejects_missing_measure

# Check files changed for the PR
.venv/bin/python scripts/check_pr.py

# Everything pre-commit enforces (lint + pyright + tests)
.venv/bin/pre-commit run --all-files
```

A failure means one of: the plan validator rejected (or wrongly accepted) something, the rewriter
changed RH content or measure structure it shouldn't have, or a report/artifact calculation drifted.
Read the assertion message first -- most tests assert on the specific invariant they exist to guard,
named in the test itself.

## Shared fixtures ([`tests/fixtures.py`](../tests/fixtures.py))

Score builders used across multiple test modules, so a new regression test doesn't need to hand-roll
a `music21.stream.Score`:

| Builder | Shape | Exercises |
| --- | --- | --- |
| `two_measure_broken_arpeggio_score` | 2 measures, busy 16th-note LH arpeggio | Beat-window reduction collapsing a dense texture |
| `alberti_bass_score` | 2 measures, classic low-high-mid-high LH | Reduction leaving an already-beat-aligned texture intact |
| `walking_bass_score` | 2 measures, single-note-per-beat LH line | Reduction being a no-op on an already-simple texture |
| `pickup_measure_score` | 1-beat pickup (measure 0) + one full 4/4 measure | Anacrusis measure-duration and plan handling |
| `score_with_repeat_barlines` | 2 measures, repeat-start on m1 / repeat-end on m2 | Repeat barlines surviving an LH-only rewrite |
| `two_voice_rh_score` | 1 measure, two simultaneous RH voices over a busy bass | RH voices being left alone (flattening them scrambles the melody) |
| `reversible_staff_score(bass_first)` | 2 measures, explicit clefs, tied treble melody + busy 16th-note bass; staff order swappable | Hand detection by clef/register, RH preservation and LH-only rewriting in both staff orders |

### Real OMR fixtures ([`tests/data/`](../tests/data))

`tests/data` holds small trimmed slices of real Audiveris files
(each opens with a comment naming its source bars and the pathology). They are listed in
`fixtures.REAL_OMR_FIXTURES`, and the local export regression runs on all four.
Source validation blocks `omr_bar_overshoot` and `omr_overfull_bar` at the public command.
Tests exercise the export layer separately on those inputs. The other two fixtures
lack a time signature, so bar-length checks cannot determine their meter.

| File | Pathology |
| --- | --- |
| `omr_voice_overshoot` | A voice overshoots the barline and the next bar lacks its id: music21 export raises `KeyError('2')` |
| `omr_bar_overshoot` | A note ends past the 3/4 barline: export clips it and spills the rest into the next bar |
| `omr_overfull_bar` | A bar holds more beats than its time signature: export moves later notes |
| `omr_overshooting_last_bar` | The last bar overshoots: export invents a bar the source lacks |

To add one, trim a failing score to the fewest bars that still reproduce it and confirm it fails
without the fix. A new regression that only passes on synthetic scores is not covered.

Add a new builder here (not inline in a test) when a fixture is likely to be reused, per the
project's [reusable-fixtures convention](https://github.com/robert-7/piano-sheet-music-simplifier/issues/71).

## What's covered, and why

- **Source validation** (`test_source_validation.py`) covers part alignment, pickups,
  staff-specific meter, chord voices, compressed input limits, bounded reports
  and CLI failure paths. PDF tests supply simulated Audiveris results.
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
