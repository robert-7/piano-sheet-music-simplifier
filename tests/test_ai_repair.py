"""Exercise PDF-assisted repair offline, including the actual SDK wire format."""
import base64
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import httpx2
import openai
from pydantic import ValidationError

import main
from src.piano_learning.commands.repair_musicxml import repair_musicxml
from src.piano_learning.utils import ai_repair as ai
from src.piano_learning.utils.source_validation import check_source
from src.piano_learning.utils.source_validation import SourceValidationError
from tests.source_fixtures import BAR
from tests.source_fixtures import BASS
from tests.source_fixtures import METER
from tests.source_fixtures import score
from tests.source_fixtures import TREBLE

BACK = "<backup><duration>6</duration></backup>"
MISSING = f'<measure number="7">{METER}{TREBLE}{BACK}</measure>'
GOOD = f'<measure number="7">{TREBLE}{BASS}</measure>'
OVER = TREBLE.replace("duration>6", "duration>8")
BASS_NOTE = (
    "<note><pitch><step>A</step><octave>2</octave></pitch><duration>2</duration><staff>2</staff></note>"
)
BARLINE = '<barline location="right"><repeat direction="backward"/></barline>'


def event(name, value="quarter", dotted=False):
    return ai.Event(pitches=[name] if name else [], value=value, dotted=dotted)


def change(index=1, staff=2, events=None):
    return ai.Replacement(
        measure_index=index,
        staff=staff,
        clear=True,
        evidence="Three printed beats",
        events=events if events is not None else [event("A2", "half", True)],
    )


def plan(*changes):
    return ai.RepairPlan(replacements=list(changes))


class AIRepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = self.root / "private source.pdf"
        self.pdf.write_bytes(b"%PDF-1.7\nsynthetic transport fixture")
        self.source = self.root / "example.xml"
        self.source.write_text(score(MISSING + GOOD))
        self.out = self.root / "review"
        self.out.mkdir()
        self.candidate = self.out / "example_candidate.musicxml"

    def read(self, name):
        return json.loads((self.out / name).read_text())

    def run_cli(self):
        args = [
            "main.py",
            "--out-dir",
            str(self.out),
            "repair_musicxml",
            str(self.source),
            "--ai-pdf",
            str(self.pdf),
        ]
        with (
            mock.patch.object(sys, "argv", args),
            mock.patch.object(main.logging, "basicConfig"),
            mock.patch.object(main.logging, "FileHandler"),
        ):
            main.main()

    def test_cli_sends_explicit_pdf_and_only_requests_damaged_staff(self):
        original = self.source.read_bytes()
        requests = []

        def respond(request):
            requests.append(json.loads(request.content))
            return httpx2.Response(
                200,
                json={
                    "id": "resp_synthetic",
                    "object": "response",
                    "status": "completed",
                    "model": "test",
                    "created_at": 0,
                    "output": [
                        {
                            "type": "message",
                            "id": "msg_1",
                            "role": "assistant",
                            "status": "completed",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": plan(change()).model_dump_json(),
                                    "annotations": [],
                                }
                            ],
                        }
                    ],
                },
            )

        client = openai.OpenAI(
            api_key="test", http_client=httpx2.Client(transport=httpx2.MockTransport(respond))
        )
        with (
            mock.patch.dict(os.environ, OPENAI_API_KEY="test"),
            mock.patch.object(ai.openai_utils, "build_openai_client", return_value=client),
            self.assertLogs(level="INFO") as logs,
        ):
            self.run_cli()

        text_log = "\n".join(logs.output)
        self.assertIn("to api.openai.com for review", text_log)
        self.assertIn("changed measure index 1 staff 2", text_log)
        (request,) = requests
        self.assertFalse(request["store"])
        self.assertTrue(request["text"]["format"]["strict"])
        text, pdf = request["input"][0]["content"]
        self.assertEqual(base64.b64decode(pdf["file_data"].split(",")[1]), self.pdf.read_bytes())
        self.assertNotIn(self.pdf.name, str(request))
        (target,) = json.loads(text["text"])["targets"]
        self.assertEqual((target["measure_index"], target["staves"]), (1, {"2": []}))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(self.read("candidate_validation_report.json")["status"], "passed")
        applied = self.read("run_summary.json")["repair"]["ai"]
        self.assertEqual((applied["status"], applied["requested"]), ("applied", True))
        self.assertTrue(applied["requiresHumanReview"])
        self.assertEqual(self.read("source_repair.json")["ai"], applied)
        (edit,) = self.read("source_repair.json")["edits"]
        self.assertEqual(edit["before"], [])
        self.assertEqual(edit["after"][0]["step"], "A")
        self.assertEqual(edit["measure"], "7")
        bars = ET.parse(self.candidate).findall("part/measure")
        self.assertEqual(ET.tostring(bars[1]), ET.tostring(ET.fromstring(GOOD)))
        self.assertFalse(list(self.out.glob("*simplified*")))

    def test_spurious_voice_and_partial_other_staff_with_repeated_label(self):
        spurious = "<forward><duration>3</duration><staff>1</staff></forward>" + TREBLE.replace(
            "duration>6", "duration>4"
        ).replace("voice>1", "voice>2")
        partial = "<forward><duration>4</duration><staff>2</staff></forward>" + BASS_NOTE
        bars = (
            f'<measure number="7">{METER}{TREBLE}{BASS}</measure>'
            f'<measure number="7">{TREBLE}{BACK}{spurious}<backup><duration>7</duration></backup>'
            f"{partial}{BARLINE}</measure>"
        )
        self.source.write_text(score(bars))
        rh = [event("D4", "half"), event("Eb4", "grace16"), event("F4")]
        bass = [event("A2"), event("B2"), ai.Event(pitches=["C3", "E3"], value="quarter", dotted=False)]
        with mock.patch.object(ai, "request_plan", return_value=plan(change(2, 2, bass), change(2, 1, rh))):
            self.run_cli()
        a, b = ET.parse(self.candidate).findall("part/measure")
        self.assertEqual(
            ET.tostring(a), ET.tostring(ET.fromstring(bars.split("</measure>")[0] + "</measure>"))
        )
        self.assertEqual(b.findtext("backup/duration"), "6")
        self.assertEqual(len(b.findall("backup")), 1)
        self.assertIsNone(b.find("forward"))
        self.assertEqual(b.find("barline/repeat").get("direction"), "backward")
        self.assertEqual(len(b.findall("note/chord")), 1)
        self.assertEqual(len(b.findall("note/grace")), 1)
        self.assertIsNone(b.find("note[grace]/duration"))
        self.assertEqual(b.findtext("note[grace]/pitch/alter"), "-1")
        self.assertEqual(check_source(self.candidate)["findingCount"], 0)

    def test_overfull_voice_keeps_intact_sibling_and_header(self):
        bass = BASS.replace("duration>6", "duration>8", 1)
        self.source.write_text(score(f'<measure number="1">{METER}{OVER}{bass}</measure>'))
        with mock.patch.object(
            ai, "request_plan", return_value=plan(change(1, 1, [event("F#4", "half", True)]))
        ):
            self.run_cli()
        bar = ET.parse(self.candidate).find("part/measure")
        self.assertEqual(ET.tostring(bar.find("attributes")), ET.tostring(ET.fromstring(METER)))
        self.assertEqual(ET.tostring(bar[-1]), ET.tostring(ET.fromstring(BASS.split("</backup>")[1])))
        self.assertEqual(bar.findtext("note/pitch/alter"), "1")

    def test_no_request_by_default_or_after_successful_local_repair(self):
        with mock.patch.object(ai, "request_plan") as request:
            with self.assertRaises(SourceValidationError):
                repair_musicxml(self.source, self.out)
            self.assertNotIn("ai", self.read("source_repair.json"))
            for name, bars in [("beam", BAR), ("clean", MISSING.replace(BACK, BASS))]:
                self.out = self.root / name
                self.out.mkdir()
                self.source.write_text(score(bars))
                self.run_cli()
                skipped = self.read("source_repair.json")["ai"]
                self.assertEqual((skipped["status"], skipped["requested"]), ("skipped", False))
                self.assertIn("already passed", skipped["reason"])
            request.assert_not_called()

    def test_skip_reason_when_the_source_yields_no_candidate(self):
        self.source.write_text("<score-partwise><part>")
        with mock.patch.object(ai, "request_plan") as request, self.assertLogs(level="INFO") as logs:
            with self.assertRaises(SourceValidationError):
                self.run_cli()
        request.assert_not_called()
        skipped = self.read("source_repair.json")["ai"]
        self.assertEqual((skipped["status"], skipped["requested"]), ("skipped", False))
        self.assertIn("no AI repair was attempted", skipped["reason"])
        self.assertIn("--ai-pdf not used", "\n".join(logs.output))

    def test_grace_pair_uses_inherited_key_without_consuming_a_beat(self):
        header = METER.replace("<time>", "<key><fifths>-2</fifths></key><time>")
        bars = (
            f'<measure number="1">{header}{TREBLE}{BASS}</measure>'
            f'<measure number="2">{OVER}{BASS.replace("duration>6", "duration>8", 1)}</measure>'
        )
        self.source.write_text(score(bars))
        notes = [event("E4", "grace16"), event("F4", "grace16"), event("Eb4", "half"), event("Eb4")]
        with mock.patch.object(ai, "request_plan", return_value=plan(change(2, 1, notes))):
            self.run_cli()
        a, b, c, d = ET.parse(self.candidate).findall("part/measure")[1].findall("note[staff='1']")
        self.assertEqual([n.findtext("accidental") for n in (a, b, c, d)], ["natural", None, "flat", None])
        self.assertEqual([n.findtext("duration") for n in (a, b, c, d)], [None, None, "4", "2"])
        self.assertEqual([n.findtext("beam[@number='2']") for n in (a, b)], ["begin", "end"])
        self.assertEqual([n.find("type").get("size") for n in (a, b, c, d)], ["cue", "cue", None, None])

    def test_rejected_plans_keep_the_local_candidate_and_questions(self):
        invalid = [
            plan(),
            plan(change(), change()),
            plan(change(2)),
            plan(change(1, 1)),
            plan(change().model_copy(update={"clear": False})),
            plan(change(events=[])),
            plan(change(events=[event("E2", "whole")])),
            plan(change(events=[event("C3")])),
            plan(change(events=[event("", "half", True)])),
            plan(change(events=[event("X2", "half", True)])),
            plan(change(events=[event("A0", "half", True), event("B0", "grace16")])),
            plan(change(events=[event("C4", "16th")] * 12)),
        ]
        for i, proposal in enumerate(invalid):
            with self.subTest(i=i), mock.patch.object(ai, "request_plan", return_value=proposal):
                self.out = self.root / str(i)
                self.out.mkdir()
                with self.assertRaises(SourceValidationError):
                    self.run_cli()
                log = self.read("source_repair.json")
                self.assertEqual(log["ai"]["status"], "rejected")
                self.assertEqual(log["edits"], [])
                self.assertEqual(len(log["unresolved"]), 1)
                self.assertEqual(
                    ET.tostring(ET.parse(self.out / self.candidate.name).getroot()),
                    ET.tostring(ET.parse(self.source).getroot()),
                )

    def test_mixed_valid_and_invalid_edits_never_partially_publish(self):
        self.source.write_text(score(MISSING + MISSING))
        proposal = plan(change(), change(2, events=[event("D3")]))
        offline = self.root / "offline"
        offline.mkdir()
        with self.assertRaises(SourceValidationError):
            repair_musicxml(self.source, offline)
        with mock.patch.object(ai, "request_plan", return_value=proposal):
            with self.assertRaises(SourceValidationError):
                self.run_cli()
        self.assertEqual(self.candidate.read_bytes(), (offline / self.candidate.name).read_bytes())
        self.assertEqual(check_source(self.candidate)["findingCount"], 2)
        self.assertEqual(self.read("source_repair.json")["edits"], [])

    def test_missing_key_and_incomplete_response_leave_the_original_failure(self):
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(ai.openai_utils, "build_openai_client") as build,
        ):
            with self.assertRaises(SourceValidationError):
                self.run_cli()
            build.assert_not_called()
            ai_log = self.read("source_repair.json")["ai"]
            self.assertIn("OPENAI_API_KEY", ai_log["reason"])
            self.assertEqual((ai_log["status"], ai_log["requested"]), ("rejected", False))
        self.out = self.root / "incomplete"
        with (
            mock.patch.dict(os.environ, OPENAI_API_KEY="test"),
            mock.patch.object(ai.openai_utils, "build_openai_client") as build,
        ):
            response = build.return_value.__enter__.return_value.responses.parse.return_value
            response.status = "incomplete"
            response.output_parsed = plan(change())
            with self.assertRaises(SourceValidationError):
                self.run_cli()
            ai_log = self.read("source_repair.json")["ai"]
            self.assertIn("no complete", ai_log["reason"])
            self.assertTrue(ai_log["requested"])

    def test_model_cannot_inject_xml_or_unknown_keys(self):
        with self.assertRaises(ValidationError):
            ai.RepairPlan.model_validate({"replacements": [], "xml": "<part/>"})

    def test_provider_failure_is_redacted_and_preserves_diagnostics(self):
        with (
            mock.patch.dict(os.environ, OPENAI_API_KEY="secret-test-value"),
            mock.patch.object(
                ai.openai_utils, "build_openai_client", side_effect=RuntimeError("secret-test-value")
            ),
        ):
            with self.assertRaises(SourceValidationError):
                self.run_cli()
        summary = self.read("run_summary.json")
        self.assertEqual(summary["outcome"], "failed")
        self.assertIn("OpenAI repair failed (RuntimeError)", summary["repair"]["ai"]["reason"])
        self.assertTrue(summary["repair"]["ai"]["requested"])
        for path in self.out.iterdir():
            self.assertNotIn("secret-test-value", path.read_text())

    def test_http_status_is_reported_without_the_provider_message(self):
        failure = type("RateLimited", (RuntimeError,), {"status_code": 429})("secret-test-value")
        with (
            mock.patch.dict(os.environ, OPENAI_API_KEY="secret-test-value"),
            mock.patch.object(ai.openai_utils, "build_openai_client", side_effect=failure),
        ):
            with self.assertRaises(SourceValidationError):
                self.run_cli()
        self.assertIn("(RateLimited, HTTP 429)", self.read("source_repair.json")["ai"]["reason"])
        for path in self.out.iterdir():
            self.assertNotIn("secret-test-value", path.read_text())

    def test_unexpected_local_failure_still_writes_every_artifact(self):
        with mock.patch.object(ai, "repair_candidate", side_effect=KeyError("secret-test-value")):
            with self.assertRaises(SourceValidationError):
                self.run_cli()
        ai_log = self.read("source_repair.json")["ai"]
        self.assertEqual((ai_log["status"], ai_log["requested"]), ("rejected", False))
        self.assertIn("KeyError", ai_log["reason"])
        self.assertNotIn("secret-test-value", json.dumps(ai_log))
        self.assertEqual(self.read("run_summary.json")["repair"]["ai"], ai_log)
        self.assertEqual(check_source(self.candidate)["ruleCounts"], {"missing_staff_events": 1})

    def test_staves_to_rewrite_leaves_the_flagged_set_untouched(self):
        bar = ET.fromstring(f'<measure number="1">{OVER}<backup><duration>8</duration></backup>{BASS_NOTE}</measure>')
        flagged = {1}
        self.assertEqual(ai._staves_to_rewrite(bar, 6, flagged), {1, 2})
        self.assertEqual(flagged, {1})

    def test_revalidation_failure_rolls_back_all_changes(self):
        with (
            mock.patch.object(ai, "request_plan", return_value=plan(change())),
            mock.patch.object(ai, "check_source", return_value={"status": "review"}),
        ):
            with self.assertRaises(SourceValidationError):
                self.run_cli()
        self.assertEqual(check_source(self.candidate)["ruleCounts"], {"missing_staff_events": 1})
        self.assertEqual(self.read("source_repair.json")["edits"], [])
        self.assertTrue(self.read("source_repair.json")["ai"]["requested"])

    def test_unsupported_score_or_invalid_pdf_never_contacts_provider(self):
        with mock.patch.object(ai.openai_utils, "build_openai_client") as build:
            self.pdf.write_text("wrong file")
            with self.assertRaises(SourceValidationError):
                self.run_cli()
            self.assertIn("valid PDF", self.read("source_repair.json")["ai"]["reason"])
            self.assertFalse(self.read("source_repair.json")["ai"]["requested"])
            self.out = self.root / "second"
            self.out.mkdir()
            self.pdf.write_bytes(b"%PDF-1.7")
            self.source.write_text(
                score(MISSING.replace(TREBLE, OVER.replace("<voice>", '<tie type="start"/><voice>')))
            )
            with self.assertRaises(SourceValidationError):
                self.run_cli()
            self.assertIn("tied", self.read("source_repair.json")["ai"]["reason"])
            build.assert_not_called()
