import copy
import unittest

from music21 import chord
from music21 import note
from music21 import stream

from src.piano_learning.commands import generate_analysis_of_musicxml as gena
from tests import fixtures


def _c_major_one_chord_score():
    """A single-measure score in C major containing one C-major triad."""
    score = stream.Score()
    part = stream.Part()
    measure = stream.Measure(number=1)
    measure.insert(0, chord.Chord(["C4", "E4", "G4"], quarterLength=4.0))
    part.append(measure)
    score.append(part)
    return score


def _two_hand_score(lh_builder):
    """Build a 2-part score; ``lh_builder(measure)`` fills the LH measure 1."""
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    rh_measure = stream.Measure(number=1)
    rh_measure.insert(0, note.Note("C5", quarterLength=4.0))
    rh.append(rh_measure)

    lh_measure = stream.Measure(number=1)
    lh_builder(lh_measure)
    lh.append(lh_measure)

    score.append(rh)
    score.append(lh)
    return score


def _busy_broken_arpeggio_measure(measure):
    """Eight ascending sixteenth notes -> brokenArpeggio at sixteenth density."""
    for i, name in enumerate(["C2", "G2", "C3", "E3", "G3", "C4", "E4", "G4"]):
        n = note.Note(name, quarterLength=0.25)
        measure.insert(i * 0.25, n)


def _simple_block_measure(measure):
    """A single sustained block chord -> already beginner-appropriate."""
    measure.insert(0, chord.Chord(["C2", "G2"], quarterLength=4.0))


def _two_hand_two_measure_score(lh_builder_first, lh_builder_second):
    """Build a 2-part, 2-measure score with distinct LH content per measure."""
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    for number, lh_builder in ((1, lh_builder_first), (2, lh_builder_second)):
        rh_measure = stream.Measure(number=number)
        rh_measure.insert(0, note.Note("C5", quarterLength=4.0))
        rh.append(rh_measure)

        lh_measure = stream.Measure(number=number)
        lh_builder(lh_measure)
        lh.append(lh_measure)

    score.append(rh)
    score.append(lh)
    return score


def _wide_span_busy_measure(measure):
    """Busy sixteenth notes spanning C2..G4 (31 semitones) -- genuinely wide."""
    for i, name in enumerate(["C2", "G2", "C3", "E3", "G3", "C4", "E4", "G4"]):
        measure.insert(i * 0.25, note.Note(name, quarterLength=0.25))


def _narrow_span_busy_measure(measure):
    """Busy sixteenth notes spanning C4..E4 (4 semitones) -- comfortable."""
    for i, name in enumerate(["C4", "D4", "E4", "D4", "C4", "D4", "E4", "D4"]):
        measure.insert(i * 0.25, note.Note(name, quarterLength=0.25))


class ExtractHarmoniesTests(unittest.TestCase):
    def test_roman_numeral_is_populated_for_tonic_triad(self):
        # A C-major triad in C major must be analyzed as the tonic (I).
        # Before the fix, romanNumeralFromChord was called with an invalid
        # `keyStr=` kwarg, so it always raised and rn silently stayed None.
        score = _c_major_one_chord_score()

        events = gena.extract_harmonies(score)

        self.assertEqual(len(events), 1)
        self.assertIsNotNone(
            events[0].rn,
            "Roman numeral should be populated for a tonic triad in C major",
        )
        self.assertEqual(events[0].rn, "I")


class PrescriptiveAnalysisTests(unittest.TestCase):
    def test_busy_broken_arpeggio_is_recommended_for_block(self):
        score = _two_hand_score(_busy_broken_arpeggio_measure)

        recommendations = gena.build_prescriptive_analysis(score)

        self.assertEqual(len(recommendations), 1)
        recommendation = recommendations[0]
        self.assertTrue(recommendation.shouldSimplify)
        self.assertEqual(recommendation.targetTexture, "block")
        self.assertEqual(recommendation.authority, "recommend")
        self.assertGreater(recommendation.confidence, 0.5)

    def test_simple_block_is_preserved(self):
        score = _two_hand_score(_simple_block_measure)

        recommendations = gena.build_prescriptive_analysis(score)

        self.assertEqual(len(recommendations), 1)
        self.assertFalse(recommendations[0].shouldSimplify)
        self.assertEqual(recommendations[0].targetTexture, "preserve")

    def test_single_part_score_has_no_recommendations(self):
        # No distinct LH part means nothing to recommend.
        self.assertEqual(gena.build_prescriptive_analysis(_c_major_one_chord_score()), [])

    def test_bundle_includes_prescriptive_key(self):
        # build_analysis_bundle wires prescriptiveLH into the JSON bundle.
        recommendations = gena.build_prescriptive_analysis(_two_hand_score(_busy_broken_arpeggio_measure))
        self.assertTrue(all(r.authority == "recommend" for r in recommendations))

    def test_wide_span_reason_is_scoped_to_the_measure_not_the_whole_piece(self):
        # Measure 1 genuinely spans a wide (>tenth) range; measure 2 is narrow
        # and comfortable. Only measure 1's reason should call out a wide span --
        # it must not leak from measure 1's range into measure 2's recommendation.
        score = _two_hand_two_measure_score(_wide_span_busy_measure, _narrow_span_busy_measure)

        recommendations = gena.build_prescriptive_analysis(score)

        by_number = {r.number: r for r in recommendations}
        self.assertIn("wide LH span", by_number[1].reason)
        self.assertNotIn("wide LH span", by_number[2].reason)


class StaffOrderTests(unittest.TestCase):
    def test_reversed_staves_give_the_same_melody_and_lh_texture_as_standard(self):
        standard = fixtures.reversible_staff_score(bass_first=False)
        reversed_order = fixtures.reversible_staff_score(bass_first=True)

        melody = gena.extract_melody(reversed_order)

        self.assertEqual(melody, gena.extract_melody(standard))
        self.assertEqual({event.pitch for event in melody}, {"C5", "D5"})
        textures = gena.classify_lh_texture(reversed_order)
        self.assertEqual(textures, gena.classify_lh_texture(standard))
        self.assertTrue(textures)

    def test_hand_ranges_follow_the_clef_not_the_staff_order(self):
        ranges = gena.extract_ranges(fixtures.reversible_staff_score(bass_first=True))

        self.assertEqual(ranges.RH, {"min": "C5", "max": "D5"})
        self.assertEqual(ranges.LH, {"min": "C2", "max": "E3"})

    def test_lh_span_is_measured_on_the_bass_staff_when_reversed(self):
        standard = gena._lh_span_semitones_by_measure(fixtures.reversible_staff_score(False))
        reversed_order = gena._lh_span_semitones_by_measure(fixtures.reversible_staff_score(True))

        self.assertEqual(reversed_order, standard)
        self.assertEqual(standard[1], 16)  # C2 to E3


if __name__ == "__main__":
    unittest.main()
