import logging
import unittest

from music21 import chord
from music21 import clef
from music21 import note
from music21 import stream
from music21 import tie

from src.piano_learning.utils import score_utils
from tests import fixtures


def _part(pitches: list[str], staff_clef: clef.Clef | None = None) -> stream.Part:
    part = stream.Part()
    measure = stream.Measure(number=1)
    if staff_clef is not None:
        measure.insert(0, staff_clef)
    for offset, name in enumerate(pitches):
        measure.insert(float(offset), note.Note(name, quarterLength=1.0))
    part.append(measure)
    return part


def _score(*parts: stream.Part) -> stream.Score:
    score = stream.Score()
    for part in parts:
        score.append(part)
    return score


class LocateHandsTests(unittest.TestCase):
    def test_standard_order_returns_treble_then_bass(self):
        self.assertEqual(score_utils.locate_hands(fixtures.reversible_staff_score(False)), (0, 1))

    def test_reversed_order_returns_bass_as_lh(self):
        self.assertEqual(score_utils.locate_hands(fixtures.reversible_staff_score(True)), (1, 0))

    def test_split_hands_returns_the_matching_parts(self):
        score = fixtures.reversible_staff_score(True)

        rh, lh = score_utils.split_hands(score)

        self.assertIs(rh, score.parts[1])
        self.assertIs(lh, score.parts[0])

    def test_one_and_three_parts_raise_before_anything_else(self):
        one = _score(_part(["C4"]))
        three = _score(_part(["C5"]), _part(["C4"]), _part(["C3"]))

        for score in (one, three):
            with self.assertRaisesRegex(ValueError, "exactly 2 parts"):
                score_utils.locate_hands(score)

    def test_clef_decides_even_when_register_disagrees(self):
        # A bass-clef staff written high (and a treble staff written low) is still the LH by clef;
        # register must only be consulted when the clefs cannot decide.
        high_bass_clef = _part(["C5", "E5"], clef.BassClef())
        low_treble_clef = _part(["C3", "E3"], clef.TrebleClef())

        hands = score_utils.detect_hands(_score(high_bass_clef, low_treble_clef))

        self.assertEqual((hands.lh_index, hands.method), (0, "clef"))

    def test_treble_clef_lh_is_found_by_register(self):
        accompaniment = _part(["C3", "E3"], clef.TrebleClef())
        melody = _part(["C5", "E5"], clef.TrebleClef())

        self.assertEqual(score_utils.locate_hands(_score(accompaniment, melody)), (1, 0))

    def test_clefless_parts_use_register(self):
        low = _part(["C2", "G2"])
        high = _part(["C5", "G5"])

        self.assertEqual(score_utils.locate_hands(_score(low, high)), (1, 0))

    def test_detection_names_how_each_hand_was_found(self):
        cases = {
            "clef": fixtures.reversible_staff_score(True),
            "register": _score(_part(["C2", "G2"]), _part(["C5", "G5"])),
            "order": _score(_part(["C4", "E4"]), _part(["C4", "E4"])),
        }
        for method, score in cases.items():
            with self.subTest(method=method):
                self.assertEqual(score_utils.detect_hands(score).method, method)

    def test_detecting_hands_does_not_log(self):
        # Several stages locate the hands on the same score; only log_hands reports it, once per run.
        score = _score(_part(["C4", "E4"]), _part(["C4", "E4"]))

        with self.assertNoLogs(score_utils.logger, level=logging.DEBUG):
            for _ in range(3):
                score_utils.locate_hands(score)
                score_utils.detect_hands(score)

    def test_equal_register_falls_back_to_last_part(self):
        hands = score_utils.detect_hands(_score(_part(["C4", "E4"]), _part(["C4", "E4"])))

        self.assertEqual((hands.rh_index, hands.lh_index), (0, 1))

    def test_empty_staff_falls_back_to_last_part(self):
        empty = stream.Part()
        empty.append(stream.Measure(number=1))

        hands = score_utils.detect_hands(_score(_part(["C5"]), empty))

        self.assertEqual((hands.rh_index, hands.lh_index, hands.method), (0, 1, "order"))

    def test_log_hands_warns_with_the_numbers_and_a_remedy_when_it_guessed(self):
        hands = score_utils.detect_hands(_score(_part(["C4", "E4"]), _part(["C4", "E4"])))

        with self.assertLogs(score_utils.logger, level=logging.WARNING) as logs:
            score_utils.log_hands(hands)

        self.assertEqual(len(logs.output), 1)
        message = logs.output[0]
        self.assertIn("part 2", message)
        self.assertRegex(message, r"semitones")
        self.assertRegex(message, r"clef")

    def test_log_hands_records_a_confident_decision_at_info(self):
        hands = score_utils.detect_hands(fixtures.reversible_staff_score(True))

        with self.assertLogs(score_utils.logger, level=logging.INFO) as logs:
            score_utils.log_hands(hands)

        self.assertEqual([record.levelno for record in logs.records], [logging.INFO])
        self.assertIn("clef", logs.output[0])
        self.assertIn("part 1", logs.output[0])


