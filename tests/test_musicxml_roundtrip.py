import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.piano_learning.utils import musicxml_rewriter
from src.piano_learning.utils import score_utils
from src.piano_learning.utils import simplification_plan
from tests import fixtures


def _full_coverage_plan() -> dict:
    return {
        "schemaVersion": simplification_plan.PLAN_SCHEMA_VERSION,
        "scope": simplification_plan.PLAN_SCOPE,
        "measures": [
            {
                "number": 1,
                "texture": "block",
                "events": [{"offset": 0.0, "duration": 4.0, "pitches": ["C2", "G2"]}],
            },
            {
                "number": 2,
                "texture": "block",
                "events": [{"offset": 0.0, "duration": 4.0, "pitches": ["C2", "G2"]}],
            },
        ],
    }


class MusicXmlRoundTripTests(unittest.TestCase):
    def test_rewritten_musicxml_reparses_and_preserves_structure(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(input_path))
            output_path = tmp_path / "simplified.musicxml"

            musicxml_rewriter.write_simplified_musicxml_from_plan(
                str(input_path), _full_coverage_plan(), str(output_path)
            )

            # A parseable output that music21 accepts back as a Score is the
            # regression this guards: a previous observed failure mode was
            # writing output that "succeeded" but wasn't valid MusicXML.
            output_score = score_utils.load_score(str(output_path))

            self.assertEqual(len(output_score.parts), 2)
            for part in output_score.parts:
                measure_numbers = [
                    int(m.number) for m in part.getElementsByClass("Measure")
                ]
                self.assertEqual(measure_numbers, [1, 2])

    def test_interrupt_during_validation_leaves_no_temp_file_and_keeps_previous_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(input_path))
            output_path = tmp_path / "simplified.musicxml"
            output_path.write_text("previous good output")

            with mock.patch.object(
                musicxml_rewriter, "validate_musicxml_against_source", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    musicxml_rewriter.write_simplified_musicxml_from_plan(
                        str(input_path), _full_coverage_plan(), str(output_path)
                    )

            self.assertEqual(output_path.read_text(), "previous good output")
            self.assertEqual([p.name for p in tmp_path.glob(".*tmp*")], [])

    def test_plan_event_with_a_complex_duration_is_written_as_tied_notes(self):
        # 2.5 beats is not one notatable note value. The score is written without music21's
        # re-notation pass, so the rewritten LH must be split into tied notes itself.
        plan = _full_coverage_plan()
        plan["measures"][0]["events"] = [
            {"offset": 0.0, "duration": 2.5, "pitches": ["C2", "G2"]},
            {"offset": 2.5, "duration": 1.5, "pitches": ["C2", "G2"]},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "input.musicxml"
            fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(input_path))
            output_path = Path(tmp) / "simplified.musicxml"

            musicxml_rewriter.write_simplified_musicxml_from_plan(
                str(input_path), plan, str(output_path)
            )

            _, lh = score_utils.split_hands(score_utils.load_score(str(output_path)))
            first_bar_events = [e for e in score_utils.sounding_events(lh) if e[0] == 1]
            self.assertEqual(
                [(offset, duration) for _, offset, duration, _ in first_bar_events],
                [(0.0, 2.5), (0.0, 2.5), (2.5, 1.5), (2.5, 1.5)],
            )


class StaffOrderRoundTripTests(unittest.TestCase):
    def test_plan_rewrites_the_bass_and_keeps_the_rh_in_both_staff_orders(self):
        for bass_first in (False, True):
            with self.subTest(bass_first=bass_first), tempfile.TemporaryDirectory() as tmp:
                input_path = Path(tmp) / "input.musicxml"
                fixtures.reversible_staff_score(bass_first).write("musicxml", fp=str(input_path))
                output_path = Path(tmp) / "simplified.musicxml"
                source = score_utils.load_score(str(input_path))
                rh_index, lh_index = score_utils.locate_hands(source)

                musicxml_rewriter.write_simplified_musicxml_from_plan(
                    str(input_path), _full_coverage_plan(), str(output_path)
                )

                output = score_utils.load_score(str(output_path))
                self.assertEqual(
                    score_utils.sounding_events(output.parts[rh_index]),
                    score_utils.sounding_events(source.parts[rh_index]),
                )
                lh_pitches = {
                    member.nameWithOctave
                    for element in output.parts[lh_index].recurse().notes
                    for member in (element.pitches if element.isChord else [element.pitch])
                }
                self.assertEqual(lh_pitches, {"C2", "G2"})


class RealOmrRoundTripTests(unittest.TestCase):
    """The plan rewriter on trimmed real Audiveris output (``tests/data``), real validator."""

    def _preserve_everything_plan(self, source: str) -> dict:
        numbers = [
            int(m.number)
            for m in score_utils.load_score(source).parts[0].getElementsByClass("Measure")
        ]
        return {
            "schemaVersion": simplification_plan.PLAN_SCHEMA_VERSION,
            "scope": simplification_plan.PLAN_SCOPE,
            "measures": [{"number": n, "texture": "preserve", "events": []} for n in numbers],
        }

    def _assert_preserve_plan_round_trips(self, name: str):
        source = fixtures.real_omr_path(name)
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "simplified.musicxml"

            musicxml_rewriter.write_simplified_musicxml_from_plan(
                source, self._preserve_everything_plan(source), str(output_path)
            )

            source_rh, _ = score_utils.split_hands(score_utils.load_score(source))
            output_rh, _ = score_utils.split_hands(score_utils.load_score(str(output_path)))
            self.assertEqual(
                score_utils.sounding_events(output_rh), score_utils.sounding_events(source_rh)
            )

    def test_preserve_plan_round_trips_every_real_omr_fixture(self):
        for name, pathology in fixtures.REAL_OMR_FIXTURES.items():
            with self.subTest(name, pathology=pathology):
                self._assert_preserve_plan_round_trips(name)


if __name__ == "__main__":
    unittest.main()
