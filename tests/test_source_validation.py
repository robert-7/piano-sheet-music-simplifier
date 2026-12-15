import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from zipfile import ZIP_DEFLATED
from zipfile import ZipFile

import main
from src.piano_learning.commands import generate_analysis_of_musicxml as analysis
from src.piano_learning.commands import generate_simplified_musicxml_using_ai as ai
from src.piano_learning.commands import generate_simplified_musicxml_using_music21 as local
from src.piano_learning.utils import audiveris
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils import source_validation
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
            artifact_roles=["source_validation"],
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

    def test_measure_alignment(self):
        def part(name, labels):
            bars = "".join(f'<measure number="{n}">{METER}{TREBLE}{BASS}</measure>' for n in labels)
            return f'<part id="{name}">{bars}</part>'

        labels = [0, 1, 2, 1, 2]
        for other in [labels, [0, 1, 1, 2], [0, 1, 2, 1], [0, 1, 3, 1, 2]]:
            with self.subTest(other=other):
                self.source.write_text(
                    "<score-partwise>" + part("R", labels) + part("L", other) + "</score-partwise>"
                )
                if labels == other:
                    validate_source(self.source, self.out, "music21")
                else:
                    with self.assertRaisesRegex(ValueError, "measure_sequence_mismatch"):
                        validate_source(self.source, self.out, "music21")
                    (issue,) = self.report()["findings"]
                    self.assertEqual(issue["part"], "L")
                    self.assertEqual(issue["measureIndex"], 5 if len(other) == 4 and other[2] == 2 else 3)

    def test_chord_requires_an_anchor_in_the_same_voice(self):
        chord = TREBLE.replace("<note>", "<note><chord/>")
        for prefix in [
            "",
            TREBLE + "<backup><duration>6</duration></backup>",
            TREBLE.replace("<voice>1", "<voice>2"),
            "<forward><duration>1</duration></forward>",
        ]:
            with self.subTest(prefix=prefix):
                self.source.write_text(score(f'<measure number="2">{METER}{prefix}{chord}{BASS}</measure>'))
                with self.assertRaisesRegex(ValueError, "orphan_chord"):
                    validate_source(self.source, self.out, "music21")

    def test_direct_commands_stop_before_analysis_or_loading(self):
        for command in [
            ai.generate_simplified_musicxml,
            ai.generate_chatgpt_prompts_for_simplified_musicxml,
            analysis.generate_analysis_of_musicxml,
            local.generate_simplified_musicxml_using_music21,
        ]:
            with self.subTest(command=command.__name__), tempfile.TemporaryDirectory() as tmp:
                with (
                    mock.patch.object(analysis, "build_analysis_bundle") as build,
                    mock.patch.object(local.score_utils, "load_score") as load,
                    self.assertRaisesRegex(ValueError, "overfull_measure"),
                ):
                    command(str(Path(__file__).parent / "data" / "omr_bar_overshoot.musicxml"), Path(tmp))
                build.assert_not_called()
                load.assert_not_called()

    def test_cli_blocks_before_backend_or_metadata_backfill(self):
        original = (Path(__file__).parent / "data" / "omr_overfull_bar.musicxml").read_bytes()
        self.source.write_bytes(original)
        for args in [
            ["generate_simplified_musicxml", str(self.source), "--simplifier", "openai"],
            ["generate_simplified_pdf", "--musicxml_path", str(self.source)],
            ["generate_simplified_pdf", "--pdf_path", "input.pdf"],
        ]:
            with self.subTest(args=args), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                export = out / "scan.xml"
                if "--pdf_path" in args:
                    export.write_bytes(original)
                result = audiveris.ConversionResult(outputs=[export], log_path=out / "log", workspace=out)
                with (
                    mock.patch.object(sys, "argv", ["main.py", "--out-dir", tmp, *args]),
                    mock.patch.object(main.logging, "basicConfig"),
                    mock.patch.object(main.logging, "FileHandler"),
                    mock.patch.object(audiveris, "convert_pdf_to_musicxml", return_value=result),
                    mock.patch.object(analysis, "build_analysis_bundle") as build,
                    mock.patch.object(local.score_utils, "load_score") as load,
                    self.assertRaises(SystemExit if args[0] == "generate_simplified_pdf" else ValueError),
                ):
                    main.main()
                build.assert_not_called()
                load.assert_not_called()
                self.assertEqual(self.source.read_bytes(), original)
                self.assertFalse(list(out.glob("*_simplified.musicxml")))
                self.assertFalse(list(out.glob("*.pdf")))
                report = json.loads((out / "source_validation_report.json").read_text())
                self.assertEqual(report["findings"][0]["rule"], "overfull_measure")
                summary = json.loads((out / "run_summary.json").read_text())
                self.assertEqual(summary["outcome"], "failed")
                self.assertEqual(summary["simplifier"], "openai" if "openai" in args else "music21")
                self.assertEqual(summary["artifacts"][0]["file"], "source_validation_report.json")
                if "--pdf_path" in args:
                    self.assertEqual((out / "scan.xml.raw").read_bytes(), original)

    def test_invalid_duration_keeps_location_and_resumes_at_next_measure(self):
        for value in ["0", "-1", "1e10", "2/3", "9" * 33]:
            with self.subTest(value=value):
                bad = BASS.replace("<duration>6</duration><voice>5", f"<duration>{value}</duration><voice>5")
                self.source.write_text(
                    score(
                        f'<measure number="42">{METER}{TREBLE}{bad}</measure>'
                        f'<measure number="43">{TREBLE}{TREBLE}{BASS}</measure>'
                    )
                )
                with self.assertRaisesRegex(ValueError, "measure 42"):
                    validate_source(self.source, self.out, "music21")
                issues = self.report()["findings"]
                self.assertEqual(issues[0]["rule"], "invalid_duration")
                self.assertEqual(
                    [issues[0][k] for k in ("part", "measure", "measureIndex", "staff", "voice", "observed")],
                    ["P1", "42", 1, 2, "5", value],
                )
                self.assertEqual(issues[1]["measure"], "43")

    def test_limits_for_plain_xml_archive_and_decompressed_members(self):
        xml = score(f'<measure number="1">{METER}{TREBLE}{BASS}</measure>') + " " * 4096
        self.source.write_text(xml)
        mxl = self.source.with_suffix(".mxl")
        with ZipFile(mxl, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>',
            )
            archive.writestr("score.xml", xml)
        self.assertLess(mxl.stat().st_size, 1024)
        for path, limit, manifest, reason in [
            (self.source, 1024, 128, "Source exceeds"),
            (mxl, 32, 128, "Source exceeds"),
            (mxl, 1024, 32, "XML exceeds"),
            (mxl, 1024, 128, "XML exceeds"),
        ]:
            with (
                self.subTest(path=path, limit=limit, manifest=manifest),
                mock.patch.object(source_validation, "MAX_SCORE_BYTES", limit),
                mock.patch.object(source_validation, "MAX_MANIFEST_BYTES", manifest),
                self.assertRaisesRegex(ValueError, reason),
            ):
                validate_source(path, self.out, "music21")

    def test_summary_only_indexes_requested_reports(self):
        self.source.write_text(score(f'<measure number="1">{METER}{TREBLE}{BASS}</measure>'))
        validate_source(self.source, self.out, "music21")
        for roles in [[], ["source_validation"]]:
            summary = run_artifacts.build_run_summary(
                input_source="musicxml",
                input_path=f"{self.out}/./input.xml",
                stem="input",
                simplifier="music21",
                outcome="success",
                out_dir=self.out,
                artifact_roles=roles,
            )
            self.assertEqual([a["role"] for a in summary["artifacts"]], roles)
            for entry in summary["artifacts"]:
                self.assertTrue(entry["exists"])
                self.assertEqual(entry["file"], run_artifacts.artifact_filename("input", entry["role"]))
