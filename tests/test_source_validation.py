import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

import main
from src.piano_learning.utils import audiveris
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils.source_validation import validate_source

METER = """<attributes><divisions>2</divisions><time><beats>3</beats>
<beat-type>4</beat-type></time><staves>2</staves></attributes>"""
TREBLE = "<note><pitch><step>C</step><octave>4</octave></pitch><duration>6</duration><voice>1</voice></note>"
BASS = """<backup><duration>6</duration></backup><note><rest measure="yes"/>
<duration>6</duration><voice>5</voice><staff>2</staff></note>"""


def score(bars):
    return f'<score-partwise><part id="P1">{bars}</part></score-partwise>'


class SourceValidationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        self.source = self.out / "input.xml"

    def report(self):
        return json.loads((self.out / "source_validation_report.json").read_text())

    def test_parallel_voices_pickup_chord_grace_and_meter_change(self):
        bars = f"""<measure number="0" implicit="yes">{METER}<forward><duration>1</duration></forward></measure>
        <measure number="1"><note><grace/><pitch><step>D</step><octave>4</octave></pitch></note>
        {TREBLE}{TREBLE.replace('<note>', '<note><chord/>')}{BASS}</measure>
        <measure number="2"><attributes><divisions>3</divisions><time><beats>2</beats>
        <beat-type>4</beat-type></time></attributes>{TREBLE}{BASS}</measure>"""
        with ZipFile(self.source.with_suffix(".mxl"), "w") as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>',
            )
            archive.writestr("score.xml", score(bars))
        path = self.source.with_suffix(".mxl")
        validate_source(path, self.out, "music21")
        self.assertEqual(self.report()["status"], "passed")
        summary = run_artifacts.build_run_summary(
            input_source="musicxml",
            input_path=str(path),
            stem=path.stem,
            simplifier="music21",
            outcome="success",
            out_dir=self.out,
        )
        self.assertEqual(summary["artifacts"][0]["file"], "source_validation_report.json")

    def test_review_missing_staff_but_allow_written_rest(self):
        self.source.write_text(
            score(
                f'<measure number="1">{METER}{TREBLE}{BASS}</measure>'
                f'<measure number="2">{TREBLE}</measure>'
            )
        )
        with self.assertRaisesRegex(ValueError, "missing_staff_events"):
            validate_source(self.source, self.out, "music21")
        self.assertEqual(self.report()["status"], "review")
        self.assertEqual(
            self.report()["findings"],
            [
                dict(
                    part="P1",
                    measure="2",
                    measureIndex=2,
                    staff=2,
                    severity="review",
                    rule="missing_staff_events",
                )
            ],
        )

    def test_inherited_meter_and_repeated_measure_numbers(self):
        self.source.write_text(
            score(
                f'<measure number="1">{METER}{TREBLE}{BASS}</measure>'
                f'<measure number="1">{TREBLE}{BASS}<forward><duration>1</duration><voice>5</voice><staff>2</staff></forward></measure>'
            )
        )
        with self.assertRaisesRegex(ValueError, "overfull_measure"):
            validate_source(self.source, self.out, "music21")
        (finding,) = self.report()["findings"]
        self.assertEqual((finding["measureIndex"], finding["voice"], finding["staff"]), (2, "5", 2))
        self.assertEqual((finding["expectedQuarterLengths"], finding["observedQuarterLengths"]), (3, 3.5))

    def test_invalid_files_are_reported(self):
        for xml, rule in [
            ("<broken", "unreadable_source"),
            ("<other/>", "invalid_musicxml"),
            (
                score(f"<measure>{METER}<backup><duration>1</duration></backup></measure>"),
                "backup_before_start",
            ),
        ]:
            with self.subTest(xml=xml):
                self.source.write_text(xml)
                with self.assertRaisesRegex(ValueError, rule):
                    validate_source(self.source, self.out, "music21")
                self.assertEqual(self.report()["status"], "error")

    def test_cli_blocks_before_backend_or_metadata_backfill(self):
        original = (Path(__file__).parent / "data" / "omr_overfull_bar.musicxml").read_bytes()
        self.source.write_bytes(original)
        result = audiveris.ConversionResult(
            outputs=[self.source], log_path=self.out / "log", workspace=self.out
        )
        for args in [
            ["generate_simplified_musicxml", str(self.source), "--simplifier", "openai"],
            ["generate_simplified_pdf", "--musicxml_path", str(self.source)],
            ["generate_simplified_pdf", "--pdf_path", "input.pdf"],
        ]:
            with (
                self.subTest(args=args),
                mock.patch.object(sys, "argv", ["main.py", "--out-dir", str(self.out), *args]),
                mock.patch.object(main.logging, "basicConfig"),
                mock.patch.object(main.logging, "FileHandler"),
                mock.patch.object(audiveris, "convert_pdf_to_musicxml", return_value=result),
                mock.patch.object(main, "run_simplification_backend") as backend,
                self.assertRaises(SystemExit if args[0] == "generate_simplified_pdf" else ValueError),
            ):
                main.main()
            backend.assert_not_called()
            self.assertEqual(self.source.read_bytes(), original)
            self.assertFalse(list(self.out.glob("*_simplified.musicxml")))
            self.assertFalse(list(self.out.glob("*.pdf")))
            self.assertEqual(self.report()["status"], "error")
            summary = json.loads((self.out / "run_summary.json").read_text())
            self.assertEqual(summary["outcome"], "failed")
            self.assertEqual(summary["artifacts"][0]["file"], "source_validation_report.json")
        self.assertEqual((self.out / "input.xml.raw").read_bytes(), original)