class SoundingEventsTests(unittest.TestCase):
    def test_tied_notes_merge_into_one_event_and_chords_expand(self):
        part = stream.Part()
        first = stream.Measure(number=1)
        held = note.Note("C5", quarterLength=4.0)
        held.tie = tie.Tie("start")
        first.insert(0, held)
        part.append(first)
        second = stream.Measure(number=2)
        resolved = note.Note("C5", quarterLength=2.0)
        resolved.tie = tie.Tie("stop")
        second.insert(0, resolved)
        second.insert(2.0, chord.Chord(["C4", "E4"], quarterLength=2.0))
        part.append(second)

        events = score_utils.sounding_events(part)

        # (bar number, offset in bar, total duration, midi); a tie chain is positioned at its start.
        self.assertEqual(events, [(1, 0.0, 6.0, 72), (2, 2.0, 2.0, 60), (2, 2.0, 2.0, 64)])

    def test_untied_repeat_stays_two_events(self):
        part = stream.Part()
        measure = stream.Measure(number=1)
        measure.insert(0, note.Note("C5", quarterLength=2.0))
        measure.insert(2.0, note.Note("C5", quarterLength=2.0))
        part.append(measure)

        self.assertEqual(
            score_utils.sounding_events(part), [(1, 0.0, 2.0, 72), (1, 2.0, 2.0, 72)]
        )

    def test_voice_layout_does_not_change_events(self):
        flat = stream.Part()
        flat_measure = stream.Measure(number=1)
        flat_measure.insert(0, note.Note("C5", quarterLength=4.0))
        flat.append(flat_measure)

        voiced = stream.Part()
        voiced_measure = stream.Measure(number=1)
        voice = stream.Voice(id="1")
        voice.insert(0, note.Note("C5", quarterLength=4.0))
        voiced_measure.insert(0, voice)
        voiced.append(voiced_measure)

        self.assertEqual(score_utils.sounding_events(voiced), score_utils.sounding_events(flat))

    def test_unison_with_one_tied_and_one_untied_voice_does_not_crash(self):
        part = stream.Part()
        first = stream.Measure(number=1)
        tied = note.Note("C5", quarterLength=4.0)
        tied.tie = tie.Tie("start")
        first.insert(0, tied)
        first.insert(0, note.Note("C5", quarterLength=4.0))
        part.append(first)
        second = stream.Measure(number=2)
        resolved = note.Note("C5", quarterLength=4.0)
        resolved.tie = tie.Tie("stop")
        second.insert(0, resolved)
        part.append(second)

        events = score_utils.sounding_events(part)

        self.assertEqual(sorted(events), [(1, 0.0, 4.0, 72), (1, 0.0, 8.0, 72)])

    def test_events_are_positioned_per_bar_not_from_the_start_of_the_piece(self):
        def part_with_first_bar(length: float) -> stream.Part:
            part = stream.Part()
            first = stream.Measure(number=1)
            first.insert(0, note.Note("C5", quarterLength=length))
            part.append(first)
            second = stream.Measure(number=2)
            second.insert(0, note.Note("D5", quarterLength=2.0))
            part.append(second)
            return part

        regular = part_with_first_bar(4.0)
        overfull = part_with_first_bar(4.5)

        def second_bar(part):
            return [e for e in score_utils.sounding_events(part) if e[0] == 2]

        self.assertTrue(second_bar(regular))
        self.assertEqual(second_bar(overfull), second_bar(regular))


if __name__ == "__main__":
    unittest.main()
