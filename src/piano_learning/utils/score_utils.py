import logging
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

from music21 import chord
from music21 import clef
from music21 import converter
from music21 import meter
from music21 import note
from music21 import stream

logger = logging.getLogger(__name__)

# Mean-pitch gap (in semitones) below which register cannot tell the hands apart. Real RH/LH
# staves sit an octave or more apart on average; a smaller gap means the staves overlap too much
# (or one is empty) for register to be trusted over the conventional staff order.
_REGISTER_TIE_SEMITONES = 3.0


def load_score(path: str) -> stream.Score:
    """Load a MusicXML score from the given path, raising if not found or invalid."""
    try:
        parsed = converter.parse(path)
    except Exception as e:
        raise Exception(f"Failed to load score from '{path}': {e}")
    # converter.parse may return a Score, Part, or Opus; this loader contracts
    # to a Score, so narrow explicitly and fail loudly on anything else.
    if not isinstance(parsed, stream.Score):
        raise TypeError(
            f"Expected a Score from '{path}', got {type(parsed).__name__}."
        )
    logger.info(f"Loaded score from '{path}' with {len(parsed.parts)} parts.")
    return parsed


def write_musicxml(score: stream.Score, path: str | Path) -> None:
    """Write ``score`` as MusicXML exactly as built, without music21's re-notation pass.

    music21's default export re-derives notation (``makeNotation``: rests, ties, measure fitting).
    Audiveris output is not notated the way that pass assumes -- voices overshoot the barline,
    voice ids come and go, time signatures are missing -- so re-notating it clips or splits notes
    and shifts onsets in staves nobody touched, and can crash with ``KeyError``. The simplifier
    only rewrites the left hand, so the right hand must reach the file as it was read. Callers own
    the notation of anything they rewrite (see ``dissolve_voices`` and ``Stream.makeRests``).
    """
    score.write("musicxml", fp=str(path), makeNotation=False)


def beat_windows(measure: stream.Measure) -> list[tuple[float, float]]:
    """Return local beat intervals in quarter lengths, clipped to the written bar.

    A pickup starts partway through the meter. Shift the notated beat boundaries
    by its missing prefix so a partial first beat ends at the right offset. A bar that is short on
    the right (``paddingRight`` or a truncated OMR bar) gets a last window clipped to its
    ``highestTime``. A bar with no signature in or before it is treated as 4/4.
    """
    signature = measure.timeSignature or measure.getContextByClass(meter.TimeSignature)
    if signature is None:
        logger.debug("Measure %s has no time signature in scope; assuming 4/4", measure.number)
        signature = meter.TimeSignature("4/4")
    length = float(measure.highestTime)
    padding = float(measure.paddingLeft)
    beats = [float(offset) - padding for offset in signature.getBeatOffsets() or []]
    boundaries = [0.0, *(b for b in beats if 0 < b < length), length]
    return list(pairwise(boundaries)) if length else []


def split_complex_durations(stream_to_fix: stream.Stream) -> None:
    """Split every note, chord or rest that is not one notatable value into tied pieces, in place.

    ``write_musicxml`` skips music21's re-notation pass, and without it a 2.5-beat event is not
    exportable (``MusicXMLExportException: Cannot convert complex durations``). Callers that
    create new events run this on what they wrote. Splitting keeps every
    onset and the total sounding length, and ties the pieces so ``sounding_events`` merges them
    back.
    """
    for element in list(stream_to_fix.recurse().notesAndRests):
        if element.duration.type != "complex":
            continue
        container = element.activeSite
        assert container is not None  # recurse() sets each element's activeSite to its container
        offset = element.offset
        pieces = element.splitAtDurations()
        container.remove(element)
        for piece in pieces:
            container.insert(offset, piece)
            offset += piece.duration.quarterLength


