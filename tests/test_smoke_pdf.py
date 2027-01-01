"""Regressions for the end-to-end PDF smoke check that do not require the external score tools."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from music21 import chord
from music21 import clef
from music21 import meter
from music21 import note
from music21 import stream
from PIL import Image
from pypdf import PdfWriter
from pypdf.errors import PdfReadError

from scripts import smoke_pdf
from src.piano_learning.utils import image_utils
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils.score_utils import SoundingEvent

ROOT = Path(__file__).resolve().parents[1]

# Left hand of tests/data/pdf_smoke.ly as (lower, upper) pairs, four per bar.
GB, FA = (55, 59), (53, 57)
LEFT_HAND_PAIRS = [GB] * 4 + [FA] * 4 + [GB] * 4 + [FA] * 2 + [GB] * 2

# Stands in for Docker. FAKE_DOCKER picks the outcome; every call is logged to DOCKER_CALLS.
FAKE_DOCKER = """#!/usr/bin/env bash
# One call per line, arguments separated by the unit separator, so spaces in them survive.
printf '%s\x1f' "$@" >> "$DOCKER_CALLS"
echo >> "$DOCKER_CALLS"
if [[ "$1" == build ]]; then
    if [[ "$FAKE_DOCKER" == build_fails ]]; then
        echo "build broke" >&2
        exit 17
    fi
    while [[ "$1" != --iidfile ]]; do shift || exit 2; done
    echo image > "$2"
    exit 0
fi
if [[ "$FAKE_DOCKER" == run_fails ]]; then
    echo "MuseScore failed" >&2
    exit 23
