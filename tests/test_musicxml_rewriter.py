import tempfile
import unittest
from pathlib import Path

from music21 import chord
from music21 import clef
from music21 import note
from music21 import stream

from src.piano_learning.utils import musicxml_rewriter
from src.piano_learning.utils import simplification_plan
from tests import fixtures


class LeftHandPartSelectionTests(unittest.TestCase):
    def test_raises_when_score_has_a_single_combined_part(self):
        score = stream.Score()
        combined = stream.Part()
        combined.append(stream.Measure(number=1))
        score.append(combined)

        with self.assertRaises(ValueError):
            musicxml_rewriter._left_hand_part(score)

    def test_raises_when_score_has_more_than_two_parts(self):
        score = stream.Score()
        for _ in range(3):
            part = stream.Part()
            part.append(stream.Measure(number=1))
            score.append(part)

        with self.assertRaises(ValueError):
            musicxml_rewriter._left_hand_part(score)

    def test_selects_bass_clef_part_when_staff_order_is_reversed(self):
        score = stream.Score()
        lh_first = stream.Part()
        lh_measure = stream.Measure(number=1)
        lh_measure.clef = clef.BassClef()
        lh_measure.insert(0, note.Note("C3"))
        lh_first.append(lh_measure)

        rh_second = stream.Part()
        rh_measure = stream.Measure(number=1)
        rh_measure.clef = clef.TrebleClef()
        rh_measure.insert(0, note.Note("C5"))
        rh_second.append(rh_measure)

        score.append(lh_first)
        score.append(rh_second)

        selected = musicxml_rewriter._left_hand_part(score)

        self.assertIs(selected, lh_first)

    def test_clefless_two_part_score_uses_register_not_order(self):
        low_first = stream.Part()
        low_measure = stream.Measure(number=1)
        low_measure.insert(0, note.Note("C2"))
        low_first.append(low_measure)
        high_second = stream.Part()
        high_measure = stream.Measure(number=1)
        high_measure.insert(0, note.Note("C5"))
        high_second.append(high_measure)
        score = stream.Score()
        score.append(low_first)
        score.append(high_second)

        self.assertIs(musicxml_rewriter._left_hand_part(score), low_first)