def dissolve_voices(score: stream.Stream) -> None:
    """Merge every measure's voices back into the measure in place, dropping the voice containers.

    Works around a music21 export crash on OMR output. Audiveris frequently emits measures whose
    voice contents overshoot the barline (it warns "No target duration ... check time signatures"),
    and it reuses a given voice id in only some measures. On export music21's ``makeRests`` gives
    each such voice an over-long rest and ``makeTies`` then tries to bridge it into the *next*
    measure's same-id voice via ``mNext.voices[vId]`` -- which raises ``KeyError`` when that measure
    has voices but not that id (see makeNotation.py). Flattening voices removes the id-matching step
    entirely; music21 re-derives consistent voices from the notes on export. All notes/rests are
    preserved at their absolute measure offsets, so pitches and durations are unchanged.
    """
    for measure in list(score.recurse().getElementsByClass(stream.Measure)):
        for voice in list(measure.voices):
            for element in list(voice):
                offset = voice.elementOffset(element)
                voice.remove(element)
                measure.insert(offset, element)
            measure.remove(voice)


class Hands(NamedTuple):
    """Which staves are the hands, and how that was decided.

    ``method`` is ``"clef"``, ``"register"`` or ``"order"``; ``"order"`` means the layout was
    ambiguous and the staff order was assumed. ``detail`` explains an ``"order"`` guess.
    """

    rh_index: int
    lh_index: int
    method: str
    detail: str | None = None


def detect_hands(score: stream.Score) -> Hands:
    """Decide which staff of a two-staff piano score is which hand. Pure: it never logs.

    This is the single place that makes the decision; the reducer, rewriter, analysis and
    reports all go through it so they can never disagree. Engravers and OMR tools do not agree on
    staff order, so position alone is the last resort. In order:

    1. Anything but exactly two parts is rejected (``ValueError``) before any caller mutates.
    2. One bass-clef staff plus one treble-clef staff: the bass staff is the LH.
    3. Otherwise (same clefs, or missing ones -- a treble-clef LH is legitimate): the staff with the
       lower mean pitch over the whole piece is the LH. Averaging keeps brief hand-crossings from
       flipping the answer.
    4. If the means are within ``_REGISTER_TIE_SEMITONES`` or a staff has no pitches, assume the
       conventional RH-then-LH order (LH last); ``method`` is then ``"order"``.

    Several stages call this on the same score, so logging is left to :func:`log_hands`, which one
    caller per run uses to report the decision once.
    """
    parts = list(score.parts)
    if len(parts) != 2:
        raise ValueError(
            "LH-only simplification requires a score with exactly 2 parts (RH staff + LH "
            f"staff); found {len(parts)}."
        )

    first_clef, second_clef = (_first_clef(part) for part in parts)
    if isinstance(first_clef, clef.BassClef) and isinstance(second_clef, clef.TrebleClef):
        return Hands(1, 0, "clef")
    if isinstance(second_clef, clef.BassClef) and isinstance(first_clef, clef.TrebleClef):
        return Hands(0, 1, "clef")

    first_mean, second_mean = (_mean_pitch(part) for part in parts)
    if first_mean is not None and second_mean is not None:
        if second_mean - first_mean >= _REGISTER_TIE_SEMITONES:
            return Hands(1, 0, "register")
        if first_mean - second_mean >= _REGISTER_TIE_SEMITONES:
            return Hands(0, 1, "register")
        detail = (
            f"the staves have nearly the same register (mean MIDI pitch {first_mean:.1f} and "
            f"{second_mean:.1f}, under {_REGISTER_TIE_SEMITONES:g} semitones apart)"
        )
    else:
        detail = "a staff has no notes"
    return Hands(0, 1, "order", detail)


def log_hands(hands: Hands) -> None:
    """Report a hand decision: INFO when clef or register decided it, WARNING when it was a guess."""
    if hands.method == "order":
        logger.warning(
            "Could not tell the hands apart by clef or register (%s); assuming part 2 is the left "
            "hand. If that is wrong, give the staves bass and treble clefs or put the left-hand "
            "staff second.",
            hands.detail,
        )
        return
    logger.info(
        "Left hand is part %d, chosen by %s.", hands.lh_index + 1, hands.method
    )


