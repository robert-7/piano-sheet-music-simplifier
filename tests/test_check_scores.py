"""Prove that the offline checks distinguish playable exports from plausible regressions."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from music21 import meter
from music21 import note

from scripts import check_scores
from src.piano_learning.utils import score_utils
from tests import fixtures


class ScoreCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def compare(self, name, changed):
        source = self.out / "source.musicxml"
        output = self.out / "changed.musicxml"
        check_scores.CASES[name]().write("musicxml", fp=str(source))
        changed.write("musicxml", fp=str(output))
        return check_scores.compare(name, source, output)

    def test_arpeggio_cli_and_old_wide_voicing(self):
        with mock.patch.dict(check_scores.CASES, {"arpeggio": fixtures.two_measure_broken_arpeggio_score}, clear=True):
            check_scores.run(self.out)
        result = json.loads((self.out / "score_metrics.json").read_text())["arpeggio"]
        self.assertEqual(result["source"]["attacks"], 32)
        self.assertEqual(result["output"]["attacks"], 8)
        self.assertEqual(result["output"]["notes"], 24)
        self.assertEqual(result["output"]["span"], {"semitones": 7, "bar": 1, "beat": 1})

        path = self.out / "scores/arpeggio/arpeggio_simplified.musicxml"
        changed = score_utils.load_score(str(path))
        chord = changed.parts[1].measure(1).notes[0]
        self.assertEqual([p.midi for p in chord.pitches], [36, 40, 43])
        chord.pitches = ["C2", "G2", "E3"]
        bad = self.compare("arpeggio", changed)
        self.assertEqual(bad["output"]["attacks"], 8)
        self.assertEqual(bad["output"]["notes"], 24)
        self.assertEqual(bad["status"], "fail")
        self.assertIn("16 semitones at bar 1, beat 1", bad["reason"])

    def test_shortened_hold_fails_even_with_rest_padding(self):
        changed = fixtures.held_bass_score()
        measure = changed.parts[1].measure(1)
        measure.notes[0].quarterLength = 1
        measure.insert(1, note.Rest())
        self.assertEqual(measure.highestTime, 4)
        bad = self.compare("hold", changed)
        self.assertEqual(bad["status"], "fail")
        self.assertRegex(bad["reason"], r"bar=1.*duration=2.*got.*duration=1")

    def test_changed_melody(self):
        changed = fixtures.walking_bass_score()
        changed.parts[0].measure(1).notes[0].transpose(1, inPlace=True)
        with self.assertRaisesRegex(ValueError, "right-hand staff.*bar 1"):
            self.compare("walking", changed)

    def test_dropped_melody_tie(self):
        changed = fixtures.wide_chord_score()
        for n in changed.parts[0].measure(1).notes:
            n.tie = None
        with self.assertRaisesRegex(ValueError, "right-hand staff.*bar 1"):
            self.compare("wide", changed)

    def test_dropped_repeat(self):
        changed = fixtures.wide_chord_score()
        for part in changed.parts:
            part.measure(1).rightBarline = None
        with self.assertRaisesRegex(ValueError, "repeats"):
            self.compare("wide", changed)

    def test_equal_length_meter_change(self):
        changed = fixtures.inherited_compound_score()
        for part in changed.parts:
            part.measure(1).timeSignature = meter.TimeSignature("3/4")
        with self.assertRaisesRegex(ValueError, "meter"):
            self.compare("compound", changed)

    def test_sustained_pitch_counts_toward_reach_but_tie_is_no_attack(self):
        treble = fixtures.wide_chord_score().parts[0]
        treble.measure(1).insert(1, note.Note("G5"))
        data = check_scores.metrics(treble)
        self.assertEqual(data["notes"], 3)
        self.assertEqual(data["span"], {"semitones": 7, "bar": 1, "beat": 2})
        self.assertEqual(data["jump"], {"semitones": 2, "bar": 1, "beat": 3})

    def test_pickup_and_inherited_compound_beats(self):
        pickup = check_scores.metrics(fixtures.pickup_measure_score().parts[1])
        self.assertEqual(pickup["span"], {"semitones": 0, "bar": 0, "beat": 4})
        compound = fixtures.inherited_compound_score().parts[1]
        compound.measure(2).notes[3].transpose(5, inPlace=True)
        self.assertEqual(check_scores.metrics(compound)["jump"], {"semitones": 5, "bar": 2, "beat": 2})

    def test_each_fixture_has_its_own_expected_left_hand(self):
        """Unchanged sources pass only where the arrangement is expected to leave them alone."""
        unchanged = {"walking", "hold", "pickup"}
        for name, build in check_scores.CASES.items():
            with self.subTest(name=name):
                result = self.compare(name, build())
                self.assertEqual(result["status"], "pass" if name in unchanged else "fail")

    def test_dropped_final_left_hand_note_fails(self):
        changed = fixtures.walking_bass_score()
        measure = changed.parts[1].measure(changed.parts[1].getElementsByClass("Measure")[-1].number)
        measure.remove(measure.notes[-1])
        bad = self.compare("walking", changed)
        self.assertEqual(bad["status"], "fail")
        self.assertIn("got None", bad["reason"])

    def test_unexpected_error_still_publishes_diagnostics(self):
        """music21 can raise KeyError or a bare Exception. Other cases must still be reported."""
        cases = {"wide": fixtures.wide_chord_score}
        with mock.patch.dict(check_scores.CASES, cases, clear=True), \
                mock.patch.object(check_scores, "_command"), \
                mock.patch.object(check_scores, "compare", side_effect=KeyError(3)), \
                self.assertRaisesRegex(ValueError, "regression"):
            check_scores.run(self.out)
        row = json.loads((self.out / "score_metrics.json").read_text())["wide"]
        self.assertEqual(row["status"], "fail")
        self.assertIn("KeyError", row["reason"])
        self.assertIn("KeyError", (self.out / "score_summary.md").read_text())

    def test_failure_still_publishes_diagnostics(self):
        cases = {"wide": fixtures.wide_chord_score}
        with mock.patch.dict(check_scores.CASES, cases, clear=True), \
                mock.patch.object(check_scores, "_command", side_effect=ValueError("failed export")), \
                self.assertRaisesRegex(ValueError, "regression"):
            check_scores.run(self.out)
        self.assertIn("failed export", (self.out / "score_summary.md").read_text())
        self.assertEqual(json.loads((self.out / "score_metrics.json").read_text())["wide"]["status"], "fail")