class ValidateRightHandTests(unittest.TestCase):
    def _validate(self, bass_first: bool, mutate=None) -> None:
        source = fixtures.reversible_staff_score(bass_first)
        output = fixtures.reversible_staff_score(bass_first)
        if mutate is not None:
            mutate(output.parts[1 if bass_first else 0])
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "source.musicxml"
            output_path = Path(tmp) / "output.musicxml"
            source.write("musicxml", fp=str(source_path))
            output.write("musicxml", fp=str(output_path))
            musicxml_rewriter.validate_musicxml_against_source(source_path, output_path)

    def test_accepts_an_unchanged_rh_in_both_staff_orders(self):
        for bass_first in (False, True):
            with self.subTest(bass_first=bass_first):
                self._validate(bass_first)

    def test_rejects_a_changed_rh_pitch(self):
        def change_pitch(rh):
            rh.flatten().notes[-1].pitch.nameWithOctave = "E5"

        for bass_first in (False, True):
            with self.subTest(bass_first=bass_first):
                with self.assertRaisesRegex(ValueError, "right-hand staff.*bar 2"):
                    self._validate(bass_first, change_pitch)

    def test_rejection_message_names_notes_and_beats_not_midi_numbers(self):
        def change_pitch(rh):
            rh.flatten().notes[-1].pitch.nameWithOctave = "E5"

        with self.assertRaises(ValueError) as raised:
            self._validate(False, change_pitch)

        message = str(raised.exception)
        self.assertIn("E5", message)
        self.assertRegex(message, r"beat \d")
        self.assertNotRegex(message, r"\(\d+, [\d.]+, [\d.]+, \d+\)")

    def test_rejects_a_pure_onset_shift_that_keeps_pitch_and_duration(self):
        # Room in the bar (a quarter rest after each note) so a note can move later without
        # changing its length or leaving the bar: only its onset differs.
        def score(second_onset: float) -> stream.Score:
            built = stream.Score()
            treble = stream.Part()
            bar = stream.Measure(number=1)
            bar.insert(0, clef.TrebleClef())
            bar.insert(0, note.Note("C5", quarterLength=1.0))
            bar.insert(second_onset, note.Note("D5", quarterLength=1.0))
            treble.append(bar)
            bass = stream.Part()
            low = stream.Measure(number=1)
            low.insert(0, clef.BassClef())
            low.insert(0, note.Note("C3", quarterLength=4.0))
            bass.append(low)
            built.append(treble)
            built.append(bass)
            return built

        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "source.musicxml"
            output_path = Path(tmp) / "output.musicxml"
            score(2.0).write("musicxml", fp=str(source_path))
            score(3.0).write("musicxml", fp=str(output_path))

            with self.assertRaisesRegex(ValueError, "right-hand staff.*D5 at beat 3"):
                musicxml_rewriter.validate_musicxml_against_source(source_path, output_path)

    def test_rejects_a_lost_tie(self):
        def drop_ties(rh):
            for n in rh.flatten().notes:
                n.tie = None

        with self.assertRaisesRegex(ValueError, "right-hand staff"):
            self._validate(True, drop_ties)

    def test_rewritten_lh_in_a_higher_register_does_not_flip_the_rh(self):
        # No clefs, so hands are found by register. If a rewritten LH ends up above the RH, locating
        # the hands again on the output would call the LH the RH and compare unlike staves.
        def score(lh_pitches):
            built = stream.Score()
            for pitches in (["C5", "E5", "G5", "C6"], lh_pitches):
                part = stream.Part()
                bar = stream.Measure(number=1)
                for beat, name in enumerate(pitches):
                    bar.insert(float(beat), note.Note(name, quarterLength=1.0))
                part.append(bar)
                built.append(part)
            return built

        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "source.musicxml"
            output_path = Path(tmp) / "output.musicxml"
            score(["C3", "E3", "G3", "C4"]).write("musicxml", fp=str(source_path))
            score(["C7", "E7", "G7", "C8"]).write("musicxml", fp=str(output_path))

            musicxml_rewriter.validate_musicxml_against_source(source_path, output_path)

    def test_changed_lh_alone_is_accepted(self):
        def thin_bass(score):
            bass = score.parts[1]
            first_measure = bass.getElementsByClass("Measure").first()
            for n in list(first_measure.notes)[1:]:
                first_measure.remove(n)

        source = fixtures.reversible_staff_score(False)
        output = fixtures.reversible_staff_score(False)
        thin_bass(output)
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / "source.musicxml"
            output_path = Path(tmp) / "output.musicxml"
            source.write("musicxml", fp=str(source_path))
            output.write("musicxml", fp=str(output_path))

            musicxml_rewriter.validate_musicxml_against_source(source_path, output_path)


class MusicXmlRewriterTests(unittest.TestCase):
    def test_apply_plan_rewrites_only_last_part(self):
        score = stream.Score()
        rh = stream.Part()
        lh = stream.Part()

        rh_measure = stream.Measure(number=1)
        rh_measure.insert(0, note.Note("C4"))
        rh.append(rh_measure)

        lh_measure = stream.Measure(number=1)
        lh_voice = stream.Voice(id="5")
        lh_voice.insert(0, note.Note("C4"))
        lh_measure.insert(0, lh_voice)
        lh.append(lh_measure)

        score.append(rh)
        score.append(lh)

        plan = simplification_plan.validate_plan(
            {
                "schemaVersion": simplification_plan.PLAN_SCHEMA_VERSION,
                "scope": simplification_plan.PLAN_SCOPE,
                "measures": [
                    {
                        "number": 1,
                        "texture": "block",
                        "events": [
                            {"offset": 0.0, "duration": 1.0, "pitches": ["C3", "G3"]},
                        ],
                    }
                ],
            },
            source_measure_numbers=[1],
        )

        musicxml_rewriter.apply_plan_to_score(score, plan)

        rh_notes = list(score.parts[0].recurse().getElementsByClass(note.Note))
        lh_notes = list(score.parts[1].recurse().getElementsByClass(note.Note))
        lh_chords = list(score.parts[1].recurse().getElementsByClass(chord.Chord))
        self.assertEqual([n.nameWithOctave for n in rh_notes], ["C4"])
        self.assertEqual([n.nameWithOctave for n in lh_notes], [])
        self.assertEqual([[p.nameWithOctave for p in c.pitches] for c in lh_chords], [["C3", "G3"]])


if __name__ == "__main__":
    unittest.main()
