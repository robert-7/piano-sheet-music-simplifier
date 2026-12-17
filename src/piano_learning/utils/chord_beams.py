"""Identify redundant starts only within a contiguous MusicXML chord."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import NamedTuple

from src.piano_learning.utils.musicxml_values import positive_decimal
from src.piano_learning.utils.musicxml_values import scalar_text

_BEAM_LEVELS = "12345678"
_BEAM_VALUES = ("begin", "continue", "end", "forward hook", "backward hook")


class _Removal(NamedTuple):
    note: ET.Element
    beam: ET.Element
    location: dict[str, Any]


@dataclass
class BeamPlan:
    """Keep exact node references separate from the bounded diagnostic report."""

    root: ET.Element | None = None
    removals: list[_Removal] = field(default_factory=list)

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

    def release(self) -> None:
        """Drop the parsed tree so a large score is not held while its candidate is revalidated."""
        self.root = None
        self.removals.clear()


def _positive_duration(text: str) -> bool:
    try:
        positive_decimal(text)
    except ValueError:
        return False
    return True


def _pitched(note: ET.Element) -> bool:
    duration = scalar_text(note.find("duration")).strip()
    return (
        note.find("grace") is None
        and note.find("rest") is None
        and note.find("cue") is None
        and note.find("unpitched") is None
        and bool(scalar_text(note.find("pitch/step")))
        and bool(scalar_text(note.find("pitch/octave")))
        and _positive_duration(duration)
        and all(len(note.findall(tag)) <= 1 for tag in ("pitch", "duration", "voice", "staff", "chord"))
    )


def _staff(note: ET.Element) -> int | str:
    """Report the staff as a number, like the other rules, unless the text is not a plain integer."""
    text = scalar_text(note.find("staff"), "1").strip()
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


def _same_slot(lead: ET.Element, tone: ET.Element) -> bool:
    """Require the same voice, staff, duration and type, each present on both notes or neither."""
    for tag in ("voice", "staff", "duration", "type"):
        left, right = lead.find(tag), tone.find(tag)
        if (left is None) != (right is None):
            return False
        if left is None:
            continue
        value = scalar_text(left)
        if not value.strip() or value != scalar_text(right):
            return False
    return True


def _matches(lead: ET.Element, tone: ET.Element) -> bool:
    return _pitched(lead) and _pitched(tone) and _same_slot(lead, tone)


def _levels_agree(levels: dict[str, ET.Element], reference: dict[str, ET.Element]) -> bool:
    """Every beam on the tone must repeat the lead's beam at the same level."""
    return all(level in reference and beam.text == reference[level].text for level, beam in levels.items())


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
            voice=scalar_text(note.find("voice"), "1"),
        )
        if not reference or not levels or not _levels_agree(levels, reference):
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
                    plan.removals.append(_Removal(note, beam, edit))
                yield dict(edit, severity="review", detail="Check the chord or run repair_musicxml.")
