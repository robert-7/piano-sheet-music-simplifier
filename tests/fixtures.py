"""Reusable music21 score builders for regression tests.

See docs/TESTING.md for what each fixture exercises and why it exists.
"""
from pathlib import Path

from music21 import bar
from music21 import chord
from music21 import clef
from music21 import meter
from music21 import note
from music21 import stream
from music21 import tie

DATA_DIR = Path(__file__).parent / "data"


# Trimmed real Audiveris files in ``tests/data``, and the pathology each one pins down. Each ran
# "fine" before the right-hand-unchanged check existed, because music21's re-notation silently
# altered the right hand; each fails the check unless the right hand is written back as read.
REAL_OMR_FIXTURES = {
    "omr_voice_overshoot": "voice overshoots the barline, next bar lacks its id (KeyError)",
    "omr_bar_overshoot": "a note ends past the barline, export clips and spills it",
    "omr_overfull_bar": "a bar holds more beats than its time signature, export moves notes",
    "omr_overshooting_last_bar": "the last bar overshoots, export invents a bar the source lacks",
}


OMR_OVERFULL = {"omr_overfull_bar", "omr_bar_overshoot"}


def single_rest_xml() -> str:
    return (
        '<score-partwise><part id="P1"><measure number="1"><attributes>'
        '<divisions>1</divisions></attributes><note><rest/><duration>4</duration>'
        '</note></measure></part></score-partwise>'
    )


def real_omr_path(name: str) -> str:
    """
    Path to a trimmed, real Audiveris MusicXML under ``tests/data``.

    The synthetic builders below are clean by construction; these are the only fixtures that
    carry what OMR actually emits (see the provenance comment at the top of each file), so they
    are the regression gate for anything that reads the raw ``--pdf_path`` output.
    """
    return str(DATA_DIR / f"{name}.musicxml")


def two_measure_broken_arpeggio_score() -> stream.Score:
    """A 2-measure, 2-part score with a busy, arpeggiated LH to simplify."""
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    for number in (1, 2):
        rh_measure = stream.Measure(number=number)
        rh_measure.insert(0, note.Note("C5", quarterLength=4.0))
        rh.append(rh_measure)

        lh_measure = stream.Measure(number=number)
        # A full-measure broken-arpeggio pattern: 4 sixteenth notes per beat,
        # so the beat-window reduction has something to collapse.
        pattern = ["C2", "G2", "C3", "E3"] * 4
        for i, name in enumerate(pattern):
            lh_measure.insert(i * 0.25, note.Note(name, quarterLength=0.25))
        lh.append(lh_measure)

    score.append(rh)
    score.append(lh)
    return score


def alberti_bass_score() -> stream.Score:
    """A 2-measure score whose LH plays a classic Alberti pattern (low-high-mid-high)."""
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    chords = {1: ("C3", "E3", "G3"), 2: ("D3", "F3", "A3")}
    for number in (1, 2):
        rh_measure = stream.Measure(number=number)
        rh_measure.insert(0, note.Note("C5", quarterLength=4.0))
        rh.append(rh_measure)

        low, mid, high = chords[number]
        lh_measure = stream.Measure(number=number)
        alberti_pattern = [low, high, mid, high]
        for beat, name in enumerate(alberti_pattern):
            lh_measure.insert(float(beat), note.Note(name, quarterLength=1.0))
        lh.append(lh_measure)

    score.append(rh)
    score.append(lh)
    return score


def walking_bass_score() -> stream.Score:
    """A 2-measure score whose LH is already a simple single-note-per-beat line."""
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    lines = {1: ("C3", "D3", "E3", "F3"), 2: ("G3", "A3", "B3", "C4")}
    for number in (1, 2):
        rh_measure = stream.Measure(number=number)
        rh_measure.insert(0, note.Note("C5", quarterLength=4.0))
        rh.append(rh_measure)

        lh_measure = stream.Measure(number=number)
        for beat, name in enumerate(lines[number]):
            lh_measure.insert(float(beat), note.Note(name, quarterLength=1.0))
        lh.append(lh_measure)

    score.append(rh)
    score.append(lh)
    return score


def pickup_measure_score() -> stream.Score:
    """
    A score with a one-beat pickup (anacrusis) measure 0 in 4/4, followed by one full measure.

    ``paddingLeft`` marks the missing beats at the start of the bar, which is how music21
    (and MusicXML) represent a pickup: the measure's notated duration (1.0 ql) is shorter
    than the notated time signature's bar duration (4.0 ql).
    """
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    pickup_rh = stream.Measure(number=0)
    pickup_rh.timeSignature = meter.TimeSignature("4/4")
    pickup_rh.paddingLeft = 3.0
    pickup_rh.insert(0, note.Note("C5", quarterLength=1.0))
    rh.append(pickup_rh)

    pickup_lh = stream.Measure(number=0)
    pickup_lh.timeSignature = meter.TimeSignature("4/4")
    pickup_lh.paddingLeft = 3.0
    pickup_lh.insert(0, note.Note("C3", quarterLength=1.0))
    lh.append(pickup_lh)

    full_rh = stream.Measure(number=1)
    full_rh.insert(0, note.Note("D5", quarterLength=4.0))
    rh.append(full_rh)

    full_lh = stream.Measure(number=1)
    full_lh.insert(0, note.Note("D3", quarterLength=4.0))
    lh.append(full_lh)

    score.append(rh)
    score.append(lh)
    return score


