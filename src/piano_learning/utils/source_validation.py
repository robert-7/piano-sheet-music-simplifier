"""Check MusicXML timing before a notation library can normalize the source."""
from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timezone
from fractions import Fraction
from itertools import zip_longest
from pathlib import Path
from typing import Any
from typing import Protocol
from zipfile import BadZipFile
from zipfile import ZipFile

from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils.chord_beams import BeamPlan
from src.piano_learning.utils.chord_beams import inspect_chord_beams

MAX_SCORE_BYTES = 32 * 1024 * 1024
MAX_MANIFEST_BYTES = 64 * 1024


logger = logging.getLogger(__name__)
MAX_FINDINGS = 500
ERROR = "error"
REVIEW = "review"
PASSED = "passed"


class SourceValidationError(ValueError):
    """The source needs correction or review before processing."""


def safe_label(value: str) -> str:
    """Keep XML labels and parser messages bounded and on one line."""
    return "".join(c if c.isprintable() else " " for c in value[:128])


@dataclass
class _Findings:
    items: list[dict[str, Any]] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    rules: Counter[str] = field(default_factory=Counter)
    aborted: bool = False
    unmetered: int = 0

    def append(self, finding: dict[str, Any]) -> None:
        severity = finding["severity"]
        first = not self.counts[severity]
        self.counts[severity] += 1
        self.rules[finding["rule"]] += 1
        if len(self.items) >= MAX_FINDINGS:
            if not first:
                return
            # Preserve the first of both severities even if a lot of warnings came first.
            self.items.pop()
        self.items.append({k: safe_label(v) if isinstance(v, str) else v for k, v in finding.items()})

    def report(self, path: Path) -> dict[str, Any]:
        total = self.counts.total()
        status = ERROR if self.counts[ERROR] else REVIEW if total else PASSED
        return dict(
            schemaVersion=1,
            source=str(path),
            status=status,
            checkedAt=datetime.now(timezone.utc).isoformat(),
            findingCount=total,
            counts=dict(self.counts),
            ruleCounts=dict(self.rules),
            truncated=total > len(self.items),
            validationAborted=self.aborted,
            measuresWithoutMeter=self.unmetered,
            findings=self.items,
        )


class _Reader(Protocol):
    """Both ZipExtFile and a regular binary stream support a bounded read."""

    def read(self, size: int, /) -> bytes: ...


def _read_xml(stream: _Reader, limit: int) -> ET.Element:
    # Bound the bytes delivered by the decompressor as well as the file on disk.
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"XML exceeds the {limit}-byte limit")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    return ET.fromstring(data, parser=parser)


def _read_score(path: Path) -> ET.Element:
    if path.stat().st_size > MAX_SCORE_BYTES:
        raise ValueError(f"Source exceeds the {MAX_SCORE_BYTES}-byte limit")
    if path.suffix.lower() == ".mxl":
        with ZipFile(path) as archive:
            with archive.open("META-INF/container.xml") as manifest:
                container = _read_xml(manifest, MAX_MANIFEST_BYTES)
            rootfile = container.find("./{*}rootfiles/{*}rootfile")
            if rootfile is None or not rootfile.get("full-path"):
                raise ValueError("Missing MXL rootfile full-path")
            with archive.open(rootfile.attrib["full-path"]) as score:
                root = _read_xml(score, MAX_SCORE_BYTES)
    else:
        with path.open("rb") as score:
            root = _read_xml(score, MAX_SCORE_BYTES)
    return root


def _positive(value: str | None) -> Fraction:
    text = (value or "").strip()
    if len(text) > 32 or not re.fullmatch(r"[+]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)", text):
        raise ValueError("Expected a positive decimal of at most 32 characters")
    number = Fraction(text)
    if number <= 0:
        raise ValueError("Expected a positive value")
    return number


def _meter(time: ET.Element) -> Fraction | None:
    if time.find("senza-misura") is not None:
        return None
    total = Fraction(0)
    for beats, unit in zip(time.findall("beats"), time.findall("beat-type"), strict=True):
        for count in (beats.text or "").split("+"):
            total += 4 * _positive(count) / _positive(unit.text)
    if not total:
        raise ValueError("Missing time signature values")
    return total


def _check_alignment(parts: list[ET.Element], findings: _Findings) -> None:
    """Compare piano parts in document order, including pickups and repeated labels."""
    if len(parts) != 2:
        return
    reference, other = sorted(parts, key=lambda p: len(p.findall("measure")), reverse=True)
    pairs = zip_longest(reference.findall("measure"), other.findall("measure"))
    for index, (left, right) in enumerate(pairs, 1):
        expected = left.get("number") if left is not None else None
        actual = right.get("number") if right is not None else None
        if right is None or expected != actual:
            findings.append(
                dict(
                    severity=REVIEW,
                    rule="measure_sequence_mismatch",
                    part=other.get("id"),
                    measureIndex=index,
                    measure=actual,
                    referencePart=reference.get("id"),
                    referenceMeasure=expected,
                )
            )
            # One omission shifts every later comparison.
            break


