import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from music21 import chord
from music21 import clef
from music21 import meter
from music21 import note
from music21 import stream

from src.piano_learning.commands import generate_simplified_musicxml_using_music21 as music21_cmd
from src.piano_learning.utils import musicxml_rewriter
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils import score_utils
from tests import fixtures


class GenerateSimplifiedMusicxmlUsingMusic21Tests(unittest.TestCase):
    def test_happy_path_writes_musicxml_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(input_path))
            out_dir = tmp_path / "out"

            result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                str(input_path), out_dir=str(out_dir)
            )

            self.assertIsNotNone(result_path)
            self.assertTrue(Path(result_path).exists())

            reports = list(out_dir.glob("*_simplification_report.json"))
            self.assertEqual(len(reports), 1)

            summaries = list(out_dir.glob("run_summary.json"))
            self.assertEqual(len(summaries), 1)
            artifacts = json.loads(summaries[0].read_text())["artifacts"]
            self.assertIn({"role": "source_validation", "file": "source_validation_report.json", "exists": True}, artifacts)

            # RH must be untouched; only the LH is simplified.
            output_score = score_utils.load_score(result_path)
            rh_notes = list(output_score.parts[0].flatten().notes)
            self.assertEqual(len(rh_notes), 2)
            self.assertEqual([n.pitch.nameWithOctave for n in rh_notes], ["C5", "C5"])

    def test_export_reduces_arpeggios_to_one_compact_chord_per_beat(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(input_path))
            out_dir = tmp_path / "out"

            result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                str(input_path), out_dir=str(out_dir)
            )

            output_score = score_utils.load_score(result_path)
            # Stacking the source C2 G2 C3 E3 as C2 G2 E3 would require a tenth.
            for number in (1, 2):
                events = list(output_score.parts[-1].measure(number).notesAndRests)
                self.assertEqual(
                    [(e.offset, e.quarterLength) for e in events],
                    [(0, 1), (1, 1), (2, 1), (3, 1)],
                )
                for event in events:
                    self.assertEqual([p.nameWithOctave for p in event.pitches], ["C2", "E2", "G2"])

    def test_alberti_bass_reduces_to_one_event_per_beat(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.alberti_bass_score().write("musicxml", fp=str(input_path))
            out_dir = tmp_path / "out"

            result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                str(input_path), out_dir=str(out_dir)
            )

            output_score = score_utils.load_score(result_path)
            rh_notes = list(output_score.parts[0].flatten().notes)
            self.assertEqual([n.pitch.nameWithOctave for n in rh_notes], ["C5", "C5"])

            # An Alberti pattern is already one note per beat; the beat-window
            # reduction must not lose or duplicate beats when it "reduces" it.
            lh_events = list(output_score.parts[-1].flatten().notesAndRests)
            self.assertEqual(len(lh_events), 8)

    def test_mismatched_voice_ids_do_not_crash_export(self):
        # Regression: Audiveris output whose voices overshoot the barline while the next
        # measure lacks the same voice id used to crash music21 export with KeyError('2')
        # (makeRests/makeTies looking up mNext.voices[vId]). The backend must dissolve
        # such voices and complete instead of raising.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            # makeNotation=False mirrors how Audiveris writes this file directly: the raw,
            # un-notated voices reach disk without music21's export pipeline sanitizing them.
            fixtures.mismatched_voice_ids_score().write(
                "musicxml", fp=str(input_path), makeNotation=False
            )
            out_dir = tmp_path / "out"

            with self.assertRaisesRegex(ValueError, "overfull_measure"):
                music21_cmd.generate_simplified_musicxml_using_music21(str(input_path), str(out_dir))
            result_path = music21_cmd._simplify(str(input_path), str(out_dir), "beat")

            self.assertIsNotNone(result_path)
            self.assertTrue(Path(result_path).exists())

            # RH pitches must survive the voice dissolution.
            output_score = score_utils.load_score(result_path)
            rh_notes = list(output_score.parts[0].flatten().notes)
            self.assertEqual([n.pitch.nameWithOctave for n in rh_notes], ["C5", "D5"])

    def test_mismatched_voice_ids_in_the_lh_do_not_crash_export(self):
        # The same OMR pathology on the staff that is rewritten: voices are flattened there (and
        # only there), so export still completes and the plain RH is untouched.
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.mismatched_voice_ids_score(voices_in_lh=True).write(
                "musicxml", fp=str(input_path), makeNotation=False
            )

            out_dir = tmp_path / "out"
            with self.assertRaisesRegex(ValueError, "overfull_measure"):
                music21_cmd.generate_simplified_musicxml_using_music21(str(input_path), str(out_dir))
            result_path = music21_cmd._simplify(str(input_path), str(out_dir), "beat")

            output_score = score_utils.load_score(result_path)
            rh_notes = list(output_score.parts[0].flatten().notes)
            self.assertEqual([n.pitch.nameWithOctave for n in rh_notes], ["C5", "D5"])

    def test_walking_bass_line_is_left_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "input.musicxml"
            fixtures.walking_bass_score().write("musicxml", fp=str(input_path))
            out_dir = tmp_path / "out"

            result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                str(input_path), out_dir=str(out_dir)
            )

            output_score = score_utils.load_score(result_path)
            # A single-note-per-beat walking bass is already beginner-friendly;
            # the reduction must be a no-op rather than merging or dropping notes.
            lh_notes = list(output_score.parts[-1].flatten().notes)
            self.assertEqual(
                [n.pitch.nameWithOctave for n in lh_notes],
                ["C3", "D3", "E3", "F3", "G3", "A3", "B3", "C4"],
            )