def mismatched_voice_ids_score(voices_in_lh: bool = False) -> stream.Score:
    """
    A 2-measure score reproducing an Audiveris/OMR pathology that crashes music21 export.

    Measure 1's voiced staff carries an explicit voice ``'2'`` whose content overshoots the barline
    (music21 gives such voices an over-long rest when the source lacks a usable time
    signature -- Audiveris emits exactly this and warns "No target duration ... check time
    signatures"). Measure 2 has two voices (``'1'`` and ``'3'``), but none with id ``'2'``. On export music21's
    ``makeRests``/``makeTies`` tries ``mNext.voices['2']`` to tie the overshooting rest across
    the barline and raises ``KeyError('2')``. See ``score_utils.dissolve_voices``.

    The voiced staff is the RH (C5, D5) by default, or the LH (C3, D3) with ``voices_in_lh``; the
    other staff is a plain whole-note line.
    """

    def voiced_part(first: str, second: str) -> stream.Part:
        part = stream.Part()
        m1 = stream.Measure(number=1)
        m1.timeSignature = meter.TimeSignature("4/4")
        v1 = stream.Voice(id="1")
        v1.insert(0, note.Note(first, quarterLength=4.0))
        v2 = stream.Voice(id="2")
        # Overshoots the 4/4 bar (a breve rest, a single notatable symbol) so makeTies must
        # bridge into the next measure's voice '2'.
        v2.insert(0, note.Rest(quarterLength=8.0))
        m1.insert(0, v1)
        m1.insert(0, v2)
        part.append(m1)

        m2 = stream.Measure(number=2)
        v1b = stream.Voice(id="1")
        v1b.insert(0, note.Note(second, quarterLength=4.0))
        # A second voice is essential: music21 collapses a bar's lone voice on reload, which
        # leaves no voices to miss voice '2' and so no crash (the fixture would be vacuous).
        v3b = stream.Voice(id="3")
        v3b.insert(0, note.Rest(quarterLength=4.0))
        m2.insert(0, v1b)
        m2.insert(0, v3b)
        part.append(m2)
        return part

    def plain_part(first: str, second: str) -> stream.Part:
        part = stream.Part()
        for number, name in ((1, first), (2, second)):
            measure = stream.Measure(number=number)
            if number == 1:
                measure.timeSignature = meter.TimeSignature("4/4")
            measure.insert(0, note.Note(name, quarterLength=4.0))
            part.append(measure)
        return part

    score = stream.Score()
    if voices_in_lh:
        score.append(plain_part("C5", "D5"))
        score.append(voiced_part("C3", "D3"))
    else:
        score.append(voiced_part("C5", "D5"))
        score.append(plain_part("C3", "C3"))
    return score


def score_with_repeat_barlines() -> stream.Score:
    """A 2-measure score bracketed by a start repeat on measure 1 and an end repeat on measure 2."""
    score = stream.Score()
    rh = stream.Part()
    lh = stream.Part()

    m1_rh = stream.Measure(number=1)
    m1_rh.timeSignature = meter.TimeSignature("4/4")
    m1_rh.leftBarline = bar.Repeat(direction="start")
    m1_rh.insert(0, note.Note("C5", quarterLength=4.0))
    rh.append(m1_rh)

    m2_rh = stream.Measure(number=2)
    m2_rh.rightBarline = bar.Repeat(direction="end")
    m2_rh.insert(0, note.Note("D5", quarterLength=4.0))
    rh.append(m2_rh)

    m1_lh = stream.Measure(number=1)
    m1_lh.timeSignature = meter.TimeSignature("4/4")
    m1_lh.leftBarline = bar.Repeat(direction="start")
    pattern = ["C2", "G2", "C3", "E3"] * 4
    for i, name in enumerate(pattern):
        m1_lh.insert(i * 0.25, note.Note(name, quarterLength=0.25))
    lh.append(m1_lh)

    m2_lh = stream.Measure(number=2)
    m2_lh.rightBarline = bar.Repeat(direction="end")
    m2_lh.insert(0, chord.Chord(["D2", "A2"], quarterLength=4.0))
    lh.append(m2_lh)

    score.append(rh)
    score.append(lh)
    return score


def _busy_bass_measure(number: int) -> stream.Measure:
    """A bass-clef measure of 16th-note C2 G2 C3 E3 arpeggios, the figure the reducer simplifies."""
    measure = stream.Measure(number=number)
    measure.insert(0, clef.BassClef())
    for i, name in enumerate(["C2", "G2", "C3", "E3"] * 4):
        measure.insert(i * 0.25, note.Note(name, quarterLength=0.25))
    return measure


