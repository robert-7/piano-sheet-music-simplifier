"""Identify redundant starts only within a contiguous MusicXML chord."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from dataclasses import field
from typing import Any

_BEAM_LEVELS = "12345678"
_BEAM_VALUES = ("begin", "continue", "end", "forward hook", "backward hook")


@dataclass
class BeamPlan:
    """Keep exact node references separate from the bounded diagnostic report."""

    root: ET.Element | None = None
    removals: list[tuple[ET.Element, ET.Element, dict[str, Any]]] = field(default_factory=list)

    def apply(self) -> list[dict[str, Any]]:
        """Remove each planned beam from ``root`` in place and return one log entry per edit."""
        edits = []
        for note, beam, location in self.removals:
            note.remove(beam)
            edits.append(
                dict(
                    location,
                    before="begin",
                    after=None,
                    rationale="The same chord's lead already starts this beam on the same staff and voice.",
                )
            )
        return edits


def _pitched(note: ET.Element) -> bool:
    duration = note.findtext("duration", "").strip()
    return (
        note.find("grace") is None
        and note.find("rest") is None
        and note.find("cue") is None
        and note.find("unpitched") is None
        and bool(note.findtext("pitch/step"))
        and bool(note.findtext("pitch/octave"))
        and re.fullmatch(r"[0-9]{1,32}", duration) is not None
        and int(duration) > 0
        and all(len(note.findall(tag)) <= 1 for tag in ("pitch", "duration", "voice", "staff", "chord"))
    )


def _staff(note: ET.Element) -> int | str:
    """Report the staff as a number, like the other rules, unless the text is not a plain integer."""
    text = note.findtext("staff", "1").strip()
    return int(text) if text.isascii() and text.isdecimal() else text


def _levels(note: ET.Element) -> dict[str, ET.Element] | None:
    levels = {}
    for beam in note.findall("beam"):
        level = beam.get("number", "1")
        if len(level) != 1 or level not in _BEAM_LEVELS or level in levels:
            return None
        if len(beam) or beam.attrib.keys() - {"number"}:
            return None
        if beam.text not in _BEAM_VALUES:
            return None
        levels[level] = beam
    return levels


def _matches(lead: ET.Element, tone: ET.Element) -> bool:
    if not _pitched(lead) or not _pitched(tone):
        return False
    for tag, default in (("voice", "1"), ("staff", "1"), ("duration", ""), ("type", "")):
        value = lead.findtext(tag, default)
        if (lead.find(tag) is None) != (tone.find(tag) is None):
            return False
        if value != tone.findtext(tag, default) or (tag != "type" and not value.strip()):
            return False
    return True


def inspect_chord_beams(
    measure: ET.Element, location: dict[str, Any], plan: BeamPlan | None
) -> Iterator[dict[str, Any]]:
    """Yield review findings for one measure's chord beams.

    When ``plan`` is given, every removable duplicate is also appended to ``plan.removals``
    as the generator runs, so the plan is complete only after the generator is fully consumed.
    """
    lead = None
    lead_levels = None
    note_index = 0
    for note in measure:
        if not isinstance(note.tag, str):
            continue
        if note.tag != "note":
            # Never infer a shared onset across a cursor move or intervening notation.
            lead = None
            continue
        note_index += 1
        if note.find("chord") is None:
            lead = note
            lead_levels = _levels(lead) if lead.find("beam") is not None else None
            continue
        if note.find("beam") is None:
            continue
        reference = lead_levels if lead is not None and _matches(lead, note) else None
        levels = _levels(note)
        context = dict(
            location,
            noteIndex=note_index,
            staff=_staff(note),
            voice=note.findtext("voice", "1"),
        )
        if (
            not reference
            or not levels
            or any(
                level not in reference or beam.text != reference[level].text for level, beam in levels.items()
            )
        ):
            yield dict(
                context,
                severity="review",
                rule="uncertain_chord_beam",
                detail="Which beam, voice and duration does the page show? Is this a grace note?",
            )
            continue
        for level, beam in levels.items():
            if beam.text == "begin":
                edit = dict(context, level=level, rule="duplicate_beam_start")
                if plan is not None:
                    plan.removals.append((note, beam, edit))
                yield dict(edit, severity="review", detail="Check the chord or run repair_musicxml.")