fi
if [[ -n "$FAKE_OUTPUT" ]]; then
    while [[ "$1" != --mount ]]; do shift || exit 2; done
    out=${2#type=bind,source=}
    cp -R "$FAKE_OUTPUT/." "${out%,target=/smoke}/" || exit 2
fi
echo "PDF smoke passed"
"""

REVIEW_FILES = {
    "exercise.pdf",
    "direct/exercise.xml",
    "direct/exercise_simplified.musicxml",
    "direct/exercise_simplified.MuseScore.pdf",
    "direct/run_summary.json",
    "direct/exercise_simplification_report.json",
    "score_metrics.json",
    "score_summary.md",
    "scores/wide/wide.musicxml",
    "scores/wide/wide_simplified.musicxml",
    "scores/wide/wide_simplified.MuseScore.pdf",
}


def exercise_score(rh=None, chords=False, rh_bars=(1, 2, 3, 4), lh_bars=(1, 2, 3, 4)) -> stream.Score:
    """The pdf_smoke.ly exercise, either as written (eighths) or as the arrangement (chords).

    ``rh_bars`` and ``lh_bars`` are the measure numbers of each hand, one entry per bar.
    """
    rh = smoke_pdf.RIGHT_HAND_PITCHES if rh is None else rh
    score = stream.Score()
    for part_id, bars in (("RH", rh_bars), ("LH", lh_bars)):
        part = stream.Part(id=part_id)
        for index, number in enumerate(bars):
            measure = stream.Measure(number=number)
            if index == 0:
                measure.insert(0, clef.TrebleClef() if part_id == "RH" else clef.BassClef())
                measure.insert(0, meter.TimeSignature("4/4"))
            if part_id == "RH":
                for pitch in rh[index * 4:(index + 1) * 4]:
                    measure.append(note.Note(pitch, quarterLength=1))
            else:
                for pair in LEFT_HAND_PAIRS[index * 4:(index + 1) * 4]:
                    if chords:
                        measure.append(chord.Chord(pair, quarterLength=1))
                    else:
                        for pitch in pair:
                            measure.append(note.Note(pitch, quarterLength=0.5))
            part.append(measure)
        score.insert(0, part)
    return score


def write(score: stream.Score, path: Path) -> Path:
    score.write("musicxml", fp=path)
    return path


class WrapperTests(unittest.TestCase):
    def checkout(self, mode, parent="checkout"):
        """A scratch checkout holding a copy of the wrapper, with a fake docker first on PATH."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / parent
        (root / "scripts").mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "smoke_pdf.sh", root / "scripts" / "smoke_pdf.sh")
        docker = root / "docker"
        docker.write_text(FAKE_DOCKER)
        docker.chmod(0o755)
        self.env = dict(
            os.environ,
            PATH=f"{root}:{os.environ['PATH']}",
            FAKE_DOCKER=mode,
            FAKE_OUTPUT="",
            PDF_SMOKE_REVIEW_DIR="",
            GITHUB_STEP_SUMMARY="",
            DOCKER_CALLS=str(root / "docker_calls.txt"),
        )
        return root

    def run_wrapper(self, root):
        wrapper = root / "scripts" / "smoke_pdf.sh"
        return subprocess.run(["bash", str(wrapper)], env=self.env, capture_output=True, text=True)

    def test_failure_survives_tee_and_keeps_diagnostics_in_a_fresh_directory(self):
        root = self.checkout("run_fails")
        self.env["PDF_SMOKE_REVIEW_DIR"] = str(root / "review")
        for _ in range(2):
            result = self.run_wrapper(root)
            self.assertEqual(23, result.returncode, result.stderr)
        self.assertFalse((root / "review").exists())
        logs = list((root / "user/output").glob("pdf-smoke.*/smoke.log"))
        self.assertEqual(2, len(logs))
        for log in logs:
            self.assertIn("MuseScore failed", log.read_text())

    def test_success_exits_zero_and_logs_the_run(self):
        root = self.checkout("ok")
        result = self.run_wrapper(root)
        self.assertEqual(0, result.returncode, result.stderr)
        [log] = (root / "user/output").glob("pdf-smoke.*/smoke.log")
        self.assertIn("PDF smoke passed", log.read_text())

    def review_checkout(self):
        root = self.checkout("ok", parent="with space")
        output = root / "fixture"
        review = root / "review"
        self.env.update(FAKE_OUTPUT=str(output), PDF_SMOKE_REVIEW_DIR=str(review))
        for name in REVIEW_FILES | {"direct/provider.json", "direct/debug.log", ".env", "rasterized/page-001.xml"}:
            path = output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        stale = root / "user/output/pdf-smoke.stale"
        shutil.copytree(output, stale)
        (stale / "exercise.pdf").write_text("previous run")
        return root, output, review

    def test_review_contains_only_required_files_from_this_run(self):
        root, _, review = self.review_checkout()
        result = self.run_wrapper(root)
        self.assertEqual(0, result.returncode, result.stderr)
        files = {str(p.relative_to(review)): p.read_text() for p in review.rglob("*") if p.is_file()}
        self.assertEqual({name: name for name in REVIEW_FILES}, files)

    def test_review_reports_metrics_and_rejects_a_linked_wide_directory(self):
        root, output, review = self.review_checkout()
        self.env["GITHUB_STEP_SUMMARY"] = str(root / "summary")
        (output / "scores/wide").rename(root / "elsewhere")
        (output / "scores/wide").symlink_to(root / "elsewhere")
        result = self.run_wrapper(root)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("review file: scores/wide", result.stderr)
        self.assertFalse(review.exists())
        self.assertEqual("score_summary.md", (root / "summary").read_text())

    def test_review_rejects_a_linked_direct_directory(self):
        root, output, review = self.review_checkout()
        (output / "direct").rename(root / "elsewhere")
        (output / "direct").symlink_to(root / "elsewhere")
        result = self.run_wrapper(root)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("review file: direct", result.stderr)
        self.assertFalse(review.exists())

    def test_review_rejects_a_missing_empty_or_linked_file_even_with_a_complete_prior_run(self):
        for case in ("missing", "empty", "symlink"):
            with self.subTest(case):
                root, output, review = self.review_checkout()
                summary = output / "direct/run_summary.json"
                summary.unlink()
                if case == "empty":
                    summary.touch()
                elif case == "symlink":
                    summary.symlink_to("provider.json")
                result = self.run_wrapper(root)
                self.assertNotEqual(0, result.returncode)
                self.assertIn("direct/run_summary.json", result.stderr)
                self.assertFalse(review.exists())

    def test_failed_build_reports_its_status_and_still_creates_the_directory(self):
        root = self.checkout("build_fails")
        result = self.run_wrapper(root)
        self.assertEqual(17, result.returncode, result.stderr)
        [directory] = (root / "user/output").glob("pdf-smoke.*")
        self.assertFalse((directory / "smoke.log").exists())

    def test_run_is_offline_unprivileged_and_mounts_only_its_own_directory(self):
        root = self.checkout("ok")
        result = self.run_wrapper(root)
        self.assertEqual(0, result.returncode, result.stderr)
        build, run = (
            line.rstrip("\x1f").split("\x1f") for line in (root / "docker_calls.txt").read_text().splitlines()
        )
        self.assertEqual("build", build[0])
        self.assertEqual("run", run[0])
        self.assertEqual(["--network", "none"], run[run.index("--network"):][:2])
        self.assertEqual(["--user", f"{os.getuid()}:{os.getgid()}"], run[run.index("--user"):][:2])
        # The run uses the image the build reported, and nothing else reaches the container.
        [directory] = (root / "user/output").glob("pdf-smoke.*")
        self.assertEqual(["--mount", f"type=bind,source={directory},target=/smoke"], run[run.index("--mount"):][:2])
        self.assertEqual(1, run.count("--mount"))
        self.assertEqual(["image", "python", "-m", "scripts.smoke_pdf", "/smoke"], run[-5:])
        for option in ("-v", "-e", "--env", "--volume"):
            self.assertNotIn(option, run)

    def test_direct_success_cannot_mask_a_missing_rasterized_page(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(smoke_pdf, "verify") as direct, \
                mock.patch.object(subprocess, "run") as run:
            out = Path(tmp)
            with self.assertRaisesRegex(FileNotFoundError, "page-001"):
                smoke_pdf.run(out)
            direct.assert_called_once_with(out / "direct")
            self.assertEqual(run.call_args.args[0][2:], [
                "--out-dir", str(out / "rasterized"), "convert_pdf_to_musicxml",
                str(out / "exercise.pdf"), "--rasterize", "--dpi", "300",
            ])

    def test_wrapper_works_when_the_checkout_path_contains_a_space(self):
        root = self.checkout("ok", parent="with space")
        self.assertEqual(0, self.run_wrapper(root).returncode)
        self.assertIn(" ", str(root))


class ValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_recognition_of_the_exercise_returns_the_right_hand_and_the_expected_chords(self):
        melody, chords = smoke_pdf.check_recognition(write(exercise_score(), self.tmp / "ok.musicxml"))
        self.assertEqual(16, len(melody))
        self.assertEqual(32, len(chords))
        self.assertEqual([SoundingEvent(1, 0, 1, 55), SoundingEvent(1, 0, 1, 59)], chords[:2])
        self.assertEqual([SoundingEvent(4, 3, 1, 55), SoundingEvent(4, 3, 1, 59)], chords[-2:])

    def test_recognition_rejects_a_misread_right_hand_note(self):
        rh = list(smoke_pdf.RIGHT_HAND_PITCHES)
        rh[5] += 1
        source = write(exercise_score(rh=rh), self.tmp / "misread.musicxml")
        with self.assertRaisesRegex(ValueError, "RH quarter notes"):
            smoke_pdf.check_recognition(source)

    def test_recognition_rejects_a_misread_left_hand(self):
        score = exercise_score()
        score.parts[1].recurse().getElementsByClass(note.Note)[-1].pitch.midi = 60
        source = write(score, self.tmp / "bass.musicxml")
        with self.assertRaisesRegex(ValueError, "alternating LH eighths"):
            smoke_pdf.check_recognition(source)

    def test_recognition_rejects_an_arrangement_passed_off_as_the_source(self):
        source = write(exercise_score(chords=True), self.tmp / "chords.musicxml")
        with self.assertRaisesRegex(ValueError, "alternating LH eighths"):
            smoke_pdf.check_recognition(source)

    def test_arrangement_accepts_unchanged_right_hand_and_quarter_chords(self):
        melody, chords = smoke_pdf.check_recognition(write(exercise_score(), self.tmp / "src.musicxml"))
        smoke_pdf.check_arrangement(write(exercise_score(chords=True), self.tmp / "out.musicxml"), melody, chords)

    def test_arrangement_rejects_a_changed_right_hand(self):
        melody, chords = smoke_pdf.check_recognition(write(exercise_score(), self.tmp / "src.musicxml"))
        rh = list(smoke_pdf.RIGHT_HAND_PITCHES)
        rh[0] += 2
        arrangement = write(exercise_score(rh=rh, chords=True), self.tmp / "out.musicxml")
        with self.assertRaisesRegex(ValueError, "RH pitches or timing changed"):
            smoke_pdf.check_arrangement(arrangement, melody, chords)

    def test_arrangement_rejects_the_unsimplified_left_hand(self):
        # This is what MuseScore would receive if it were fed the original export.
        melody, chords = smoke_pdf.check_recognition(write(exercise_score(), self.tmp / "src.musicxml"))
        original = write(exercise_score(), self.tmp / "out.musicxml")
        with self.assertRaisesRegex(ValueError, "expected 16 LH quarter chords"):
            smoke_pdf.check_arrangement(original, melody, chords)

    def test_hands_must_each_hold_bars_one_to_four_in_order(self):
        cases = {
            "two bars": dict(rh_bars=(1, 2), lh_bars=(1, 2)),
            "left hand missing a bar": dict(lh_bars=(1, 2, 3)),
            "right hand missing a bar": dict(rh_bars=(1, 2, 3)),
            "left hand out of order": dict(lh_bars=(1, 2, 4, 3)),
            "right hand repeats a bar": dict(rh_bars=(1, 2, 2, 3)),
            "an extra bar": dict(rh_bars=(1, 2, 3, 4, 5), lh_bars=(1, 2, 3, 4, 5)),
        }
        for name, bars in cases.items():
            with self.subTest(name):
                path = write(exercise_score(**bars), self.tmp / f"{name.replace(' ', '_')}.musicxml")
                with self.assertRaisesRegex(ValueError, "expected bars 1-4 in order"):
                    smoke_pdf.read_hands(path)


class RasterizedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "rasterized"
        self.page = self.out / "images" / "page-001.png"
        self.page.parent.mkdir(parents=True)
        image = Image.new("L", (40, 40), 255)
        image.putpixel((20, 20), 0)
        image.save(self.page)
        self.source = write(exercise_score(), self.out / "page-001.musicxml")
        self.report = self.out / run_artifacts.SOURCE_VALIDATION_FILENAME
        self.report.write_text(json.dumps({"source": str(self.source), "status": "passed"}))

    def test_raw_rgb_page_only_passes_after_preprocessing(self):
        with Image.open(self.page) as image:
            image.convert("RGB").save(self.page)
        with self.assertRaisesRegex(ValueError, "single-channel"):
            smoke_pdf.verify_rasterized(self.out)
        image_utils.preprocess_images_inplace([self.page])
        smoke_pdf.verify_rasterized(self.out)

    def test_missing_or_corrupt_page_fails_even_with_correct_musicxml(self):
        self.page.unlink()
        with self.assertRaises(FileNotFoundError):
            smoke_pdf.verify_rasterized(self.out)
        self.page.write_bytes(b"invalid")
        with self.assertRaises(OSError):
            smoke_pdf.verify_rasterized(self.out)

    def test_blank_or_unthresholded_grayscale_page_fails(self):
        for shade in (0, 255, 128):
            with self.subTest(shade):
                image = Image.new("L", (3, 1), shade)
                if shade == 128:
                    image.putdata([0, 128, 255])
                image.save(self.page)
                with self.assertRaisesRegex(ValueError, "black and white"):
                    smoke_pdf.verify_rasterized(self.out)

    def test_extra_export_or_direct_pdf_fallback_fails(self):
        shutil.copy(self.source, self.out / "exercise.xml")
        with self.assertRaisesRegex(ValueError, "one MusicXML"):
            smoke_pdf.verify_rasterized(self.out)
        self.source.unlink()
        with self.assertRaisesRegex(ValueError, "one MusicXML"):
            smoke_pdf.verify_rasterized(self.out)

    def test_failed_or_unrelated_validation_fails(self):
        self.report.write_text(json.dumps({"source": str(self.source), "status": "review"}))
        with self.assertRaisesRegex(ValueError, "validation failed"):
            smoke_pdf.verify_rasterized(self.out)
        self.report.write_text(json.dumps({"source": str(self.out.parent / "direct/exercise.xml"), "status": "passed"}))
        with self.assertRaisesRegex(ValueError, "Expected validation"):
            smoke_pdf.verify_rasterized(self.out)

    def test_passing_report_cannot_hide_incorrect_recognition(self):
        write(exercise_score(chords=True), self.source)
        with self.assertRaisesRegex(ValueError, "alternating LH eighths"):
            smoke_pdf.verify_rasterized(self.out)


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.source = write(exercise_score(), self.out / "exercise.musicxml")
        run_artifacts.raw_export_path(self.source).write_bytes(b"raw")
        self.summary = {
            "outcome": "success", "simplifier": "music21", "mode": "local",
            "input": {"path": str(self.source)},
        }
        self.validation = {"status": "passed"}
        self.report = {"measuresChanged": 4}
        self.simplified = run_artifacts.artifact_path(self.out, "exercise", "simplified_musicxml")
        write(exercise_score(chords=True), self.simplified)
        self.renderer_input = self.out / f"{self.simplified.stem}.MuseScore.musicxml"
        write(exercise_score(chords=True), self.renderer_input)
        self.pdf = self.renderer_input.with_suffix(".pdf")
        self.write_pdf(pages=1)

    def write_pdf(self, pages):
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=200, height=200)
        with self.pdf.open("wb") as handle:
            writer.write(handle)

    def verify(self):
        (self.out / run_artifacts.RUN_SUMMARY_FILENAME).write_text(json.dumps(self.summary))
        (self.out / run_artifacts.SOURCE_VALIDATION_FILENAME).write_text(json.dumps(self.validation))
        run_artifacts.artifact_path(self.out, "exercise", "simplification_report").write_text(json.dumps(self.report))
        smoke_pdf.verify(self.out)

    def test_a_complete_run_passes(self):
        self.verify()

    def test_a_source_outside_the_run_directory_is_rejected_even_via_dotdot(self):
        outside = self.out.parent / f"{self.out.name}-outside"
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside)
        elsewhere = write(exercise_score(), outside / "exercise.musicxml")
        run_artifacts.raw_export_path(elsewhere).write_bytes(b"raw")
        self.summary["input"]["path"] = str(self.out / ".." / outside.name / "exercise.musicxml")
        with self.assertRaisesRegex(ValueError, "Missing Audiveris export"):
            self.verify()

    def test_a_failed_or_remote_run_is_rejected(self):
        for field, value in (("outcome", "failure"), ("simplifier", "ai"), ("mode", "remote")):
            with self.subTest(field):
                self.summary[field] = value
                with self.assertRaisesRegex(ValueError, "successful local music21 run"):
                    self.verify()
                self.summary[field] = {"outcome": "success", "simplifier": "music21", "mode": "local"}[field]

    def test_a_missing_raw_backup_is_rejected(self):
        run_artifacts.raw_export_path(self.source).unlink()
        with self.assertRaisesRegex(ValueError, "raw backup"):
            self.verify()

    def test_a_source_outside_the_run_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            moved = Path(elsewhere) / self.source.name
            shutil.copy(self.source, moved)
            run_artifacts.raw_export_path(moved).write_bytes(b"raw")
            self.summary["input"]["path"] = str(moved)
            with self.assertRaisesRegex(ValueError, "raw backup"):
                self.verify()

    def test_source_validation_that_did_not_pass_is_rejected(self):
        self.validation["status"] = "blocked"
        with self.assertRaisesRegex(ValueError, "clean source"):
            self.verify()

    def test_a_run_that_did_not_change_every_bar_is_rejected(self):
        self.report["measuresChanged"] = 3
        with self.assertRaisesRegex(ValueError, "four changed bars"):
            self.verify()

    def test_the_original_score_reaching_the_renderer_is_rejected(self):
        write(exercise_score(), self.renderer_input)
        with self.assertRaisesRegex(ValueError, "expected 16 LH quarter chords"):
            self.verify()

    def test_a_missing_renderer_input_is_rejected(self):
        self.renderer_input.unlink()
        with self.assertRaisesRegex(Exception, "Failed to load score"):
            self.verify()

    def test_an_unreadable_or_empty_pdf_is_rejected(self):
        self.pdf.write_bytes(b"not a pdf")
        with self.assertRaises(PdfReadError):
            self.verify()
        self.write_pdf(pages=0)
        with self.assertRaisesRegex(ValueError, "No pages"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
