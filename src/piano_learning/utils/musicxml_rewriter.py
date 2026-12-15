from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from src.piano_learning.utils import metadata_utils
from src.piano_learning.utils import simplification_plan

logger = logging.getLogger(__name__)


def get_measure_grid(musicxml_path: str | Path) -> list[dict[str, Any]]:
    """
    Return a compact measure grid for the LH planning prompt.
    """
    score = _parse_score(musicxml_path)
    return _measure_grid_from_score(score)


def _measure_grid_from_score(score: Any) -> list[dict[str, Any]]:
    """
    Return LH measure numbers and durations from an already parsed score.
    """
    part = _left_hand_part(score)
    grid: list[dict[str, Any]] = []
    current_time_signature = None

    for measure in part.getElementsByClass(_stream().Measure):
        if measure.timeSignature is not None:
            current_time_signature = measure.timeSignature
        time_signature = current_time_signature
        bar_duration = _measure_duration_ql(measure, time_signature)
        beat_count = float(getattr(time_signature, "beatCount", 1) or 1) if time_signature else 1.0
        grid.append(
            {
                "number": int(measure.number),
                "duration": bar_duration,
                "beatDuration": bar_duration / beat_count if beat_count else bar_duration,
            }
        )
    return grid


def get_measure_numbers(musicxml_path: str | Path) -> list[int]:
    """
    Return source measure numbers from the LH part.
    """
    return [entry["number"] for entry in get_measure_grid(musicxml_path)]


def write_simplified_musicxml_from_plan(
    musicxml_path: str | Path,
    plan: dict[str, Any],
    output_path: str | Path,
) -> Path:
    """
    Apply a validated LH simplification plan to the source score and write MusicXML.

    The plan is re-validated here against the source's actual measure numbers and
    durations (so timing coverage is checked even when the plan was validated
    earlier without them). The write is atomic: MusicXML goes to a temp file that
    only replaces ``output_path`` after :func:`validate_musicxml_against_source`
    confirms part/measure parity, so a parity failure never leaves a half-written
    output in place.
    """
    source_path = Path(musicxml_path)
    output_path = Path(output_path)
    score = _parse_score(source_path)
    measure_grid = _measure_grid_from_score(score)
    measure_numbers = [entry["number"] for entry in measure_grid]
    measure_durations_by_number = {entry["number"]: entry["duration"] for entry in measure_grid}
    normalized_plan = simplification_plan.validate_plan(
        plan,
        source_measure_numbers=measure_numbers,
        measure_durations_by_number=measure_durations_by_number,
        require_all_measures=True,
    )

    apply_plan_to_score(score, normalized_plan)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_output_path = output_path.with_name(f".{output_path.stem}.tmp{output_path.suffix}")
    # Preserve the source title/composer and drop music21's export placeholders
    # (source-filename title, "Music21" composer) before writing.
    metadata_utils.normalize_output_metadata(score, source_name=source_path)
    try:
        _score_utils().write_musicxml(score, temporary_output_path)
        validate_musicxml_against_source(source_path, temporary_output_path)
        temporary_output_path.replace(output_path)
    finally:
        # Runs on Ctrl-C too; after a successful replace the temp file is already gone.
        temporary_output_path.unlink(missing_ok=True)
    logger.info("Wrote plan-based simplified MusicXML to %s.", output_path)
    return output_path


def apply_plan_to_score(score: Any, plan: dict[str, Any]) -> Any:
    """
    Rewrite only the left-hand part in an already parsed music21 score.
    """
    part = _left_hand_part(score)
    measures_by_number = {int(measure.number): measure for measure in part.getElementsByClass(_stream().Measure)}

    for measure_plan in plan["measures"]:
        measure_number = measure_plan["number"]
        measure = measures_by_number.get(measure_number)
        if measure is None:
            raise ValueError(f"Cannot apply plan: measure {measure_number} was not found in LH part.")
        if measure_plan["texture"] == "preserve":
            continue

        _clear_musical_events(measure)
        for event in measure_plan["events"]:
            element = _event_to_music21_element(event)
            measure.insert(float(event["offset"]), element)
        # The score is written without music21's re-notation pass, which used to do this split.
        _score_utils().split_complex_durations(measure)

    return score


def validate_musicxml_against_source(source_path: str | Path, output_path: str | Path) -> None:
    """
    Validate that rewritten MusicXML parses and preserves source part/measure parity, and that
    the right-hand staff (located on the source) sounds exactly what the source's does.

    Raises ``ValueError`` on the first mismatch.
    """
    source_score = _parse_score(source_path)
    output_score = _parse_score(output_path)
    source_numbers_by_part = _measure_numbers_by_part(source_score)
    output_numbers_by_part = _measure_numbers_by_part(output_score)

    if len(source_numbers_by_part) != len(output_numbers_by_part):
        raise ValueError(
            f"Output part count {len(output_numbers_by_part)} does not match source part count "
            f"{len(source_numbers_by_part)}."
        )

    for index, source_numbers in enumerate(source_numbers_by_part):
        output_numbers = output_numbers_by_part[index]
        if output_numbers != source_numbers:
            raise ValueError(
                f"Output measure numbering for part {index + 1} does not match source. "
                f"Expected {source_numbers}; got {output_numbers}."
            )

    _validate_right_hand_unchanged(source_score, output_score)


