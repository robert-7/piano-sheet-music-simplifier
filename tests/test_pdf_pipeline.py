import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from music21.converter import museScore
from pypdf import PdfWriter

import main
from src.piano_learning.commands import convert_musicxml_to_pdf
from src.piano_learning.commands import convert_pdf_to_musicxml
from src.piano_learning.commands import generate_simplified_musicxml_using_ai as ai
from src.piano_learning.utils import musicxml_rewriter
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils import simplification_plan
from src.piano_learning.utils import simplification_report
from tests import fixtures
from tests.source_fixtures import BASS
from tests.source_fixtures import METER
from tests.source_fixtures import score
from tests.source_fixtures import TREBLE


class PdfPipelineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "Song.musicxml"
        fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(self.source))
        self.out = self.source.parent / "out"
        self.xml = self.out / "Song_simplified.musicxml"
        self.pdf = self.out / "Song_simplified.MuseScore.pdf"
        self.argv = [main.__file__, "--out-dir", str(self.out), "generate_simplified_pdf",
                     "--musicxml_path", str(self.source)]

    def read(self, name="run_summary.json"):
        return json.loads((self.out / name).read_text(encoding="utf-8"))

    def test_malformed_input_exits_nonzero_with_context(self):
        self.source.write_text("invalid musicxml", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, *self.argv], capture_output=True, text=True, timeout=120, cwd=self.source.parent
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        summary = self.read()
        self.assertEqual(summary["outcome"], "failed")
        self.assertEqual(summary["input"]["path"], str(self.source))
        self.assertEqual(summary["validation"]["status"], "error")
        log = (self.out / "piano_learning.log").read_text(encoding="utf-8")
        for detail in (str(self.source), summary["stage"], "Traceback"):
            self.assertIn(detail, log)
        self.assertFalse(self.xml.exists())
        self.assertNotIn("repair_musicxml", result.stderr)

    def run_cli(self, *, duration=None, success=False):
        argv = self.argv.copy()
        if duration is not None:
            argv.extend(["--simplifier", "openai"])
            plan = {
                "schemaVersion": simplification_plan.PLAN_SCHEMA_VERSION,
                "scope": simplification_plan.PLAN_SCOPE,
                "measures": [
                    {"number": 1, "texture": "singleBass",
                     "events": [{"offset": 0, "duration": duration, "pitches": ["C2"]}]},
                    {"number": 2, "texture": "preserve"},
                ],
            }
            self.enterContext(mock.patch.object(
                ai.openai_utils, "run_openai_response_in_background", return_value=(json.dumps(plan), "")
            ))
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(main.logging, "FileHandler"),
        ):
            if success:
                main.main()
            else:
                with self.assertRaises(SystemExit) as raised, self.assertLogs(level="ERROR") as logs:
                    main.main()
                self.assertEqual(raised.exception.code, 1)
                self.assertIn(str(self.source), "\n".join(logs.output))
        summary = self.read()
        self.assertEqual(summary["outcome"], "success" if success else "failed")
        if duration is not None:
            self.assertEqual(summary["validation"], self.read("Song_validation_report.json"))
        return summary

    @mock.patch.object(convert_musicxml_to_pdf, "convert_musicxml_to_pdf")
    def test_short_plan_fails_timing_before_rewrite(self, render):
        with mock.patch.object(musicxml_rewriter, "write_simplified_musicxml_from_plan") as rewrite:
            summary = self.run_cli(duration=3)
        report = summary["validation"]
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["planShape"], "passed")
        self.assertEqual(report["sourceTiming"], "failed")
        self.assertIn("full source duration 4.0", report["error"])
        self.assertEqual(summary["stage"], "source_timing")
        self.assertEqual(summary["export"], "not_run")
        self.assertEqual(summary["render"], "not_run")
        self.assertFalse((self.out / "Song_simplification_plan.json").exists())
        rewrite.assert_not_called()
        render.assert_not_called()

    @mock.patch.object(convert_musicxml_to_pdf, "convert_musicxml_to_pdf")
    def test_export_failure_does_not_invalidate_plan_or_render(self, render):
        with mock.patch.object(musicxml_rewriter, "validate_musicxml_against_source", side_effect=ValueError("RH changed")):
            summary = self.run_cli(duration=4)
        self.assertEqual(summary["stage"], "export")
        self.assertEqual(summary["validation"]["sourceTiming"], "passed")
        self.assertEqual(summary["export"], "failed")
        self.assertEqual(summary["render"], "not_run")
        self.assertFalse(self.xml.exists())
        render.assert_not_called()

    def test_conversion_failure_replaces_stale_summary(self):
        self.out.mkdir()
        (self.out / "run_summary.json").write_text('{"outcome": "success", "model": "old"}')
        self.source = self.source.with_suffix(".pdf")
        self.argv[-2:] = ["--pdf_path", str(self.source)]
        with mock.patch.object(convert_pdf_to_musicxml, "convert_pdf_to_musicxml", side_effect=RuntimeError("OMR")):
            summary = self.run_cli()
        self.assertEqual(summary["stage"], "conversion")
        self.assertEqual(summary["input"]["path"], str(self.source))
        self.assertIsNone(summary["model"])
        self.assertEqual(summary["export"], "not_run")
        self.assertEqual(summary["render"], "not_run")

    def test_blocked_pdf_suggests_repair_of_the_actual_export(self):
        self.out = self.source.parent / "blocked run"
        self.out.mkdir()
        existing_repair = self.out.resolve().with_name("blocked run-repair")
        export = self.out / "Pianist's score.xml"
        self.argv = [main.__file__, "--out-dir", str(self.out), "generate_simplified_pdf",
                     "--pdf_path", str(self.source.with_suffix(".pdf"))]
        for events, status, rule, backend in (
            (TREBLE, "review", "missing_staff_events", "music21"),
            (TREBLE + TREBLE + BASS, "error", "overfull_measure", "openai"),
        ):
            with self.subTest(status=status, backend=backend):
                expected_repair = existing_repair
                if status == "error":
                    existing_repair.mkdir()
                    expected_repair = self.out.resolve().with_name("blocked run-repair-2")
                argv = [*self.argv, "--simplifier", backend]
                export.write_text(score(f'<measure number="1">{METER}{events}</measure>'), encoding="utf-8")
                result = convert_pdf_to_musicxml.audiveris.ConversionResult(
                    outputs=[export], log_path=self.out / "audiveris.log", workspace=self.out
                )
                with (
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(main.logging, "basicConfig"),
                    mock.patch.object(main.logging, "FileHandler"),
                    mock.patch.object(convert_pdf_to_musicxml.audiveris, "convert_pdf_to_musicxml", return_value=result),
                    mock.patch.object(main, "run_simplification_backend") as simplify,
                    mock.patch.object(convert_musicxml_to_pdf, "convert_musicxml_to_pdf") as render,
                    self.assertLogs(level="WARNING") as logs,
                    self.assertRaises(SystemExit) as raised,
                ):
                    main.main()
                self.assertEqual(raised.exception.code, 1)
                simplify.assert_not_called()
                render.assert_not_called()
                message = "\n".join(logs.output)
                self.assertIn(rule, message)
                self.assertIn("source_validation_report.json", message)
                commands = [line for line in message.splitlines() if line.startswith("python3 main.py ")]
                self.assertEqual(len(commands), 1, message)
                tokens = shlex.split(commands[0])
                args = main.build_parser().parse_args(tokens[2:])
                self.assertEqual(args.command, "repair_musicxml")
                self.assertEqual(args.musicxml_path, export.resolve())
                self.assertEqual(args.out_dir, expected_repair)
                self.assertFalse(args.out_dir.exists())
                self.assertIn("generate_simplified_pdf --musicxml_path", message)
                self.assertEqual(self.read("source_validation_report.json")["status"], status)
                summary = self.read()
                self.assertEqual(summary["outcome"], "failed")
                self.assertEqual(summary["stage"], "conversion")
                self.assertEqual(summary["simplifier"], backend)
                self.assertEqual(summary["validation"]["status"], status)
                self.assertEqual(summary["export"], "not_run")
                self.assertEqual(summary["render"], "not_run")
                self.assertEqual(export.with_suffix(".xml.raw").read_bytes(), export.read_bytes())

    def test_no_repair_suggestion_when_musicxml_source_is_blocked(self):
        self.source.write_text(score(f'<measure number="1">{METER}{TREBLE + TREBLE + BASS}</measure>'), encoding="utf-8")
        with (
            mock.patch.object(sys, "argv", self.argv),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(main.logging, "FileHandler"),
            self.assertLogs(level="WARNING") as logs,
            self.assertRaises(SystemExit) as raised,
        ):
            main.main()
        self.assertEqual(raised.exception.code, 1)
        message = "\n".join(logs.output)
        self.assertIn("overfull_measure", message)
        self.assertNotIn("repair_musicxml", message)
        self.assertEqual(self.read("source_validation_report.json")["status"], "error")

    def test_no_repair_suggestion_when_audiveris_fails(self):
        self.argv[-2:] = ["--pdf_path", str(self.source.with_suffix(".pdf"))]
        with (
            mock.patch.object(sys, "argv", self.argv),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(main.logging, "FileHandler"),
            mock.patch.object(convert_pdf_to_musicxml.audiveris, "convert_pdf_to_musicxml", side_effect=RuntimeError("OMR")),
            self.assertLogs(level="WARNING") as logs,
            self.assertRaises(SystemExit) as raised,
        ):
            main.main()
        self.assertEqual(raised.exception.code, 1)
        self.assertNotIn("repair_musicxml", "\n".join(logs.output))
        self.assertEqual(self.read()["stage"], "conversion")
        self.assertFalse((self.out / "source_validation_report.json").exists())

    def test_missing_renderer_output_for_pdf_input(self):
        recognized = self.source
        self.source = self.source.with_name("Original.pdf")
        self.argv[-2:] = ["--pdf_path", str(self.source)]
        with (
            mock.patch.object(convert_pdf_to_musicxml, "convert_pdf_to_musicxml", return_value=recognized),
            mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf", return_value=self.pdf),
        ):
            summary = self.run_cli()
        self.assertEqual(summary["input"]["path"], str(recognized))
        self.assertEqual(summary["pdfPath"], str(self.source))
        self.assertEqual(summary["render"], "failed")
        self.assertEqual(summary["export"], "passed")

    def test_local_export_failure_keeps_previous_output(self):
        self.out.mkdir()
        self.xml.write_bytes(b"previous score")
        with (
            mock.patch.object(musicxml_rewriter, "validate_musicxml_against_source", side_effect=ValueError("RH changed")),
            mock.patch.object(convert_musicxml_to_pdf, "convert_musicxml_to_pdf") as render,
        ):
            summary = self.run_cli()
        self.assertEqual(summary["stage"], "export")
        self.assertEqual(summary["export"], "failed")
        self.assertEqual(summary["render"], "not_run")
        self.assertEqual(self.xml.read_bytes(), b"previous score")
        render.assert_not_called()

    def run_with_renderer(self, renderer, *, success=False):
        # Exercise music21's real intermediate MusicXML export without changing user settings.
        backend = convert_musicxml_to_pdf.musescore
        with (
            mock.patch.object(backend, "_detect_musescore", return_value=sys.executable),
            mock.patch.object(backend.environment, "UserSettings"),
            mock.patch.object(museScore, "runThroughMuseScore", side_effect=renderer) as render,
        ):
            summary = self.run_cli(success=success)
        render.assert_called_once()
        return summary

    def test_no_output_cannot_reuse_a_previous_pdf(self):
        self.out.mkdir()
        writer = PdfWriter()
        writer.add_blank_page(width=600, height=800)
        writer.write(self.pdf)
        previous = self.pdf.read_bytes()
        summary = self.run_with_renderer(lambda xml, *args, **kwargs: xml.with_suffix(".pdf"))
        self.assertEqual(summary["stage"], "render")
        self.assertEqual(summary["render"], "failed")
        self.assertEqual(summary["export"], "passed")
        self.assertEqual(self.pdf.read_bytes(), previous)
        musicxml_rewriter.validate_musicxml_against_source(self.source, self.xml)

    def test_invalid_render_preserves_previous_pdf_and_renderer_input(self):
        self.out.mkdir()
        self.pdf.write_bytes(b"previous PDF")
        sidecar = self.pdf.with_suffix(".musicxml")
        sidecar.write_bytes(b"previous renderer input")

        def render(xml, *args, **kwargs):
            pdf = xml.with_suffix(".pdf")
            pdf.write_bytes(b"%PDF-1.4 truncated")
            return pdf

        summary = self.run_with_renderer(render)
        self.assertEqual(summary["render"], "failed")
        self.assertEqual(self.pdf.read_bytes(), b"previous PDF")
        self.assertEqual(sidecar.read_bytes(), b"previous renderer input")

    def test_valid_render_replaces_pdf_and_publishes_renderer_input(self):
        self.out.mkdir()
        self.pdf.write_bytes(b"previous PDF")

        def render(xml, *args, **kwargs):
            pdf = xml.with_suffix(".pdf")
            writer = PdfWriter()
            writer.add_blank_page(width=600, height=800)
            writer.write(pdf)
            return pdf

        summary = self.run_with_renderer(render, success=True)
        self.assertEqual(summary["render"], "passed")
        self.assertTrue(self.pdf.read_bytes().startswith(b"%PDF-"))
        musicxml_rewriter.validate_musicxml_against_source(self.source, self.pdf.with_suffix(".musicxml"))
        self.assertFalse(any(path.is_dir() for path in self.out.iterdir()))

    def test_render_failure_retains_validated_score_and_highlights(self):
        with mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf",
                               side_effect=RuntimeError("renderer unavailable")):
            summary = self.run_cli()
        self.assertEqual(summary["stage"], "render")
        self.assertIn("renderer unavailable", summary["error"])
        self.assertEqual(summary["export"], "passed")
        self.assertEqual(summary["render"], "failed")
        self.assertEqual(summary["reportHighlights"]["measuresChanged"], 2)
        musicxml_rewriter.validate_musicxml_against_source(self.source, self.xml)

    def test_success_after_render(self):
        def render(*args, **kwargs):
            self.assertFalse((self.out / "run_summary.json").exists())
            self.pdf.write_bytes(b"%PDF-1.4")
            return self.pdf

        with mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf", side_effect=render):
            summary = self.run_cli(duration=4, success=True)
        self.assertEqual(summary["validation"]["status"], "passed")
        self.assertEqual(summary["export"], "passed")
        self.assertEqual(summary["render"], "passed")
        self.assertTrue(self.pdf.is_file())
        musicxml_rewriter.validate_musicxml_against_source(self.source, self.xml)

    def render_to_pdf(self, *args, **kwargs):
        self.pdf.write_bytes(b"%PDF-1.4")
        return self.pdf

    def run_main_raising(self, exception):
        with (
            mock.patch.object(sys, "argv", self.argv),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(main.logging, "FileHandler"),
            self.assertRaises(exception),
        ):
            main.main()
        return self.read()

    def test_interrupt_during_render_is_recorded_and_propagates(self):
        with mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf", side_effect=KeyboardInterrupt):
            summary = self.run_main_raising(KeyboardInterrupt)
        self.assertEqual(summary["outcome"], "failed")
        self.assertEqual(summary["stage"], "render")
        self.assertEqual(summary["export"], "passed")
        self.assertEqual(summary["render"], "failed")

    def test_interrupt_while_reporting_keeps_the_published_export_passed(self):
        with mock.patch.object(simplification_report, "build_music21_report", side_effect=KeyboardInterrupt):
            summary = self.run_main_raising(KeyboardInterrupt)
        self.assertEqual(summary["stage"], "report")
        self.assertEqual(summary["export"], "passed")
        self.assertEqual(summary["render"], "not_run")
        musicxml_rewriter.validate_musicxml_against_source(self.source, self.xml)

    def test_previous_summary_is_removed_before_the_slow_render_stage(self):
        self.out.mkdir()
        (self.out / run_artifacts.RUN_SUMMARY_FILENAME).write_text('{"outcome": "success", "model": "old"}')
        present_during_render = []

        def render(*args, **kwargs):
            present_during_render.append((self.out / run_artifacts.RUN_SUMMARY_FILENAME).exists())
            return self.render_to_pdf()

        with mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf", side_effect=render):
            summary = self.run_cli(success=True)
        self.assertEqual(present_during_render, [False])
        self.assertEqual(summary["render"], "passed")
        self.assertNotEqual(summary.get("model"), "old")

    def test_failure_to_publish_summary_does_not_leave_previous_success(self):
        self.out.mkdir()
        summary_path = self.out / run_artifacts.RUN_SUMMARY_FILENAME
        summary_path.write_text('{"outcome": "success", "model": "old"}')
        with (
            mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf", side_effect=self.render_to_pdf),
            mock.patch.object(run_artifacts, "write_run_summary", side_effect=OSError("disk full")),
            self.assertRaises(SystemExit) as raised,
            mock.patch.object(sys, "argv", self.argv),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(main.logging, "FileHandler"),
        ):
            main.main()
        self.assertEqual(raised.exception.code, 1)
        self.assertFalse(summary_path.exists())

    def test_missing_backend_summary_still_publishes_failure_after_render(self):
        build_summary = run_artifacts.build_run_summary
        calls = []

        def build_once_then_work(*args, **kwargs):
            calls.append(kwargs["outcome"])
            if len(calls) == 1:
                raise ValueError("cannot build summary")
            return build_summary(*args, **kwargs)

        with (
            mock.patch.object(convert_musicxml_to_pdf.musescore, "convert_musicxml_to_pdf", side_effect=self.render_to_pdf),
            mock.patch.object(run_artifacts, "build_run_summary", side_effect=build_once_then_work),
        ):
            summary = self.run_cli()
        self.assertEqual(summary["stage"], "summary")
        self.assertIn("Missing run summary", summary["error"])
        self.assertEqual(summary["render"], "passed")
        self.assertTrue(self.pdf.is_file())
