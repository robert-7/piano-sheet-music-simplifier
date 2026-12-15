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
from src.piano_learning.utils import metadata_utils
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

    def test_compressed_polyphonic_score_passes_after_meter_change(self):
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
        for left, right, mismatch in [
            (labels, labels, None),
            (labels, [0, 1, 1, 2], ("L", "R", 3, "1", "2")),
            ([0, 1, 1, 2], labels, ("R", "L", 3, "1", "2")),
            (labels, [0, 1, 2, 1], ("L", "R", 5, None, "2")),
            (labels, [0, 1, 3, 1, 2], ("L", "R", 3, "3", "2")),
        ]:
            with self.subTest(left=left, right=right):
                self.source.write_text(
                    "<score-partwise>" + part("R", left) + part("L", right) + "</score-partwise>"
                )
                report = source_validation.check_source(self.source)
                if mismatch is None:
                    self.assertEqual(report["status"], "passed")
                    continue
                (issue,) = report["findings"]
                self.assertEqual(issue["rule"], "measure_sequence_mismatch")
                self.assertEqual(report["status"], "review")
                self.assertEqual(
                    tuple(
                        issue[k]
                        for k in ("part", "referencePart", "measureIndex", "measure", "referenceMeasure")
                    ),
                    mismatch,
                )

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

    def test_cli_blocks_before_analysis_or_plan_application(self):
        original = (Path(__file__).parent / "data" / "omr_overfull_bar.musicxml").read_bytes()
        self.source.write_bytes(original)
        for args in [
            ["generate_simplified_musicxml", str(self.source), "--simplifier", "openai"],
            ["generate_simplified_pdf", "--musicxml_path", str(self.source)],
            ["generate_simplified_pdf", "--pdf_path", "input.pdf"],
            ["apply_simplification_plan", str(self.source), "missing.json"],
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
                self.assertEqual(summary["validation"]["status"], "error")
                if args[0] == "apply_simplification_plan":
                    self.assertEqual(summary["stage"], "apply_plan")
                else:
                    self.assertEqual(summary["simplifier"], "openai" if "openai" in args else "music21")
                if "--pdf_path" in args:
                    self.assertEqual(summary["input"]["path"], "input.pdf")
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

    def inspect_bars(self, bars):
        self.source.write_text(score(bars))
        return source_validation.check_source(self.source)

    def test_chord_voice_inheritance_and_cross_staff_notes(self):
        anchor = TREBLE.replace("<voice>1", "<voice>2")
        for voice, staff in [("", 1), ("<voice>2</voice>", 2), ("", 2)]:
            with self.subTest(voice=voice, staff=staff):
                member = TREBLE.replace("<note>", "<note><chord/>").replace(
                    "<voice>1</voice>", f"{voice}<staff>{staff}</staff>"
                )
                result = self.inspect_bars(f"<measure>{METER}{anchor}{member}{BASS}</measure>")
                self.assertEqual(result["status"], "passed")
        long_member = anchor.replace("<note>", "<note><chord/>").replace(">6<", ">7<")
        result = self.inspect_bars(f"<measure>{METER}{anchor}{long_member}{BASS}</measure>")
        self.assertEqual(result["ruleCounts"], {"overfull_measure": 1})

    def test_meter_and_pickup_boundaries(self):
        short = TREBLE.replace(">6<", ">2<")
        free = METER.replace("<beats>3</beats>", "<senza-misura/>").replace("<beat-type>4</beat-type>", "")
        compound = METER.replace(">3<", ">3+2<").replace(">4<", ">8<")
        split = METER.replace("<time>", '<time number="1">').replace(
            "</time>", '</time><time number="2"><beats>2</beats><beat-type>4</beat-type></time>'
        )
        for bars, rule in [
            (f"<measure>{METER}{short}</measure>", None),
            (f"<measure>{METER}{TREBLE}</measure>", "missing_staff_events"),
            (f"<measure>{METER}{TREBLE}{BASS}</measure><measure>{short}</measure>", "missing_staff_events"),
            (f'<measure implicit="yes">{METER}{TREBLE}</measure>', None),
            (f"<measure>{free}{TREBLE}{TREBLE}{BASS}</measure>", None),
            (f'<measure non-controlling="yes">{METER}{TREBLE}{TREBLE}{BASS}</measure>', None),
            (f"<measure>{compound}{TREBLE}{BASS}</measure>", "overfull_measure"),
            (f"<measure>{split}{TREBLE}{BASS}</measure>", "overfull_measure"),
            (
                f"<measure>{METER}{TREBLE}<backup><duration>6</duration></backup><forward><duration>6</duration><staff>2</staff></forward></measure>",
                None,
            ),
        ]:
            with self.subTest(bars=bars):
                result = self.inspect_bars(bars)
                self.assertEqual(set(result["ruleCounts"]), {rule} if rule else set())
                if compound in bars:
                    self.assertEqual(result["findings"][0]["expectedQuarterLengths"], 2.5)
                if split in bars:
                    self.assertEqual(result["findings"][0]["staff"], 2)

    def test_unmetered_namespaced_input_is_reported(self):
        self.source.write_text(
            score(
                "<measure><attributes><divisions>1</divisions></attributes>" + TREBLE + "</measure>"
            ).replace("<score-partwise>", '<score-partwise xmlns="urn:test">')
        )
        with self.assertLogs(source_validation.logger, level="INFO") as logs:
            validate_source(self.source, self.out, "music21")
        self.assertEqual(self.report()["measuresWithoutMeter"], 1)
        self.assertIn("without meter", " ".join(logs.output))

    def test_located_attribute_errors(self):
        for xml, field in [
            (METER.replace(">2</staves>", ">500</staves>"), "staves"),
            (METER.replace("<time>", '<time number="x">'), "time number"),
            (METER.replace("<beats>3</beats>", ""), "beats"),
            (METER + TREBLE.replace("</note>", "<staff>x</staff></note>"), "staff"),
            (TREBLE, "divisions"),
        ]:
            with self.subTest(field=field):
                result = self.inspect_bars(f'<measure number="5">{xml}</measure>')
                self.assertTrue(result["validationAborted"])
                (issue,) = result["findings"]
                self.assertEqual((issue["part"], issue["measure"]), ("P1", "5"))
                self.assertIn(field, issue["detail"])

    def test_report_retains_errors_after_review_limit(self):
        bars = f'<measure number="1">{METER}{TREBLE}</measure>' * 10
        self.source.write_text(
            score(bars + f'<measure number="11">{TREBLE}{TREBLE}{BASS}</measure>').replace(
                'id="P1"', 'id="P1&#10;' + "x" * 1024 + '"'
            )
        )
        with (
            mock.patch.object(source_validation, "MAX_FINDINGS", 3),
            self.assertRaises(source_validation.SourceValidationError) as caught,
        ):
            validate_source(self.source, self.out, "music21")
        report = self.report()
        self.assertEqual(report["schemaVersion"], 1)
        self.assertEqual(report["findingCount"], 12)
        self.assertTrue(report["truncated"])
        self.assertEqual(report["counts"], {"review": 10, "error": 2})
        self.assertEqual(len(report["findings"]), 3)
        message = str(caught.exception)
        self.assertIn("12 findings", message)
        self.assertIn("observed 6.0, expected 3.0", message)
        self.assertNotIn("\n", message)
        self.assertNotIn("x" * 129, message)

    def test_broken_mxl_creates_a_report(self):
        path = self.source.with_suffix(".mxl")
        for member in ["", 'full-path="missing.xml"']:
            with ZipFile(path, "w") as archive:
                archive.writestr(
                    "META-INF/container.xml",
                    f"<container><rootfiles><rootfile {member}/></rootfiles></container>",
                )
            with self.assertRaises(source_validation.SourceValidationError):
                validate_source(path, self.out, "music21")
            self.assertTrue(self.report()["validationAborted"])
        for error in (source_validation.zlib.error("bad compressed data"), EOFError()):
            with (
                mock.patch.object(ZipFile, "open", side_effect=error),
                self.assertRaisesRegex(ValueError, "unreadable_source"),
            ):
                validate_source(path, self.out, "music21")
            self.assertEqual(self.report()["status"], "error")

    def test_standalone_conversion_preserves_reviewable_export(self):
        original = (Path(__file__).parent / "data" / "omr_overfull_bar.musicxml").read_bytes()
        self.source.write_bytes(original)
        result = audiveris.ConversionResult(
            outputs=[self.source], log_path=self.out / "log", workspace=self.out
        )
        with (
            mock.patch.object(
                sys, "argv", ["main.py", "--out-dir", str(self.out), "convert_pdf_to_musicxml", "Song.pdf"]
            ),
            mock.patch.object(main.logging, "FileHandler"),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(audiveris, "convert_pdf_to_musicxml", return_value=result),
            mock.patch.object(metadata_utils, "read_pdf_metadata", return_value=("Song", None)),
            self.assertLogs(source_validation.logger, level="WARNING"),
        ):
            main.main()
        self.assertEqual(self.report()["status"], "error")
        self.assertEqual((self.out / "input.xml.raw").read_bytes(), original)
        self.assertIn("Song", self.source.read_text())

    def test_manual_prompts_index_validation(self):
        from tests import fixtures

        fixtures.two_measure_broken_arpeggio_score().write("musicxml", fp=str(self.source))
        ai.generate_chatgpt_prompts_for_simplified_musicxml(str(self.source), self.out)
        summary = json.loads((self.out / "run_summary.json").read_text())
        self.assertIn(
            dict(role="source_validation", file="source_validation_report.json", exists=True),
            summary["artifacts"],
        )