def _staff_number(text: str, name: str) -> int:
    if not re.fullmatch(r"[0-9]{1,3}", text.strip()) or not 1 <= int(text) <= 128:
        raise ValueError(f"Invalid {name}, expected 1 to 128")
    return int(text)


@dataclass
class _PartState:
    divisions: Fraction | None = None
    staves: int = 1
    meters: dict[int, Fraction | None] = field(default_factory=dict)

    def update(self, attributes: ET.Element) -> None:
        if attributes.find("divisions") is not None:
            try:
                self.divisions = _positive(attributes.findtext("divisions"))
            except ValueError as exc:
                raise ValueError(f"Invalid divisions ({exc})") from exc
        if attributes.find("staves") is not None:
            self.staves = _staff_number(attributes.findtext("staves", ""), "staves")
        for time in attributes.findall("time"):
            try:
                meter = _meter(time)
            except ValueError as exc:
                raise ValueError("Invalid time signature beats or beat-type") from exc
            if "number" in time.attrib:
                self.meters[_staff_number(time.attrib["number"], "time number")] = meter
            else:
                self.meters = {0: meter}


def _check_part(part: ET.Element, findings: _Findings, plan: BeamPlan | None) -> None:
    state = _PartState()
    for index, measure in enumerate(part.findall("measure"), 1):
        location = dict(part=part.get("id"), measure=measure.get("number"), measureIndex=index)
        for finding in inspect_chord_beams(measure, location, plan):
            findings.append(finding)
        try:
            _check_measure(measure, state, location, findings)
        except (ValueError, OverflowError, ZeroDivisionError) as exc:
            # Invalid inherited attributes make subsequent timing in this part unreliable.
            findings.append(dict(location, severity=ERROR, rule="invalid_musicxml", detail=str(exc)))
            findings.aborted = True
            return


def _check_measure(
    measure: ET.Element, state: _PartState, location: dict[str, Any], findings: _Findings
) -> None:
    cursor = Fraction(0)
    onset = Fraction(0)
    anchor = None
    seen: set[int] = set()
    ends: dict[tuple[int, str], Fraction] = {}
    for event in measure:
        if event.tag in ("backup", "forward"):
            anchor = None
        if event.tag == "attributes":
            state.update(event)
            continue
        if event.tag not in ("note", "backup", "forward"):
            continue
        staff = _staff_number(event.findtext("staff", "1"), "staff")
        chord = event.find("chord") is not None
        voice = event.findtext("voice") or (anchor[0] if chord and anchor else "1")
        if event.tag == "note":
            seen.add(staff)
            grace = event.find("grace") is not None
            if not chord:
                anchor = (voice, grace) if event.find("rest") is None else None
            elif anchor != (voice, grace):
                findings.append(dict(location, severity=ERROR, rule="orphan_chord", staff=staff, voice=voice))
            if grace:
                continue
        if state.divisions is None:
            raise ValueError(f"Missing divisions before measure {measure.get('number')}")
        raw = event.findtext("duration")
        try:
            duration = _positive(raw) / state.divisions
        except ValueError as exc:
            findings.append(
                dict(
                    location,
                    severity=ERROR,
                    rule="invalid_duration",
                    field="duration",
                    observed=raw[:64] if raw else raw,
                    staff=staff,
                    voice=voice,
                    detail=str(exc),
                )
            )
            # Subsequent offsets in this bar would be guesses. The next bar resets the cursor.
            return
        if event.tag == "forward" and (state.staves == 1 or event.find("staff") is not None):
            # A full-bar forward explicitly assigned to a staff accounts for silence.
            limit = state.meters.get(staff, state.meters.get(0))
            if cursor == 0 and duration == limit:
                seen.add(staff)
        if event.tag == "backup":
            cursor -= duration
            if cursor < 0:
                findings.append(
                    dict(
                        location,
                        severity=ERROR,
                        rule="backup_before_start",
                        observedQuarterLengths=float(cursor),
                        expectedQuarterLengths=0,
                    )
                )
            continue
        # MusicXML serializes parallel voices with a shared cursor. Chord
        # members reuse the previous onset and never advance that cursor.
        if not chord:
            onset = cursor
            cursor += duration
        key = (staff, voice)
        ends[key] = max(ends.get(key, Fraction(0)), onset + duration)

    _check_end(measure, state, location, findings, ends, seen)