def _validate_right_hand_unchanged(source_score: Any, output_score: Any) -> None:
    """
    Reject output whose right-hand staff differs from the source's in pitches, onsets,
    durations or ties (see :func:`score_utils.sounding_events` for what "differs" means).

    The RH staff is located once on the *source* and the same index is read from the output, since
    the rewritten LH's register must not be able to flip which staff is treated as the RH.
    """
    score_utils = _score_utils()

    rh_index, _ = score_utils.locate_hands(source_score)
    expected = score_utils.sounding_events(source_score.parts[rh_index])
    actual = score_utils.sounding_events(output_score.parts[rh_index])
    if expected == actual:
        return

    for position in range(max(len(expected), len(actual))):
        want = expected[position] if position < len(expected) else None
        got = actual[position] if position < len(actual) else None
        if want != got:
            # The lists differ, so at least one side has an event here.
            reference = want or got
            assert reference is not None
            raise ValueError(
                f"Output right-hand staff (part {rh_index + 1}) differs from source in bar "
                f"{reference.bar}: expected {_describe_event(want)}, got {_describe_event(got)}."
            )


def _describe_event(event: Any) -> str:
    """Render a ``SoundingEvent`` the way a musician reads it, e.g. ``E5 at beat 3.5 for 2.0 beats``."""
    if event is None:
        return "nothing"
    _, offset, duration, midi = event
    name = _pitch().Pitch(midi=midi).nameWithOctave
    return f"{name} at beat {offset + 1:g} for {duration:g} beats"


def _parse_score(path: str | Path) -> Any:
    try:
        score = _converter().parse(str(path))
    except Exception as exc:
        raise ValueError(f"Failed to parse MusicXML score {path}: {exc}") from exc
    if not getattr(score, "parts", None):
        raise ValueError(f"MusicXML score {path} does not contain any parts.")
    return score


def _left_hand_part(score: Any) -> Any:
    """
    Return the part that carries the left hand.

    LH-only simplification is defined for a two-staff piano score, so anything other than
    exactly two parts is rejected. Which staff is the LH is decided in one place,
    ``score_utils.split_hands`` (clef, then register, then staff order with a warning), so the
    rewriter, reducer, analysis and reports always agree.
    """
    # Imported lazily like the other music21 helpers here, so this module stays importable
    # without music21 installed.
    score_utils = _score_utils()

    return score_utils.split_hands(score)[1]


def _measure_numbers_by_part(score: Any) -> list[list[int]]:
    return [
        [int(measure.number) for measure in part.getElementsByClass(_stream().Measure)]
        for part in score.parts
    ]


def _measure_duration_ql(measure: Any, time_signature: Any | None) -> float:
    """
    Best-effort sounding duration of one measure, in quarterLength.

    Prefer the time signature's bar duration minus ``paddingLeft``: music21 uses
    paddingLeft to notate a pickup/anacrusis as a shortened bar, so subtracting it
    yields the actual event span the plan must cover (a full 4/4 pickup bar with a
    one-beat anacrusis is 1.0, not 4.0). When there is no time signature, fall back
    to the measure's highestTime, then to summing note/rest durations, and finally
    to 4.0 so an empty measure still reports a sane non-zero duration.
    """
    if time_signature is not None:
        try:
            padding_left = float(getattr(measure, "paddingLeft", 0.0) or 0.0)
            return float(time_signature.barDuration.quarterLength) - padding_left
        except Exception:
            pass
    highest_time = float(getattr(measure, "highestTime", 0.0) or 0.0)
    if highest_time > 0:
        return highest_time
    total = sum(float(getattr(element, "quarterLength", 0.0)) for element in measure.recurse().notesAndRests)
    return total if total > 0 else 4.0


def _clear_musical_events(measure: Any) -> None:
    stream_module = _stream()
    note_module = _note()
    chord_module = _chord()
    event_types = (stream_module.Voice, note_module.GeneralNote, chord_module.Chord)
    for element in list(measure):
        if not isinstance(element, event_types):
            continue
        try:
            measure.remove(element)
        except Exception:
            logger.debug("Could not remove element %r from measure %s.", element, measure.number)


def _event_to_music21_element(event: dict[str, Any]) -> Any:
    note_module = _note()
    chord_module = _chord()
    duration_module = _duration()

    if event["rest"]:
        element = note_module.Rest()
    elif len(event["pitches"]) == 1:
        element = note_module.Note(event["pitches"][0])
    else:
        element = chord_module.Chord(event["pitches"])

    element.duration = duration_module.Duration(float(event["duration"]))
    try:
        # MusicXML numbers piano voices per staff; the LH staff conventionally
        # uses voices 5-8. Tag rewritten LH events as voice 5 so they stay
        # associated with the lower staff rather than merging into an RH voice.
        element.voice = "5"
    except Exception:
        pass
    return element


# music21 is imported lazily through these helpers so importing this module does
# not pull in music21's (heavy) import at import time -- it is paid only when a
# rewrite actually runs.
def _converter() -> Any:
    from music21 import converter

    return converter


def _pitch() -> Any:
    from music21 import pitch

    return pitch


def _stream() -> Any:
    from music21 import stream

    return stream


def _note() -> Any:
    from music21 import note

    return note


def _chord() -> Any:
    from music21 import chord

    return chord


def _duration() -> Any:
    from music21 import duration

    return duration


def _score_utils() -> Any:
    from src.piano_learning.utils import score_utils

    return score_utils