def _snapshot(part: stream.Part) -> list[tuple[str, float, float]]:
    return [
        (n.pitch.nameWithOctave, float(n.offset), float(n.quarterLength))
        for n in part.flatten().notes
    ]


class ReduceLeftHandInScoreTests(unittest.TestCase):
    def test_wide_chords_keep_bass_and_spelling_without_changing_the_source(self):
        part = stream.Part(id="LH")
        measure = stream.Measure(number=1)
        measure.timeSignature = meter.TimeSignature("3/4")
        original = [["C3", "A3", "G4"], ["E3", "G3", "C4"], ["F2", "C3", "A-5"]]
        for pitches in original:
            measure.append(chord.Chord(pitches, quarterLength=1))
        part.append(measure)

        reduced = music21_cmd.reduce_left_hand_part_to_chords(part)

        self.assertEqual(
            [[p.nameWithOctave for p in c.pitches] for c in reduced.measure(1).notes],
            [["C3", "G3", "A3"], original[1], ["F2", "A-2", "C3"]],
        )
        self.assertEqual([[p.nameWithOctave for p in c.pitches] for c in measure.notes], original)

    def test_measure_window_keeps_one_compact_chord_per_bar(self):
        part = stream.Part(id="LH")
        measure = stream.Measure(number=1)
        measure.timeSignature = meter.TimeSignature("4/4")
        for name in ("C2", "G2", "C3", "E3"):
            measure.append(note.Note(name, quarterLength=1))
        part.append(measure)

        reduced = music21_cmd.reduce_left_hand_part_to_chords(part, window="measure")

        chords = list(reduced.measure(1).notes)
        self.assertEqual(len(chords), 1)
        self.assertEqual([p.nameWithOctave for p in chords[0].pitches], ["C2", "E2", "G2"])

    def test_compact_voicing_boundaries(self):
        single = music21_cmd._compact_voicing([note.Note("E3")])
        self.assertEqual([p.nameWithOctave for p in single], ["E3"])

        # A minor ninth above the bass (13 semitones) drops one octave; 11 stays put.
        voicing = music21_cmd._compact_voicing([note.Note("C3"), note.Note("D-4"), note.Note("B3")])
        self.assertEqual([p.nameWithOctave for p in voicing], ["C3", "D-3", "B3"])

    def test_rh_is_untouched_and_bass_is_reduced_in_both_staff_orders(self):
        for bass_first in (False, True):
            with self.subTest(bass_first=bass_first):
                score = fixtures.reversible_staff_score(bass_first)
                rh_index, lh_index = score_utils.locate_hands(score)
                rh_before = _snapshot(score.parts[rh_index])
                lh_note_count_before = len(score.parts[lh_index].flatten().notes)

                music21_cmd.reduce_left_hand_in_score_to_chords(score)

                self.assertEqual(_snapshot(score.parts[rh_index]), rh_before)
                self.assertLess(len(score.parts[lh_index].flatten().notes), lh_note_count_before)

    def test_sustained_treble_note_keeps_its_length_when_bass_is_listed_first(self):
        score = stream.Score()
        for staff_clef, pitch in [(clef.BassClef(), "C3"), (clef.TrebleClef(), "C5")]:
            part = stream.Part()
            bar = stream.Measure(number=1)
            bar.insert(0, staff_clef)
            bar.insert(0, note.Note(pitch, quarterLength=4))
            part.append(bar)
            score.insert(0, part)

        music21_cmd.reduce_left_hand_in_score_to_chords(score)

        self.assertEqual(score.parts[1].measure(1).notes[0].quarterLength, 4.0)

    def test_unsupported_part_count_raises_before_mutation(self):
        score = stream.Score()
        part = stream.Part()
        bar = stream.Measure(number=1)
        for offset, pitch in enumerate(["C4", "D4", "E4", "F4"]):
            bar.insert(float(offset) / 4, note.Note(pitch, quarterLength=0.25))
        part.append(bar)
        score.append(part)
        before = _snapshot(part)

        with self.assertRaisesRegex(ValueError, "exactly 2 parts"):
            music21_cmd.reduce_left_hand_in_score_to_chords(score)

        self.assertEqual(_snapshot(part), before)