def _check_end(
    measure: ET.Element,
    state: _PartState,
    location: dict[str, Any],
    findings: _Findings,
    ends: dict[tuple[int, str], Fraction],
    seen: set[int],
) -> None:
    if not state.meters:
        findings.unmetered += 1
    for (staff, voice), end in ends.items():
        limit = state.meters.get(staff, state.meters.get(0))
        if limit is not None and end > limit and measure.get("non-controlling") != "yes":
            findings.append(
                dict(
                    location,
                    severity=ERROR,
                    rule="overfull_measure",
                    staff=staff,
                    voice=voice,
                    expectedQuarterLengths=float(limit),
                    observedQuarterLengths=float(end),
                )
            )
    # A pickup can be written without an implicit flag, with just one hand.
    meter = state.meters.get(0)
    pickup = location["measureIndex"] == 1 and meter is not None and bool(ends) and max(ends.values()) < meter
    if measure.get("implicit") != "yes" and not pickup:
        for staff in range(1, state.staves + 1):
            if staff not in seen:
                findings.append(dict(location, severity=REVIEW, rule="missing_staff_events", staff=staff))


def check_source(path: Path, *, beam_plan: BeamPlan | None = None) -> dict[str, Any]:
    """Inspect a score without writing artifacts or deciding whether a command can continue.

    Pass ``beam_plan`` only to prepare a repair. A complete scan fills its removals and sets
    ``beam_plan.root`` to the parsed tree with namespaces restored. Callers must check
    ``validationAborted`` first because an aborted scan leaves a partial plan.
    """
    findings = _Findings()
    try:
        root = _read_score(path)
        # Use local names for validation, then restore namespaces for candidate output.
        qualified = {}
        if "}" in root.tag:
            namespace = root.tag.rsplit("}", 1)[0] + "}"
            for element in root.iter():
                if isinstance(element.tag, str) and element.tag.startswith(namespace):
                    if beam_plan is not None:
                        qualified[element] = element.tag
                    element.tag = element.tag.removeprefix(namespace)
        if root.tag != "score-partwise" or root.find("part/measure") is None:
            raise ValueError("Expected a partwise MusicXML score with measures")
        parts = root.findall("part")
        _check_alignment(parts, findings)
        for part in parts:
            _check_part(part, findings, beam_plan)
        if beam_plan is not None:
            for element, tag in qualified.items():
                element.tag = tag
            beam_plan.root = root
    except (ET.ParseError, OSError, BadZipFile, LookupError, RuntimeError, zlib.error, EOFError) as exc:
        findings.aborted = True
        findings.append(dict(severity=ERROR, rule="unreadable_source", detail=str(exc)))
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        findings.aborted = True
        findings.append(dict(severity=ERROR, rule="invalid_musicxml", detail=str(exc)))
    return findings.report(path)


def diagnostic(data: dict[str, Any], report: Path) -> str:
    first = next(f for f in data["findings"] if f["severity"] == data["status"])
    fields = ("part", "measure", "measureIndex", "staff", "voice", "referenceMeasure")
    context = [f"{key} {first[key]}" for key in fields if first.get(key) is not None]
    if "detail" in first:
        context.append(first["detail"])
    if "observedQuarterLengths" in first:
        context.append(
            f"observed {first['observedQuarterLengths']}, expected {first['expectedQuarterLengths']} quarter lengths"
        )
    counts = data["counts"]
    total = data["findingCount"]
    errors = counts.get(ERROR, 0)
    return (
        f"Check {data['source']} against the original score. {total} finding{'s' if total != 1 else ''} "
        f"({errors} error{'s' if errors != 1 else ''}, {counts.get(REVIEW, 0)} to review). "
        f"{first['rule']} ({', '.join(context)}). See {report}"
    )


def validate_source(
    path: Path,
    out_dir: Path,
    simplifier: str | None = None,
    *,
    stage: str = "simplification",
    pdf_path: Path | None = None,
    mode: str | None = None,
    model: str | None = None,
) -> None:
    """Standalone conversion can return a readable score for manual correction."""
    data = check_source(path)
    report = out_dir / run_artifacts.SOURCE_VALIDATION_FILENAME
    report.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if data["measuresWithoutMeter"]:
        logger.info("Skipped bar-length checks for %d measures without meter", data["measuresWithoutMeter"])
    if data["status"] == PASSED:
        logger.info("Source validation passed. See %s", report)
        return
    message = diagnostic(data, report)
    if stage == "conversion" and simplifier is None and not data["validationAborted"]:
        logger.warning("%s", message)
        return
    source = pdf_path or path
    summary = run_artifacts.build_run_summary(
        input_source="pdf" if pdf_path else "musicxml",
        input_path=str(source),
        stem=source.stem,
        simplifier=simplifier,
        mode=mode,
        model=model,
        outcome="failed",
        artifact_roles=["source_validation"],
        out_dir=out_dir,
        error=message,
        validation={"status": data["status"], "findings": data["findingCount"], "report": report.name},
    )
    summary["stage"] = stage
    run_artifacts.write_run_summary(out_dir, summary)
    logger.log(logging.ERROR if data["status"] == ERROR else logging.WARNING, "%s", message)
    raise SourceValidationError(message)
