import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from music21 import converter

from src.piano_learning.utils.source_validation import check_source
from src.piano_learning.utils.source_validation import MAX_FINDINGS
from tests.source_fixtures import BASS
from tests.source_fixtures import METER
from tests.source_fixtures import score

REPO_ROOT = Path(__file__).resolve().parents[1]
BEGIN = '<beam number="1">begin</beam>'
LEAD = (
    "<note><pitch><step>C</step><octave>4</octave></pitch><duration>1</duration><voice>1</voice><staff>1</staff>"
    + BEGIN
    + "</note>"
)
TONE = LEAD.replace("<note>", "<note><chord/>").replace(">C<", ">E<")
END = LEAD.replace("begin", "end")
BAR = (
    '<measure number="7">'
    + METER
    + LEAD
    + TONE
    + END
    + "<forward><duration>4</duration></forward>"
    + BASS
    + "</measure>"
)


class SourceRepairTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "Song.musicxml"
        self.source.write_text(score(BAR))
        self.out = self.root / "review"
        self.candidate = self.out / "Song_candidate.musicxml"

    def run_cli(self, path, status=0, command="repair_musicxml"):
        result = subprocess.run(
            [sys.executable, "main.py", "--out-dir", str(self.out), command, str(path)],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        return result

    def read(self, name):
        return json.loads((self.out / name).read_text())

    def test_matching_duplicate_is_removed_in_a_separate_candidate(self):
        original = self.source.read_bytes()
        self.assertEqual(check_source(self.source)["ruleCounts"], {"duplicate_beam_start": 1})
        self.assertFalse(self.candidate.exists())
        self.run_cli(self.source)
        self.assertEqual(self.source.read_bytes(), original)
        expected = score(BAR.replace(TONE, TONE.replace(BEGIN, "")))
        self.assertEqual(
            ET.tostring(ET.parse(self.candidate).getroot()), ET.tostring(ET.fromstring(expected))
        )
        self.assertEqual(self.read("source_validation_report.json")["status"], "review")
        self.assertEqual(self.read("candidate_validation_report.json")["status"], "passed")
        log = self.read("source_repair.json")
        (edit,) = log["edits"]
        self.assertEqual((edit["measure"], edit["noteIndex"], edit["level"]), ("7", 2, "1"))
        self.assertEqual((edit["before"], edit["after"]), ("begin", None))
        self.assertEqual(edit["staff"], 1)
        self.assertTrue(edit["rationale"])
        self.assertFalse(log["unresolved"])
        summary = self.read("run_summary.json")
        self.assertEqual(summary["outcome"], "success")
        self.assertEqual(summary["repair"], dict(edits=1, unresolved=0, sourceStatus="review"))
        self.assertIn("Removed duplicate_beam_start at measure 7, note 2, level 1.", (self.out / "piano_learning.log").read_text())
        self.assertIn(
            dict(role="source_repair", file="source_repair.json", exists=True), summary["artifacts"]
        )
        first = self.candidate
        self.out = self.root / "second"
        self.run_cli(first)
        self.assertEqual(self.read("source_repair.json")["edits"], [])

    def test_conflicting_or_incomplete_evidence_survives(self):
        for index, chord in enumerate(
            [
                TONE.replace("begin", "end"),
                TONE.replace('number="1"', 'number="2"'),
                TONE.replace("<staff>1", "<staff>2"),
                TONE.replace("<voice>1", "<voice>2"),
                TONE.replace("<duration>1", "<duration>2"),
                TONE.replace("<chord/>", "<grace/><chord/>"),
                TONE.replace(BEGIN, BEGIN * 2),
                TONE.replace(BEGIN, '<beam fan="accel">begin</beam>'),
                TONE.replace("<duration>1</duration>", ""),
                "<backup><duration>1</duration></backup>" + TONE,
                TONE.replace("<duration>1</duration>", "<duration>x</duration>"),
                TONE.replace("<pitch><step>E</step><octave>4</octave></pitch>", "<rest/>"),
                TONE.replace("<pitch>", "<unpitched><display-step>E</display-step><display-octave>4</display-octave></unpitched><pitch>"),
                TONE.replace("</note>", "<type>quarter</type></note>"),
                TONE.replace('number="1"', 'number="9"'),
                TONE.replace(BEGIN, '<beam number="1">sideways</beam>'),
            ]
        ):
            with self.subTest(chord=chord):
                self.out = self.root / str(index)
                xml = score(BAR.replace(TONE, chord))
                self.source.write_text(xml)
                self.run_cli(self.source, 1)
                log = self.read("source_repair.json")
                self.assertEqual(log["edits"], [])
                self.assertEqual(log["ruleCounts"]["uncertain_chord_beam"], 1)
                finding = next(f for f in log["unresolved"] if f["rule"] == "uncertain_chord_beam")
                self.assertIn("grace", finding["question"])
                actual = ET.parse(self.out / "Song_candidate.musicxml").getroot()
                self.assertEqual(ET.tostring(actual), ET.tostring(ET.fromstring(xml)))

    def test_repair_does_not_clear_timing_errors_or_assume_silence(self):
        clean = BAR.replace(TONE, TONE.replace(BEGIN, ""))
        missing = clean.replace(BASS, "")
        overfull = clean.replace("<duration>4", "<duration>5").replace(
            "<backup><duration>6", "<backup><duration>7"
        )
        self.source.write_text(score(BAR + missing + overfull))
        self.run_cli(self.source, 1)
        self.assertEqual(self.read("run_summary.json")["outcome"], "failed")
        log = self.read("source_repair.json")
        self.assertEqual(len(log["edits"]), 1)
        self.assertEqual(
            [(f["measureIndex"], f["rule"]) for f in log["unresolved"]],
            [(2, "missing_staff_events"), (3, "overfull_measure")],
        )
        self.assertIn("rest", log["unresolved"][0]["question"])
        self.assertIn("grace", log["unresolved"][1]["question"])
        self.assertEqual(
            ET.tostring(ET.parse(self.candidate).getroot()),
            ET.tostring(ET.fromstring(score(clean + missing + overfull))),
        )

    def test_uncertain_candidate_blocks_simplification(self):
        self.source.write_text(score(BAR.replace(TONE, TONE.replace("begin", "continue"))))
        self.run_cli(self.source, 1)
        self.out = self.root / "simplify"
        self.run_cli(self.candidate, 1, "generate_simplified_musicxml")
        self.assertEqual(self.read("source_validation_report.json")["status"], "review")
        self.assertFalse(list(self.out.glob("*_simplified.musicxml")))
        self.assertFalse((self.out / "source_repair.json").exists())

    def test_compressed_namespaced_input_and_multiple_levels(self):
        path = self.source.with_suffix(".mxl")
        xml = score(BAR.replace(BEGIN, '<beam>begin</beam><beam number="2">begin</beam>'))
        with ZipFile(path, "w") as archive:
            archive.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="a.xml"/></rootfiles></container>',
            )
            archive.writestr("a.xml", xml.replace("<score-partwise>", '<score-partwise xmlns="urn:music">'))
        original = path.read_bytes()
        self.run_cli(path)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(ET.parse(self.candidate).getroot().tag, "{urn:music}score-partwise")
        self.assertNotIn("ns0:", self.candidate.read_text())
        self.assertEqual(check_source(self.candidate)["findingCount"], 0)
        self.assertEqual([edit["level"] for edit in self.read("source_repair.json")["edits"]], ["1", "2"])

    def test_invalid_input_has_a_log_but_no_candidate(self):
        self.source.write_text("<broken>")
        self.run_cli(self.source, 1)
        self.assertFalse(self.candidate.exists())
        self.assertEqual(self.read("source_repair.json")["ruleCounts"], {"unreadable_source": 1})
        self.assertEqual(
            self.read("run_summary.json")["validation"]["report"], "source_validation_report.json"
        )

    def test_existing_candidate_cannot_overwrite_original_through_symlink(self):
        self.out.mkdir()
        self.candidate.symlink_to(self.source)
        original = self.source.read_bytes()
        self.run_cli(self.source, 1)
        self.assertEqual(self.source.read_bytes(), original)

    def test_all_edits_are_logged_even_when_validation_is_truncated(self):
        self.source.write_text(score(BAR * (MAX_FINDINGS + 1)))
        self.run_cli(self.source)
        self.assertTrue(self.read("source_validation_report.json")["truncated"])
        edits = self.read("source_repair.json")["edits"]
        self.assertEqual(len(edits), MAX_FINDINGS + 1)
        self.assertEqual(edits[-1]["measureIndex"], MAX_FINDINGS + 1)
        self.assertEqual(check_source(self.candidate)["findingCount"], 0)

    def test_approved_candidate_preserves_events_and_can_be_simplified(self):
        bass = """<note><pitch><step>C</step><octave>3</octave></pitch>
        <duration>1</duration><voice>5</voice><staff>2</staff></note>"""
        bar = BAR.replace(BASS, "<backup><duration>6</duration></backup>" + bass * 6)
        bar = bar.replace(
            "<forward><duration>4</duration></forward>",
            "<note><rest/><duration>4</duration><voice>1</voice><staff>1</staff></note>",
        )
        part_list = '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
        self.source.write_text(score(bar).replace("<part ", part_list + "<part "))

        def events(path):
            return [
                (part.id, n.offset, n.quarterLength, tuple(p.nameWithOctave for p in n.pitches))
                for part in converter.parse(path).parts
                for n in part.flatten().notesAndRests
            ]

        self.run_cli(self.source)
        self.assertEqual(events(self.source), events(self.candidate))
        self.out = self.root / "approved"
        self.run_cli(self.candidate, 0, "generate_simplified_musicxml")
        self.assertTrue((self.out / "Song_candidate_simplified.musicxml").exists())

    def test_lead_without_matching_beam_is_not_evidence(self):
        for index, lead in enumerate([LEAD.replace(BEGIN, ""), LEAD.replace('number="1"', 'number="2"')]):
            with self.subTest(lead=lead):
                self.out = self.root / f"lead{index}"
                self.source.write_text(score(BAR.replace(LEAD, lead)))
                self.run_cli(self.source, 1)
                log = self.read("source_repair.json")
                self.assertEqual(log["edits"], [])
                self.assertEqual(log["ruleCounts"], {"uncertain_chord_beam": 1})

    def test_clean_beamed_chord_needs_no_edit(self):
        bar = BAR.replace(LEAD, END).replace(TONE, TONE.replace("begin", "end"))
        self.source.write_text(score(bar))
        self.assertEqual(check_source(self.source)["findingCount"], 0)
        self.run_cli(self.source)
        log = self.read("source_repair.json")
        self.assertEqual((log["edits"], log["unresolved"]), ([], []))

    def test_partly_matching_chord_repairs_only_the_matching_tone(self):
        conflicting = TONE.replace(">E<", ">G<").replace("begin", "end")
        self.source.write_text(score(BAR.replace(TONE, TONE + conflicting)))
        self.run_cli(self.source, 1)
        log = self.read("source_repair.json")
        self.assertEqual([edit["noteIndex"] for edit in log["edits"]], [2])
        self.assertEqual(log["ruleCounts"], {"uncertain_chord_beam": 1})

    def test_edit_after_an_aborted_scan_is_never_applied(self):
        broken = '<measure number="8"><attributes><divisions>0</divisions></attributes></measure>'
        self.source.write_text(score(BAR + broken))
        self.run_cli(self.source, 1)
        log = self.read("source_repair.json")
        self.assertEqual(log["edits"], [])
        self.assertIsNone(log["candidate"])
        self.assertFalse(self.candidate.exists())
        self.assertEqual(log["ruleCounts"], {"duplicate_beam_start": 1, "invalid_musicxml": 1})
        questions = {f["rule"]: f["question"] for f in log["unresolved"]}
        self.assertNotIn("repair_musicxml", questions["duplicate_beam_start"])
        self.assertNotIn("divisions", questions["invalid_musicxml"].replace("Which value", ""))

    def test_every_existing_artifact_blocks_a_rerun_without_changes(self):
        for name in [
            "source_validation_report.json",
            "candidate_validation_report.json",
            "source_repair.json",
            "run_summary.json",
            "Song_candidate.musicxml",
        ]:
            with self.subTest(name=name):
                self.out = self.root / name
                self.out.mkdir()
                (self.out / name).write_text("previous")
                result = self.run_cli(self.source, 1)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual((self.out / name).read_text(), "previous")
                written = {path.name for path in self.out.iterdir()} - {"piano_learning.log"}
                self.assertEqual(written, {name})

    def test_original_duplicate_blocks_simplification_and_stays_untouched(self):
        original = self.source.read_bytes()
        self.run_cli(self.source, 1, "generate_simplified_musicxml")
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(list(self.out.glob("*_simplified.musicxml")))
        self.assertEqual(self.read("source_validation_report.json")["ruleCounts"], {"duplicate_beam_start": 1})

    def test_edit_log_bounds_labels_taken_from_the_score(self):
        self.source.write_text(score(BAR.replace('number="7"', 'number="%s"' % ("9" * 5000))))
        self.run_cli(self.source)
        (edit,) = self.read("source_repair.json")["edits"]
        self.assertLessEqual(len(edit["measure"]), 128)
        self.assertLess((self.out / "source_repair.json").stat().st_size, 2000)

    def test_review_outcome_is_a_warning_with_the_first_finding_named(self):
        self.source.write_text(score(BAR.replace(TONE, TONE.replace("begin", "end"))))
        result = self.run_cli(self.source, 1)
        output = result.stdout + result.stderr
        self.assertIn("uncertain_chord_beam", output)
        self.assertIn("measure 7", output)
        self.assertNotIn("ERROR - Check", output)

    def test_decimal_durations_the_validator_accepts_are_still_repaired(self):
        self.source.write_text(score(BAR.replace("<duration>1</duration>", "<duration>1.0</duration>")))
        self.assertEqual(check_source(self.source)["ruleCounts"], {"duplicate_beam_start": 1})
        self.run_cli(self.source)
        self.assertEqual(len(self.read("source_repair.json")["edits"]), 1)
        self.assertEqual(self.read("run_summary.json")["repair"]["unresolved"], 0)

    def test_inline_markup_cannot_hide_overfull_duration(self):
        for index, markup in enumerate(("<!--split-->", "<?scan split?>")):
            with self.subTest(markup=markup):
                self.out = self.root / str(index)
                bar = BAR.replace("<duration>4</duration>", f"<duration>4{markup}0</duration>")
                self.source.write_text(score(bar))
                self.run_cli(self.source, 1)
                for filename in ("source_validation_report.json", "candidate_validation_report.json"):
                    report = self.read(filename)
                    self.assertIn("overfull_measure", report["ruleCounts"])
                    self.assertEqual(report["status"], "error")
                candidate = self.out / "Song_candidate.musicxml"
                self.assertIn(markup, candidate.read_text())
                self.assertEqual(ET.parse(candidate).findtext(".//forward/duration"), "40")

    def test_split_voice_cannot_authorize_a_beam_removal(self):
        other_voice = TONE.replace("<voice>1</voice>", "<voice>1<!--split-->2</voice>")
        self.source.write_text(score(BAR.replace(TONE, other_voice)))
        self.run_cli(self.source, 1)
        log = self.read("source_repair.json")
        self.assertEqual(log["edits"], [])
        self.assertEqual(log["ruleCounts"]["uncertain_chord_beam"], 1)
        self.assertEqual(log["unresolved"][0]["voice"], "12")

    def test_log_alias_cannot_change_the_original(self):
        original = self.source.read_bytes()
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                self.out = self.root / kind
                self.out.mkdir()
                log = self.out / "piano_learning.log"
                if kind == "symlink":
                    log.symlink_to(self.source)
                else:
                    log.hardlink_to(self.source)
                result = self.run_cli(self.source, 1)
                self.assertEqual(self.source.read_bytes(), original)
                self.assertIn("piano_learning.log", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(list(self.out.iterdir()), [log])

    def test_summary_counts_unresolved_findings_beyond_detail_limit(self):
        missing_bass = BAR.replace(BASS, "").replace(TONE, "")
        self.source.write_text(score(missing_bass * (MAX_FINDINGS + 1)))
        self.run_cli(self.source, 1)
        log = self.read("source_repair.json")
        self.assertTrue(log["truncated"])
        self.assertEqual(len(log["unresolved"]), MAX_FINDINGS)
        summary = self.read("run_summary.json")
        self.assertEqual(summary["repair"]["unresolved"], MAX_FINDINGS + 1)
        self.assertEqual(summary["repair"]["unresolved"], summary["validation"]["findings"])