class StagedOutputTests(unittest.TestCase):
    def _write_input(self, tmp_path: Path, score: stream.Score) -> tuple[Path, Path]:
        input_path = tmp_path / "input.musicxml"
        score.write("musicxml", fp=str(input_path))
        out_dir = tmp_path / "out"
        return input_path, out_dir

    def test_reversed_staves_rewrite_the_bass_and_preserve_the_rh_after_export(self):
        for bass_first in (False, True):
            with self.subTest(bass_first=bass_first), tempfile.TemporaryDirectory() as tmp:
                source = fixtures.reversible_staff_score(bass_first)
                input_path, out_dir = self._write_input(Path(tmp), source)
                source_score = score_utils.load_score(str(input_path))
                rh_index, lh_index = score_utils.locate_hands(source_score)

                result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                    str(input_path), out_dir=str(out_dir)
                )

                output_score = score_utils.load_score(result_path)
                self.assertEqual(
                    score_utils.sounding_events(output_score.parts[rh_index]),
                    score_utils.sounding_events(source_score.parts[rh_index]),
                )
                self.assertLess(
                    len(output_score.parts[lh_index].flatten().notes),
                    len(source_score.parts[lh_index].flatten().notes),
                )

    def test_failed_validation_keeps_the_previous_good_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path, out_dir = self._write_input(tmp_path, fixtures.reversible_staff_score())
            final_path = Path(run_artifacts.artifact_path(str(out_dir), "input", "simplified_musicxml"))
            final_path.parent.mkdir(parents=True)
            final_path.write_text("previous good output")

            with mock.patch.object(
                musicxml_rewriter,
                "validate_musicxml_against_source",
                side_effect=ValueError("right-hand staff changed"),
            ):
                with self.assertRaisesRegex(ValueError, "right-hand staff changed"):
                    music21_cmd.generate_simplified_musicxml_using_music21(
                        str(input_path), out_dir=str(out_dir)
                    )

            self.assertEqual(final_path.read_text(), "previous good output")
            self.assertEqual([p.name for p in final_path.parent.glob("*.tmp*")], [])

    def test_interrupt_during_validation_leaves_no_staged_file_and_keeps_previous_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_path, out_dir = self._write_input(Path(tmp), fixtures.reversible_staff_score())
            final_path = Path(run_artifacts.artifact_path(str(out_dir), "input", "simplified_musicxml"))
            final_path.parent.mkdir(parents=True)
            final_path.write_text("previous good output")

            with mock.patch.object(
                musicxml_rewriter, "validate_musicxml_against_source", side_effect=KeyboardInterrupt
            ):
                with self.assertRaises(KeyboardInterrupt):
                    music21_cmd.generate_simplified_musicxml_using_music21(
                        str(input_path), out_dir=str(out_dir)
                    )

            self.assertEqual(final_path.read_text(), "previous good output")
            self.assertEqual([p.name for p in final_path.parent.glob(".*tmp*")], [])

            summary = json.loads((out_dir / run_artifacts.RUN_SUMMARY_FILENAME).read_text())
            self.assertEqual(summary["outcome"], "failed")
            self.assertEqual(summary["export"], "failed")

    def test_ambiguous_hands_warn_once_per_run_and_are_recorded(self):
        # Identical registers and clefs: the hands can only be guessed.
        score = stream.Score()
        for _ in range(2):
            part = stream.Part()
            bar = stream.Measure(number=1)
            for beat in range(4):
                bar.insert(float(beat), note.Note("C4", quarterLength=1.0))
            part.append(bar)
            score.append(part)
        with tempfile.TemporaryDirectory() as tmp:
            input_path, out_dir = self._write_input(Path(tmp), score)

            with self.assertLogs(score_utils.logger, level="WARNING") as logs:
                music21_cmd.generate_simplified_musicxml_using_music21(str(input_path), out_dir=str(out_dir))

            summary = json.loads((out_dir / run_artifacts.RUN_SUMMARY_FILENAME).read_text())
        self.assertEqual(len(logs.output), 1)
        self.assertEqual(summary["reportHighlights"]["handDetection"], "order")

    def test_failed_run_leaves_a_failed_run_summary_and_names_the_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            single = stream.Score()
            part = stream.Part()
            bar = stream.Measure(number=1)
            bar.insert(0, note.Note("C4", quarterLength=4.0))
            part.append(bar)
            single.append(part)
            input_path, out_dir = self._write_input(Path(tmp), single)

            with self.assertLogs(music21_cmd.logger, level="ERROR") as logs:
                with self.assertRaisesRegex(ValueError, "exactly 2 parts"):
                    music21_cmd.generate_simplified_musicxml_using_music21(
                        str(input_path), out_dir=str(out_dir)
                    )

            summary = json.loads((out_dir / run_artifacts.RUN_SUMMARY_FILENAME).read_text())
            self.assertEqual(summary["outcome"], "failed")
            self.assertIn("exactly 2 parts", summary["error"])
            self.assertEqual(summary["simplifier"], "music21")
            self.assertEqual([a["role"] for a in summary["artifacts"] if a["exists"]], ["source_validation"])
            message = "\n".join(logs.output)
            self.assertIn(str(input_path), message)
            self.assertIn("No output written", message)

    def test_real_validator_rejects_a_changed_rh_and_keeps_the_previous_output(self):
        # Corrupt the RH inside the backend and let the real validator judge the result. Comparing
        # the staged file with itself instead of with the source would let this through.
        real_reduce = music21_cmd.reduce_left_hand_in_score_to_chords

        def reduce_and_corrupt_rh(s, window="beat"):
            reduced = real_reduce(s, window=window)
            rh_index, _ = score_utils.locate_hands(reduced)
            reduced.parts[rh_index].flatten().notes[0].pitch.transpose(2, inPlace=True)
            return reduced

        with tempfile.TemporaryDirectory() as tmp:
            input_path, out_dir = self._write_input(Path(tmp), fixtures.reversible_staff_score())
            final_path = Path(run_artifacts.artifact_path(str(out_dir), "input", "simplified_musicxml"))
            final_path.parent.mkdir(parents=True)
            final_path.write_text("previous good output")

            with mock.patch.object(music21_cmd, "reduce_left_hand_in_score_to_chords", reduce_and_corrupt_rh):
                with self.assertRaisesRegex(ValueError, "right-hand staff"):
                    music21_cmd.generate_simplified_musicxml_using_music21(
                        str(input_path), out_dir=str(out_dir)
                    )

            self.assertEqual(final_path.read_text(), "previous good output")
            self.assertEqual([p.name for p in final_path.parent.glob("*.tmp*")], [])

    def test_unsupported_part_count_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            single = stream.Score()
            part = stream.Part()
            bar = stream.Measure(number=1)
            bar.insert(0, note.Note("C4", quarterLength=4.0))
            part.append(bar)
            single.append(part)
            input_path, out_dir = self._write_input(tmp_path, single)

            with self.assertRaisesRegex(ValueError, "exactly 2 parts"):
                music21_cmd.generate_simplified_musicxml_using_music21(
                    str(input_path), out_dir=str(out_dir)
                )

            self.assertEqual(list(out_dir.glob("*.musicxml")) if out_dir.exists() else [], [])

    def test_two_voice_rh_is_preserved_by_the_real_validator(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_path, out_dir = self._write_input(Path(tmp), fixtures.two_voice_rh_score())
            source_score = score_utils.load_score(str(input_path))

            result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                str(input_path), out_dir=str(out_dir)
            )

            output_score = score_utils.load_score(result_path)
            self.assertEqual(
                score_utils.sounding_events(output_score.parts[0]),
                score_utils.sounding_events(source_score.parts[0]),
            )


