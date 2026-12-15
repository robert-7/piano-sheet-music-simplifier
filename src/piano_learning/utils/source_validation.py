"""Check MusicXML timing before a notation library can normalize the source."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from typing import Any
from zipfile import BadZipFile
from zipfile import ZipFile

from src.piano_learning.utils import run_artifacts


def _read_score(path: Path) -> ET.Element:
    if path.suffix.lower() == ".mxl":
        with ZipFile(path) as archive:
            container = ET.fromstring(archive.read("META-INF/container.xml"))
            rootfile = container.find("./{*}rootfiles/{*}rootfile")
            if rootfile is None:
                raise ValueError("Missing MXL rootfile")
            root = ET.fromstring(archive.read(rootfile.attrib["full-path"]))
    else:
        root = ET.parse(path).getroot()
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    if root.tag != "score-partwise" or root.find("part/measure") is None:
        raise ValueError("Expected a partwise MusicXML score with measures")
    return root


def _positive(value: str | None) -> Fraction:
    if value is None or Fraction(value) <= 0:
        raise ValueError(f"Expected a positive MusicXML value, got {value!r}")
    return Fraction(value)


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


def _check_part(part: ET.Element, findings: list[dict[str, Any]]) -> None:
    divisions = None
    staves = 1
    meters: dict[int, Fraction | None] = {}
    for index, measure in enumerate(part.findall("measure"), 1):
        location = dict(part=part.get("id"), measure=measure.get("number"), measureIndex=index)
        cursor = Fraction(0)
        onset = Fraction(0)
        seen: set[int] = set()
        ends: dict[tuple[int, str], Fraction] = {}
        for event in measure:
            if event.tag == "attributes":
                if event.find("divisions") is not None:
                    divisions = _positive(event.findtext("divisions"))
                staves = int(event.findtext("staves", str(staves)))
                if not 1 <= staves <= 128:
                    raise ValueError(f"Unsupported staff count {staves} in measure {measure.get('number')}")
                for time in event.findall("time"):
                    if "number" in time.attrib:
                        meters[int(time.attrib["number"])] = _meter(time)
                    else:
                        meters = {0: _meter(time)}
                continue
            if event.tag not in ("note", "backup", "forward"):
                continue
            staff = int(event.findtext("staff", "1"))
            voice = event.findtext("voice") or "1"
            if event.tag == "note":
                seen.add(staff)
                if event.find("grace") is not None:
                    continue
            if divisions is None:
                raise ValueError(f"Missing divisions before measure {measure.get('number')}")
            duration = _positive(event.findtext("duration")) / divisions
            if event.tag == "backup":
                cursor -= duration
                if cursor < 0:
                    findings.append(
                        dict(
                            location,
                            severity="error",
                            rule="backup_before_start",
                            observedQuarterLengths=float(cursor),
                            expectedQuarterLengths=0,
                        )
                    )
                continue
            # MusicXML serializes parallel voices with a shared cursor. Chord
            # members reuse the previous onset and never advance that cursor.
            if event.find("chord") is None:
                onset = cursor
                cursor += duration
            key = (staff, voice)
            ends[key] = max(ends.get(key, Fraction(0)), onset + duration)

        for (staff, voice), end in ends.items():
            limit = meters.get(staff, meters.get(0))
            if limit is not None and end > limit and measure.get("non-controlling") != "yes":
                findings.append(
                    dict(
                        location,
                        severity="error",
                        rule="overfull_measure",
                        staff=staff,
                        voice=voice,
                        expectedQuarterLengths=float(limit),
                        observedQuarterLengths=float(end),
                    )
                )
        # A pickup can be written without an implicit flag, with just one hand.
        meter = meters.get(0)
        pickup = index == 1 and meter is not None and ends and max(ends.values()) < meter
        if measure.get("implicit") != "yes" and not pickup:
            for staff in range(1, staves + 1):
                if staff not in seen:
                    findings.append(
                        dict(location, severity="review", rule="missing_staff_events", staff=staff)
                    )


def validate_source(path: Path, out_dir: Path, simplifier: str) -> None:
    """Write all findings and stop before a missing staff can become a rest."""
    findings: list[dict[str, Any]] = []
    try:
        root = _read_score(path)
        for part in root.findall("part"):
            _check_part(part, findings)
    except (ET.ParseError, OSError, BadZipFile, LookupError, RuntimeError) as exc:
        findings.append(dict(severity="error", rule="unreadable_source", detail=str(exc)))
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        findings.append(dict(severity="error", rule="invalid_musicxml", detail=str(exc)))

    report = out_dir / run_artifacts.SOURCE_VALIDATION_FILENAME
    status = (
        "error" if any(f["severity"] == "error" for f in findings) else "review" if findings else "passed"
    )
    data = {"source": str(path), "status": status, "findings": findings}
    report.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if findings:
        first = next(f for f in findings if f["severity"] == status)
        reason = first.get("detail") or f"measure {first.get('measure')}, staff {first.get('staff', '?')}"
        message = f"Check {path} against the original score ({first['rule']}, {reason}). See {report}"
        summary = run_artifacts.build_run_summary(
            input_source="musicxml",
            input_path=str(path),
            stem=path.stem,
            simplifier=simplifier,
            outcome="failed",
            out_dir=out_dir,
            error=message,
        )
        run_artifacts.write_run_summary(out_dir, summary)
        raise ValueError(message)