def locate_hands(score: stream.Score) -> tuple[int, int]:
    """Return ``(rh_index, lh_index)`` into ``score.parts``; see :func:`detect_hands`.

    Which accessor to use: :func:`detect_hands` when you also need to know *how* the hands were
    decided (reports, logging); this when you only need the indices (to pin a staff across a
    rewrite); :func:`split_hands` when you want the parts themselves.
    """
    hands = detect_hands(score)
    return hands.rh_index, hands.lh_index


def split_hands(score: stream.Score) -> tuple[stream.Part, stream.Part]:
    """Return ``(rh_part, lh_part)``; see :func:`locate_hands` for how they are chosen."""
    rh_index, lh_index = locate_hands(score)
    return score.parts[rh_index], score.parts[lh_index]


def _first_clef(part: stream.Part) -> clef.Clef | None:
    return part.recurse().getElementsByClass(clef.Clef).first()


def _pitched_members(element: note.NotRest) -> list[note.Note]:
    """The individual notes of a note or chord (a chord expands to its member notes)."""
    if isinstance(element, chord.Chord):
        return list(element.notes)
    return [element] if isinstance(element, note.Note) else []


def _mean_pitch(part: stream.Part) -> float | None:
    """Mean MIDI pitch of every sounding pitch in ``part`` (chords expanded), or None if silent."""
    midis = [int(member.pitch.midi) for element in part.recurse().notes for member in _pitched_members(element)]
    return sum(midis) / len(midis) if midis else None


class SoundingEvent(NamedTuple):
    """One sounding note of a staff; tuple order is the sort order."""

    bar: int
    offset: float  # quarter lengths from the bar's start
    duration: float  # quarter lengths, tie chains summed
    midi: int


class _TiedNote(NamedTuple):
    """A note awaiting tie-chaining in :func:`sounding_events`; tuple order is score order."""

    order: int  # position of the bar in the part (bar numbers can repeat in OMR output)
    bar: int
    offset: float
    duration: float
    tie: str  # music21 tie type, or "" for untied


def sounding_events(part: stream.Part) -> list[SoundingEvent]:
    """Return a staff's sounding content as sorted :class:`SoundingEvent` tuples.

    Built so two renderings of the same music compare equal regardless of notation layout:
    voices are flattened away, chords are expanded to one event per pitch, and a chain of tied
    notes of the same pitch collapses into a single event (positioned at its start) of the summed
    length. MusicXML export legitimately re-splits notes with ties at barlines and regroups voices,
    so comparing raw notes would false-fail; but a dropped tie leaves two events where the source
    had one, and a shifted onset, changed duration or changed pitch changes a tuple.

    Positions are per bar, never counted from the start of the piece: OMR input has irregular bar
    lengths that export normalizes, which shifts every later absolute onset even though each bar's
    contents are unchanged.
    """
    by_pitch: dict[int, list[_TiedNote]] = {}
    measures = list(part.getElementsByClass(stream.Measure)) or [part]
    for order, measure in enumerate(measures):
        number = int(measure.number) if isinstance(measure, stream.Measure) else 0
        for element in measure.recurse().notes:
            onset = round(float(element.getOffsetInHierarchy(measure)), 4)
            length = round(float(element.quarterLength), 4)
            for member in _pitched_members(element):
                tie_type = member.tie.type if member.tie is not None else ""
                by_pitch.setdefault(int(member.pitch.midi), []).append(
                    _TiedNote(order, number, onset, length, tie_type)
                )

    events: list[SoundingEvent] = []
    for midi, notes in by_pitch.items():
        notes.sort()
        _, bar, onset, length, chain_tie = notes[0]
        for _, next_bar, next_onset, next_length, next_tie in notes[1:]:
            if chain_tie in ("start", "continue") and next_tie in ("stop", "continue"):
                length = round(length + next_length, 4)
                chain_tie = next_tie
            else:
                events.append(SoundingEvent(bar, onset, length, midi))
                bar, onset, length, chain_tie = next_bar, next_onset, next_length, next_tie
        events.append(SoundingEvent(bar, onset, length, midi))
    events.sort()
    return events