def reversible_staff_score(bass_first: bool = False) -> stream.Score:
    """
    A 2-measure, 2-staff score with explicit clefs whose staff order can be swapped.

    The treble staff carries a melody with a C5 tied across the barline (C5 whole, then C5 half
    + D5 half); the bass staff carries a busy 16th-note arpeggio. ``bass_first=True`` lists the
    bass staff first, the layout that makes a position-based "last part is LH" guess pick the
    melody instead of the accompaniment.
    """
    treble = stream.Part()
    bass = stream.Part()

    for number in (1, 2):
        rh_measure = stream.Measure(number=number)
        if number == 1:
            rh_measure.timeSignature = meter.TimeSignature("4/4")
            rh_measure.insert(0, clef.TrebleClef())
            held = note.Note("C5", quarterLength=4.0)
            held.tie = tie.Tie("start")
            rh_measure.insert(0, held)
        else:
            resolved = note.Note("C5", quarterLength=2.0)
            resolved.tie = tie.Tie("stop")
            rh_measure.insert(0, resolved)
            rh_measure.insert(2.0, note.Note("D5", quarterLength=2.0))
        treble.append(rh_measure)

        lh_measure = _busy_bass_measure(number)
        if number == 1:
            lh_measure.timeSignature = meter.TimeSignature("4/4")
        bass.append(lh_measure)

    score = stream.Score()
    for part in ([bass, treble] if bass_first else [treble, bass]):
        score.append(part)
    return score


def two_voice_rh_score() -> stream.Score:
    """
    A 1-measure score whose treble staff holds two simultaneous voices (E5 F5 G5 A5 quarters over
    C5 B4 halves) above a busy 16th-note bass.

    Dissolving the RH's voices into the measure and re-exporting writes the overlapping notes one
    after another and scrambles the melody, so this guards RH voices being left alone.
    """
    treble = stream.Part()
    rh_measure = stream.Measure(number=1)
    rh_measure.timeSignature = meter.TimeSignature("4/4")
    rh_measure.insert(0, clef.TrebleClef())
    upper = stream.Voice(id="1")
    for beat, name in enumerate(["E5", "F5", "G5", "A5"]):
        upper.insert(float(beat), note.Note(name, quarterLength=1.0))
    lower = stream.Voice(id="2")
    lower.insert(0, note.Note("C5", quarterLength=2.0))
    lower.insert(2.0, note.Note("B4", quarterLength=2.0))
    rh_measure.insert(0, upper)
    rh_measure.insert(0, lower)
    treble.append(rh_measure)

    bass = stream.Part()
    bass.append(_busy_bass_measure(1))

    score = stream.Score()
    score.append(treble)
    score.append(bass)
    return score


def wide_chord_score() -> stream.Score:
    """A repeated 3/4 bar with a 19-semitone reach, an inversion and a tied melody."""
    score = stream.Score()
    for hand in ("RH", "LH"):
        part = stream.Part(id=hand)
        measure = stream.Measure(number=1)
        measure.timeSignature = meter.TimeSignature("3/4")
        measure.leftBarline = bar.Repeat(direction="start")
        measure.rightBarline = bar.Repeat(direction="end")
        if hand == "RH":
            measure.clef = clef.TrebleClef()
            for kind in ("start", "stop"):
                melody = note.Note("C5")
                melody.tie = tie.Tie(kind)
                measure.append(melody)
            measure.append(note.Note("D5"))
        else:
            measure.clef = clef.BassClef()
            for pitches in (["C3", "A3", "G4"], ["E3", "G3", "C4"], ["F3", "A3", "C4"]):
                measure.append(chord.Chord(pitches))
        part.append(measure)
        score.insert(0, part)
    return score


def held_bass_score() -> stream.Score:
    """A half note, one silent beat and a final attack. Padding can hide a short hold."""
    score = walking_bass_score()
    measure = score.parts[1].measure(1)
    measure.remove(list(measure.notes))
    measure.append([note.Note("C3", quarterLength=2), note.Rest(), note.Note("F3")])
    return score


def inherited_compound_score() -> stream.Score:
    """Two 6/8 bars sharing one meter declaration, with six bass eighths each."""
    score = stream.Score()
    for hand in ("RH", "LH"):
        part = stream.Part(id=hand)
        for number in (1, 2):
            measure = stream.Measure(number=number)
            if number == 1:
                measure.timeSignature = meter.TimeSignature("6/8")
                measure.clef = clef.TrebleClef() if hand == "RH" else clef.BassClef()
            if hand == "RH":
                measure.append(note.Note("C5", quarterLength=3))
            else:
                for _ in range(6):
                    measure.append(note.Note("C3", quarterLength=0.5))
            part.append(measure)
        score.insert(0, part)
    return score