class RealOmrScoreTests(unittest.TestCase):
    """The backend on trimmed real Audiveris output (``tests/data``), real validator, no mocks."""

    def _rh_pitches(self, path: str) -> list[str]:
        score = score_utils.load_score(path)
        rh, _ = score_utils.split_hands(score)
        return sorted(p.nameWithOctave for el in rh.flatten().notes for p in el.pitches)

    def _assert_completes_and_keeps_right_hand(self, name: str):
        source = fixtures.real_omr_path(name)
        with tempfile.TemporaryDirectory() as tmp:
            if name in fixtures.OMR_OVERFULL:
                with self.assertRaisesRegex(ValueError, "overfull_measure"):
                    music21_cmd.generate_simplified_musicxml_using_music21(source, tmp)
                # Preserve the original regression check on the export layer.
                result_path = music21_cmd._simplify(source, tmp, "beat")
            else:
                result_path = music21_cmd.generate_simplified_musicxml_using_music21(source, tmp)

            self.assertIsNotNone(result_path)
            self.assertTrue(Path(result_path).exists())
            self.assertEqual(self._rh_pitches(result_path), self._rh_pitches(source))

    def test_export_keeps_the_right_hand_on_every_real_omr_fixture(self):
        # Each file pins one way raw Audiveris output breaks music21's own re-notation (see the
        # provenance comment inside it and ``fixtures.REAL_OMR_FIXTURES``).
        for name, pathology in fixtures.REAL_OMR_FIXTURES.items():
            with self.subTest(name, pathology=pathology):
                self._assert_completes_and_keeps_right_hand(name)

    def _assert_left_hand_has_no_gaps(self, name: str):
        # The LH is rewritten without music21's re-notation pass, so anything the reducer leaves
        # unfilled would reach the file as a gap instead of an explicit rest.
        with tempfile.TemporaryDirectory() as tmp:
            result_path = music21_cmd.generate_simplified_musicxml_using_music21(
                fixtures.real_omr_path(name), out_dir=tmp
            )
            _, lh = score_utils.split_hands(score_utils.load_score(result_path))
            for measure in lh.getElementsByClass("Measure"):
                covered = 0.0
                for element in sorted(measure.flatten().notesAndRests, key=lambda e: e.offset):
                    self.assertLessEqual(element.offset, covered + 1e-6, f"gap in bar {measure.number}")
                    covered = max(covered, element.offset + element.duration.quarterLength)

    def test_left_hand_has_no_gaps_after_a_voice_overshooting_the_barline(self):
        self._assert_left_hand_has_no_gaps("omr_voice_overshoot")


if __name__ == "__main__":
    unittest.main()
