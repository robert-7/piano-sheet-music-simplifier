#!/usr/bin/env python3
"""
Extract a structured analysis bundle from a MusicXML (or any music21-readable) score
to assist with generating simplified piano arrangements (keep RH melody exact, simplify LH).

Why this exists (arranger's POV)
--------------------------------
When you ask for a "simplified arrangement," you usually want to keep the *melody* and the
*harmonic intent* while reducing *technical difficulty* (especially left-hand figures).
This script computes a compact, machine-friendly summary that answers:
- What meter/tempo grid am I aligning to?
- What keys and chords are implied, and how long do they last (harmonic rhythm)?
- What is the exact melody line to preserve?
- What is the bass/registration guidance for left-hand voicing?
- What texture is the LH using now (arpeggios, alberti, block chords, octaves, etc.)?
- Which notes are non-chord tones I can safely drop in a beginner arrangement?
- Where are cadences/phrases so the simplified accompaniment can breathe naturally?

Output JSON (high-level)
------------------------
metadata      : Barline-level scaffolding (meters, tempi, pickup, repeats/voltas)
keys          : Local key areas over time (for tonicizations & RN context)
harmonies     : Beat-aligned chord summary (root/quality/inversion + Roman numeral)
melody        : Exact preserved top-line (offset, pitch, duration, ties/ornaments)
bassline      : Lowest sounding line (guides LH root/voicing & register)
textureLH     : LH texture tags per measure range (e.g., brokenArpeggio → blockable)
nctMask       : Coarse non-chord-tone flags to prune busy notes safely
ranges        : Practical pitch ranges for RH/LH (for voicing limits)
cadences      : Simple cadence hits (V→I, V→vi) to shape LH arrivals
prescriptiveLH: Per-measure recommendations (shouldSimplify + targetTexture) for the LH

Usage
-----
    python main.py generate_analysis_of_musicxml /path/to/file.musicxml
"""
from __future__ import annotations

import copy
import json
import logging
from dataclasses import asdict
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any
from typing import Literal

from music21 import analysis
from music21 import bar
from music21 import chord
from music21 import interval
from music21 import key
from music21 import metadata as m21metadata
from music21 import meter
from music21 import note
from music21 import pitch
from music21 import roman
from music21 import spanner
from music21 import stream
from music21 import tempo

from src.piano_learning.utils import score_utils
from src.piano_learning.utils.source_validation import validate_source

logger = logging.getLogger(__name__)

# -------------------------------
# Utilities
# -------------------------------

def ql(e: Any) -> float:
    """Return element quarterLength with a safe fallback (0.0 if absent)."""
    try:
        return float(e.quarterLength)
    except Exception:
        return 0.0

def elem_offset(e: Any) -> float:
    """
    Absolute offset in the score hierarchy if available; otherwise local offset.
    Offsets let us align melody/harmony/bass events on the same timeline.
    """
    try:
        return float(e.getOffsetInHierarchy(e.getContextByClass(stream.Score) or e.getContextByClass(stream.Part)))
    except Exception:
        try:
            return float(e.offset)
        except Exception:
            return 0.0

def pitch_name(n: note.Note | pitch.Pitch) -> str:
    """Canonical pitch label with octave (e.g., 'D5')."""
    p = n if isinstance(n, pitch.Pitch) else n.pitch
    return p.nameWithOctave

def to_jsonable(obj: Any) -> Any:
    """Ensure all outputs are JSON-serializable (fallback to str for unknown types)."""
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    try:
        json.dumps(obj)
        return obj
    except TypeError:
        return str(obj)

def _utc_iso_now() -> str:
    """UTC timestamp in strict ISO-8601 with 'Z' suffix."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

def _detect_title(sc: stream.Score, fallback: str) -> str:
    """
    Best-effort title extraction:
    1) score.metadata.title
    2) first movement title
    3) fallback (usually filename stem)
    """
    md: m21metadata.Metadata | None = getattr(sc, "metadata", None)
    if md:
        if md.title:
            return str(md.title)
        # music21 stores movements in metadata.movementName sometimes
        if md.movementName:
            return str(md.movementName)
    return fallback

def _first_timesig(sc: stream.Score) -> meter.TimeSignature | None:
    """Return the first notated time signature found in the score, if any."""
    ts = sc.recurse().getElementsByClass(meter.TimeSignature)
    return ts[0] if ts else None

def _measure_duration_ql(ts: meter.TimeSignature | None) -> float | None:
    """Duration of one bar in quarterLength units for a given time signature."""
    if not ts:
        return None
    # barDuration.quarterLength handles compound meters correctly (e.g. 6/8 -> 3.0),
    # so we do not compute bar length from the numerator/denominator ourselves.
    return float(ts.barDuration.quarterLength)

def _has_measure_zero(sc: stream.Score) -> bool:
    """True if any part has a measure numbered 0 (common for anacrusis)."""
    for p in sc.parts:
        for m in p.getElementsByClass(stream.Measure)[:3]:
            if getattr(m, "number", None) == 0:
                return True
    return False

def _first_measure_is_pickup(sc: stream.Score) -> bool:
    """
    Heuristic: treat the very first notated measure as pickup if:
    - It is numbered 0; OR
    - Its notated duration is strictly less than the barDuration implied by the first time signature.
    This is robust across many engraved files; falls back to False if unknown.
    """
    if _has_measure_zero(sc):
        return True

    ts = _first_timesig(sc)
    bar_ql = _measure_duration_ql(ts)
    if bar_ql is None:
        return False

    # Compute the max actual duration across parts' first measures (to avoid empty staves biasing low)
    first_measure_qls = []
    for p in sc.parts:
        measures = p.getElementsByClass(stream.Measure)
        if not measures:
            continue
        m0 = measures[0]
        dur = sum(el.quarterLength for el in m0.flatten().notesAndRests if hasattr(el, "quarterLength"))
        first_measure_qls.append(dur)

    if not first_measure_qls:
        return False

    # If the fullest first measure is shorter than a full bar, assume pickup
    return max(first_measure_qls) + 1e-6 < bar_ql  # tiny epsilon for floating error

# -------------------------------
# Data classes for output schema
# -------------------------------

AnalysisMode = Literal["notatedGrid", "linearized"]

@dataclass
class Provenance:
    title: str
    sourceFile: str
    generatedAt: str  # ISO-8601 UTC timestamp
    analysisMode: AnalysisMode  # "notatedGrid" (default) or "linearized"

@dataclass
class Conventions:
    measureIndexing: Literal["1-based"]
    pickupMeasureZero: bool
    timebase: Literal["quarterLength"]
    pitchUnits: Literal["MIDI+spelled"]
    confidenceRange: Literal["[0,1]"]

@dataclass
class TimeSigSpan:
    """A time signature in effect starting at a given measure (e.g., 3/4 → waltz feel)."""
    mStart: int
    sig: str

@dataclass
class TempoSpan:
    """A tempo change in effect starting at a given measure (qpm = quarter-notes per minute)."""
    mStart: int
    qpm: float

@dataclass
class RepeatInfo:
    """
    Repeat/volta indicators help keep the simplified version structurally identical,
    even if we reduce the density of notes inside the repeated sections.
    """
    type: str  # 'repeatStart', 'repeatEnd', or 'volta'
    measures: list[int]

@dataclass
class Metadata:
    """Bar-grid context for aligning all reductions cleanly."""
    timeSignatures: list[TimeSigSpan]
    tempi: list[TempoSpan]
    pickupBeats: float
    repeats: list[RepeatInfo]

@dataclass
class KeyArea:
    """Local key at a measure start; supports RN analysis and cadence detection."""
    mStart: int
    localKey: str

@dataclass
class HarmonyEvent:
    """
    Beat-aligned harmony snapshot; determines chord tones vs non-chord tones and
    guides LH block-chord selection & duration (harmonic rhythm).
    """
    offset: float
    qLen: float
    root: str | None
    quality: str | None
    inversion: int | None
    rn: str | None

@dataclass
class MelodyEvent:
    """
    Exact top-line to preserve: the simplified arrangement should keep this intact.
    """
    offset: float
    pitch: str
    qLen: float
    tie: bool
    ornament: str | None

@dataclass
class BassEvent:
    """
    Lowest pitch per onset from chordified score; useful for LH root/voicing and register.
    """
    offset: float
    pitch: str
    qLen: float

@dataclass
class TextureSpan:
    """
    LH texture over a range of measures, e.g., 'brokenArpeggio' → candidate to replace with blocks.
    """
    mRange: tuple[int, int]
    pattern: str
    smallestUnit: str

@dataclass
class NCTEvent:
    """
    Non-chord-tone (NCT) mask. Coarse flags to identify notes we can usually drop safely
    (passing/neighbor/suspension-like) when simplifying accompaniment.
    """
    offset: float
    part: str
    pitch: str
    isChordTone: bool
    nctType: str | None
    keep: bool

@dataclass
class Ranges:
    """Pitch ranges per hand for ergonomic voicing constraints in the simplified LH."""
    RH: dict[str, str]
    LH: dict[str, str]

@dataclass
class Cadence:
    """Cadence touch-points to time stronger LH arrivals or pedal placements."""
    mEnd: int
    type: str
    key: str

@dataclass
class PrescriptiveMeasure:
    """
    A per-measure *recommendation* (not a command) for the LH simplification.

    Unlike the descriptive extractors, this says what the arranger *should* do:
    whether the measure's LH is busy enough to warrant reduction and, if so,
    what target texture to aim for. Authority is "recommend" so a downstream LLM
    may override with musical justification (see issue #47).
    """
    number: int
    shouldSimplify: bool
    targetTexture: str  # one of simplification_plan.ALLOWED_TEXTURES, e.g. block/dyad/preserve
    reason: str
    confidence: float  # [0,1]
    authority: Literal["recommend"]

# -------------------------------
# Extractors
# -------------------------------

def build_provenance(score: stream.Score, source_path: Path, analysis_mode: AnalysisMode = "notatedGrid") -> Provenance:
    """
    Build the 'provenance' block.

    Why:
      - 'title' and 'sourceFile' provide traceability and human context.
      - 'generatedAt' makes runs comparable and cacheable.
      - 'analysisMode' disambiguates whether repeats/voltas are respected (notatedGrid)
        or unfolded for linear playback analytics (linearized).
    """
    title = _detect_title(score, fallback=source_path.stem)
    prov = Provenance(
        title=title,
        sourceFile=str(source_path.name),
        generatedAt=_utc_iso_now(),
        analysisMode=analysis_mode,
    )
    return prov


def build_conventions(score: stream.Score) -> Conventions:
    """
    Build the 'conventions' block.

    Why:
      - 'measureIndexing' declares bar-numbering policy (1-based for printed parity).
      - 'pickupMeasureZero' flags whether the pickup is notated as measure 0 (common)
        or folded into measure 1 with shortened duration.
      - 'timebase' fixes rhythmic units (music21 uses quarterLength).
      - 'pitchUnits' standardize pitch representation for downstream tools (MIDI ints + spelled names).
      - 'confidenceRange' normalizes detector outputs to [0,1] for easy merging.
    """
    conventions = Conventions(
        measureIndexing="1-based",
        pickupMeasureZero=_has_measure_zero(score) or _first_measure_is_pickup(score),
        timebase="quarterLength",
        pitchUnits="MIDI+spelled",
        confidenceRange="[0,1]",
    )
    return conventions


def extract_metadata(s: stream.Score) -> Metadata:
    """
    Collect meter, tempo, pickup (if anacrusis), and repeats/voltas.

    music21 represents volta brackets as ``spanner.RepeatBracket`` objects, not a
    ``bar.Volta`` class (which does not exist on typical installs and would raise
    AttributeError). Repeat *barlines* (:|| and ||:) remain ``bar.Repeat``, so the
    two are gathered separately: repeat barlines from each measure, voltas from the
    first part's RepeatBracket spanners.
    """
    ts_map: list[TimeSigSpan] = []
    tempo_map: list[TempoSpan] = []
    repeat_info: list[RepeatInfo] = []

    # Time signatures by measure start
    for m in s.parts[0].getElementsByClass(stream.Measure):
        ts = m.timeSignature
        if ts:
            ts_map.append(TimeSigSpan(mStart=m.number, sig=ts.ratioString))

    # Tempi by measure start
    for m in s.parts[0].getElementsByClass(stream.Measure):
        tms = m.getElementsByClass(tempo.MetronomeMark)
        if tms:
            qpm = float(tms[0].number) if tms[0].number is not None else 0.0
            tempo_map.append(TempoSpan(mStart=m.number, qpm=qpm))

    # Pickup detection (anacrusis): if first bar is shorter than time-signature bar length
    pickup_beats = 0.0
    try:
        first_m = s.parts[0].measure(1)
        if first_m and first_m.timeSignature:
            expected = first_m.timeSignature.barDuration.quarterLength
            actual = sum(ql(e) for e in first_m.notesAndRests)
            if actual < expected:  # positive pickup length
                pickup_beats = expected - actual
    except Exception:
        pass

    # Repeat barlines (start/end)
    first_part = s.parts[0]
    for m in first_part.getElementsByClass(stream.Measure):
        if m.leftBarline and isinstance(m.leftBarline, bar.Repeat):
            if getattr(m.leftBarline, "direction", None) == "start":
                repeat_info.append(RepeatInfo(type="repeatStart", measures=[m.number]))
        if m.rightBarline and isinstance(m.rightBarline, bar.Repeat):
            if getattr(m.rightBarline, "direction", None) == "end":
                repeat_info.append(RepeatInfo(type="repeatEnd", measures=[m.number]))

    # Volta brackets via spanners
    # A RepeatBracket spans a set of measures; we approximate the measure numbers covered.
    for rb in first_part.recurse().getElementsByClass(spanner.RepeatBracket):
        covered_measures = []
        try:
            spanned = rb.getSpannedElements()
            for el in spanned:
                meas = el.getContextByClass(stream.Measure)
                if meas is not None:
                    covered_measures.append(int(meas.number))
        except Exception:
            pass
        if not covered_measures and hasattr(rb, "number"):
            # fallback: if we only know the number label, record the current measure if available
            m = first_part.measure(1)
            covered_measures = [m.number] if m else []
        if covered_measures:
            covered_measures = sorted(set(covered_measures))
            repeat_info.append(RepeatInfo(type="volta", measures=covered_measures))

    return Metadata(timeSignatures=ts_map, tempi=tempo_map, pickupBeats=float(pickup_beats), repeats=repeat_info)


def detect_key_map(s: stream.Score, window_measures: int = 4) -> list[KeyArea]:
    """
    Slide a window over measures and detect local keys.
    - Helps Roman numeral labeling remain contextually correct in tonicizations.
    - window_measures can be tuned for faster changes vs stability.
    """
    key_areas: list[KeyArea] = []
    part0 = s.parts[0]
    measures = list(part0.getElementsByClass(stream.Measure))
    n = len(measures)
    last_key_name = None
    for i in range(0, n, window_measures):
        start_m = measures[i].number
        end_idx = min(i + window_measures, n)
        seg = stream.Stream()
        for j in range(i, end_idx):
            # append copies of the note elements (not iterators/lists) so the
            # temporary analysis segment never shares/moves elements from the
            # source score.
            for nEl in measures[j].flatten().notes:
                seg.append(copy.deepcopy(nEl))
        try:
            kd = analysis.discrete.KrumhanslSchmuckler()
            k = kd.getSolution(seg)
            key_name = f"{k.tonic.name} {k.mode}"
        except Exception:
            key_name = "Unknown"
        if key_name != last_key_name:
            key_areas.append(KeyArea(mStart=start_m, localKey=key_name))
            last_key_name = key_name
    return key_areas


def describe_chord_quality(c: chord.Chord) -> tuple[str | None, int | None]:
    """
    Return a simple (quality, inversion) tuple based on triad/7th where possible.
    This is enough for deciding block-chord voicings in the LH.
    """
    try:
        if c.isTriad():
            return (c.quality, c.inversion())
        if c.isSeventh():
            return (c.quality + "7", c.inversion())
        return ("other", c.inversion())
    except Exception:
        return (None, None)


def extract_harmonies(s: stream.Score) -> list[HarmonyEvent]:
    """
    Per-beat harmonies with Roman numerals in local keys.
    Output is descriptive: one event per notated beat window (see ``score_utils.beat_windows``),
    with the onset and length clipped to what actually sounds inside that window, so an offset
    need not fall on a beat and ``qLen`` need not equal the beat length. Downstream tools may use these to infer chord-tone status
    and harmonic rhythm.
    """
    chordified_score = s.chordify()
    # Normalize to a Stream/Part-like object; do not call removeDuplicates (may not exist)
    ch = chordified_score.parts[0] if isinstance(chordified_score, stream.Score) and chordified_score.parts else chordified_score
    events: list[HarmonyEvent] = []

    # Measure→key map for local RN; use a sane default if unknown
    key_map = detect_key_map(s)
    def key_at_measure(mno: int) -> str:
        current = "C major"
        for ka in key_map:
            if mno >= ka.mStart:
                current = ka.localKey
            else:
                break
        return current

    # Include held chords on later beats without inventing attacks in the reducer.
    for m in ch.getElementsByClass(stream.Measure):
        chords = list(m.getElementsByClass(chord.Chord))
        for start, end in score_utils.beat_windows(m):
            cands = [c for c in chords if c.offset < end and c.offset + c.quarterLength > start]
            if not cands:
                continue
            c = max(cands, key=lambda x: len(x.pitches))
            onset = max(start, float(min(x.offset for x in cands)))
            release = min(end, float(max(x.offset + x.quarterLength for x in cands)))
            off = float(m.offset) + onset
            root = c.root().name if c.root() else None
            quality, inv = describe_chord_quality(c)

            rn_text = None
            try:
                lk = key_at_measure(m.number)
                tonic, mode = lk.split()
                rn_obj = roman.romanNumeralFromChord(c, key.Key(tonic, mode))
                rn_text = rn_obj.figure
            except Exception:
                rn_text = None

            events.append(HarmonyEvent(offset=off, qLen=release - onset, root=root, quality=quality, inversion=inv, rn=rn_text))

    # Merge consecutive identical harmonies → harmonic rhythm
    merged: list[HarmonyEvent] = []
    for ev in events:
        if merged:
            prev = merged[-1]
            adjacent = abs(prev.offset + prev.qLen - ev.offset) < 1e-6
            if adjacent and (ev.root, ev.quality, ev.inversion, ev.rn) == (
                prev.root, prev.quality, prev.inversion, prev.rn
            ):
                prev.qLen += ev.qLen
                continue
        merged.append(ev)
    return merged


def _hands_or_none(s: stream.Score) -> tuple[stream.Part, stream.Part] | None:
    """
    ``(rh, lh)`` for a two-staff score, else None.

    Analysis is descriptive and runs before the simplify step enforces the two-staff contract,
    so a one-part (or 3+ part) score returns None here instead of raising; the simplify step is
    what rejects it. Callers decide what None means (some fall back to the first part, which is
    an arbitrary staff for 3+ parts). Hand roles come from ``score_utils.split_hands`` (clef,
    then register), never from staff position.
    """
    if len(s.parts) != 2:
        return None
    return score_utils.split_hands(s)


def extract_melody(s: stream.Score) -> list[MelodyEvent]:
    """
    Extract a single top-line melody to preserve exactly.
    Reads the RH staff (see ``score_utils.locate_hands``), merges ties, and flags ornaments.
    Confidence is reduced where voices cross or ornaments obscure the principal line.
    """
    mel: list[MelodyEvent] = []
    hands = _hands_or_none(s)
    if hands is not None:
        rh_source = hands[0]
    else:
        # Not a two-staff score: describe the first staff rather than fail (see _hands_or_none).
        rh_source = s.parts[0] if s.parts else s
    rh = rh_source.flatten().notesAndRests
    for n in rh:
        if isinstance(n, note.Note):
            tie = bool(n.tie and n.tie.type in ("start", "continue", "stop"))
            orn = None
            try:
                if n.expressions:
                    orn = n.expressions[0].classes[0]
            except Exception:
                pass
            mel.append(MelodyEvent(offset=elem_offset(n), pitch=pitch_name(n), qLen=ql(n), tie=tie, ornament=orn))
        elif isinstance(n, chord.Chord):
            # Use highest note of an RH chord as the melodic head
            hn = max(n.notes, key=lambda x: x.pitch.midi)
            tie = bool(hn.tie and hn.tie.type in ("start", "continue", "stop"))
            mel.append(MelodyEvent(offset=elem_offset(hn), pitch=pitch_name(hn), qLen=ql(hn), tie=tie, ornament=None))
    return mel


def extract_bassline(s: stream.Score) -> list[BassEvent]:
    """
    Lowest sounding pitch per onset from a chordified view of the score.
    Helps choose LH roots and comfortable registration for block chords.
    """
    out: list[BassEvent] = []
    ch = s.chordify()
    for e in ch.recurse().getElementsByClass(chord.Chord):
        b = e.bass()
        if b:
            out.append(BassEvent(offset=elem_offset(e), pitch=pitch_name(b), qLen=ql(e)))
    return out


def classify_lh_texture(s: stream.Score) -> list[TextureSpan]:
    """
    Coarse LH texture classification by measure.
    Tags: 'block', 'brokenArpeggio', 'alberti', 'octaves', 'stride', 'other'.
    Used to decide where and how to replace busy figures with simpler blocks.
    """
    hands = _hands_or_none(s)
    if hands is None:
        return []

    lh = hands[1]
    spans: list[TextureSpan] = []

    def smallest_unit(measure: stream.Measure) -> str:
        min_q = 999.0
        for n in measure.notesAndRests:
            if ql(n) > 0:
                min_q = min(min_q, ql(n))
        if min_q >= 1.0:
            return "quarter"
        if min_q >= 0.5:
            return "eighth"
        if min_q >= 0.25:
            return "sixteenth"
        return "thirty-second"

    measures = list(lh.getElementsByClass(stream.Measure))
    for m in measures:
        pattern = "other"
        notes_in_m = [n for n in m.flatten().notes if isinstance(n, note.Note)]
        chords_in_m = list(m.flatten().getElementsByClass(chord.Chord))
        octaves_ratio = 0.0
        if notes_in_m:
            num_oct = sum(1 for j in range(1, len(notes_in_m))
                          if abs(interval.notesToInterval(notes_in_m[j-1], notes_in_m[j]).semitones) in (12, 24))
            octaves_ratio = num_oct / max(1, len(notes_in_m) - 1)

        if chords_in_m and len(chords_in_m) >= max(1, len(notes_in_m) // 3):
            pattern = "block"
        elif octaves_ratio > 0.5:
            pattern = "octaves"
        elif len(notes_in_m) >= 4:
            # Alberti (approx): low-high-mid-high
            mids = [n.pitch.midi for n in notes_in_m[:4]]
            if len(mids) == 4:
                rel = [mids[1] > mids[0], mids[2] < mids[1], mids[3] > mids[2]]
                if rel == [True, True, True]:
                    pattern = "alberti"
            # Broken arpeggio: mostly ascending or descending
            asc = sum(1 for j in range(1, len(notes_in_m)) if notes_in_m[j].pitch.midi > notes_in_m[j-1].pitch.midi)
            desc = sum(1 for j in range(1, len(notes_in_m)) if notes_in_m[j].pitch.midi < notes_in_m[j-1].pitch.midi)
            if max(asc, desc) >= int(0.7 * (len(notes_in_m) - 1)):
                pattern = "brokenArpeggio"

        # Stride feel: multiple large leaps + clustered chords present
        if pattern == "other" and len(notes_in_m) >= 2:
            big_leaps = sum(1 for j in range(1, len(notes_in_m))
                            if abs(notes_in_m[j].pitch.midi - notes_in_m[j-1].pitch.midi) >= 12)
            if big_leaps >= 2 and chords_in_m:
                pattern = "stride"

        spans.append(TextureSpan(mRange=(m.number, m.number), pattern=pattern, smallestUnit=smallest_unit(m)))

    # Merge adjacent identical tags for readability
    merged: list[TextureSpan] = []
    for sp in spans:
        if merged and sp.pattern == merged[-1].pattern and sp.smallestUnit == merged[-1].smallestUnit and sp.mRange[0] == merged[-1].mRange[1] + 1:
            merged[-1].mRange = (merged[-1].mRange[0], sp.mRange[1])
        else:
            merged.append(sp)
    return merged


def build_nct_mask(s: stream.Score, harmonies: list[HarmonyEvent]) -> list[NCTEvent]:
    """
    Coarse chord-tone vs. NCT tagging relative to the nearest harmony event.
    Descriptive only: emits binary/typed classification (passing, neighbor, suspension, etc.),
    links to resolution targets, and includes confidence.
    """
    # Build a simple lookup by time
    h_times = [(h.offset, h) for h in harmonies]
    h_times.sort(key=lambda x: x[0])

    def harmony_at(t: float) -> HarmonyEvent | None:
        last = None
        for off, h in h_times:
            if t >= off:
                last = h
            else:
                break
        return last

    events: list[NCTEvent] = []

    for pi, p in enumerate(s.parts):
        part_name = p.partName or f"Part{pi+1}"
        prev_note: note.Note | None = None
        prev_time: float | None = None

        # Iterate over notes and rests; expand chords into their notes
        for el in p.flatten().notesAndRests:
            if isinstance(el, note.Rest):
                continue

            t = elem_offset(el)
            # Collect note(s) at this onset
            if isinstance(el, note.Note):
                onset_notes = [el]
            elif isinstance(el, chord.Chord):
                onset_notes = list(el.notes)
            else:
                continue

            h = harmony_at(t)
            chord_tones = set()
            if h and h.root:
                chord_tones = {h.root.lower()}

            weak = (getattr(el, "beatStrength", 0.0) or 0.0) < 0.5
            time_advanced = prev_time is None or abs(t - prev_time) > 1e-6

            for n_single in onset_notes:
                is_ct = n_single.pitch.name.lower() in chord_tones
                nct_type = None
                keep = is_ct

                # Only classify via interval when moving to a new onset time
                if not is_ct and prev_note is not None and time_advanced:
                    intv = abs(interval.notesToInterval(prev_note, n_single).semitones)
                    if intv in (1, 2) and weak:
                        nct_type = "passing"
                    elif intv in (1, 2) and not weak:
                        nct_type = "suspOrApp"
                    else:
                        nct_type = "other"

                events.append(
                    NCTEvent(
                        offset=t,
                        part=part_name,
                        pitch=pitch_name(n_single),
                        isChordTone=is_ct,
                        nctType=nct_type,
                        keep=keep,
                    )
                )

            # After processing all notes at this onset, update prev references
            prev_note = onset_notes[-1]
            prev_time = t

    return events


def extract_ranges(s: stream.Score) -> Ranges:
    """Compute RH/LH pitch bounds for ergonomic voicing targets in the simplified LH."""
    def part_range(p: stream.Part) -> dict[str, str]:
        # Expand chords to their member pitches and compute min/max by MIDI
        min_midi = None
        max_midi = None
        for el in p.flatten().getElementsByClass([note.Note, chord.Chord]):
            if isinstance(el, note.Note):
                cand_midis = [el.pitch.midi]
            else:
                cand_midis = [n.pitch.midi for n in el.notes]
            for m in cand_midis:
                min_midi = m if min_midi is None or m < min_midi else min_midi
                max_midi = m if max_midi is None or m > max_midi else max_midi
        if min_midi is None or max_midi is None:
            return {"min": "", "max": ""}
        # Convert MIDI back to pitch labels using a temporary Note
        return {
            "min": note.Note(min_midi).nameWithOctave,
            "max": note.Note(max_midi).nameWithOctave,
        }

    hands = _hands_or_none(s)
    if hands is not None:
        rh = part_range(hands[0])
        lh = part_range(hands[1])
    elif len(s.parts) == 1:
        # Single part: rough split by pitch median to emulate RH/LH bounds
        p = s.parts[0]
        # Collect all MIDI values, expanding chords
        all_midis: list[int] = []
        for el in p.flatten().getElementsByClass([note.Note, chord.Chord]):
            if isinstance(el, note.Note):
                all_midis.append(el.pitch.midi)
            else:
                all_midis.extend(n.pitch.midi for n in el.notes)
        if all_midis:
            sorted_midis = sorted(all_midis)
            median_midi = sorted_midis[len(sorted_midis) // 2]
            rh_midis = [m for m in all_midis if m >= median_midi]
            lh_midis = [m for m in all_midis if m < median_midi]
            rh = {
                "min": note.Note(min(rh_midis)).nameWithOctave if rh_midis else "",
                "max": note.Note(max(rh_midis)).nameWithOctave if rh_midis else "",
            }
            lh = {
                "min": note.Note(min(lh_midis)).nameWithOctave if lh_midis else "",
                "max": note.Note(max(lh_midis)).nameWithOctave if lh_midis else "",
            }
        else:
            rh = {"min": "", "max": ""}
            lh = {"min": "", "max": ""}
    else:
        rh = {"min": "", "max": ""}
        lh = {"min": "", "max": ""}
    return Ranges(RH=rh, LH=lh)


def detect_cadences(harmonies: list[HarmonyEvent], key_map: list[KeyArea]) -> list[Cadence]:
    """
    Very simple cadence detector: looks for V→I (PAC/IAC bucket) and deceptive V→vi.
    Even a coarse cadence map helps place stronger LH arrivals and pedal releases.
    """
    out: list[Cadence] = []
    last_rn = None
    for h in harmonies:
        rn = h.rn or ""
        if last_rn:
            pair = (last_rn.upper().replace(" ", ""), rn.upper().replace(" ", ""))
            if pair[0].startswith("V") and (pair[1] == "I" or pair[1].startswith("I")):
                out.append(Cadence(mEnd=-1, type="PAC/IAC", key=key_map[-1].localKey if key_map else "Unknown"))
            elif pair[0].startswith("V") and pair[1].startswith("VI"):
                out.append(Cadence(mEnd=-1, type="Deceptive", key=key_map[-1].localKey if key_map else "Unknown"))
        last_rn = rn
    return out

# -------------------------------
# Prescriptive layer (recommendations)
# -------------------------------

# LH figures at these smallest units are "busy" enough that continuous playing is
# hard for a beginner and a reduction is usually worth recommending.
BUSY_SMALLEST_UNITS = {"eighth", "sixteenth", "thirty-second"}
# Textures whose difficulty comes from constant motion; reducing to blocks helps.
SIMPLIFIABLE_PATTERNS = {"brokenArpeggio", "alberti", "stride"}
FAST_TEMPO_QPM = 120.0
# Hand span (semitones) beyond which continuous LH figures are also ergonomically hard.
WIDE_SPAN_SEMITONES = 16  # a tenth


def _confidence_for_unit(smallest_unit: str, tempo_qpm: float) -> float:
    """Confidence that a busy figure should be reduced, scaled by unit and tempo."""
    base = {"eighth": 0.5, "sixteenth": 0.75, "thirty-second": 0.9}.get(smallest_unit, 0.4)
    if tempo_qpm and tempo_qpm >= FAST_TEMPO_QPM:
        base += 0.1
    return round(min(1.0, base), 2)


def _tempo_at(measure_number: int, tempi: list[TempoSpan]) -> float:
    """Return the tempo (qpm) in effect at a measure, or 0.0 if unknown."""
    current = 0.0
    for span in sorted(tempi, key=lambda item: item.mStart):
        if span.mStart <= measure_number:
            current = span.qpm
        else:
            break
    return current


def _lh_span_semitones_by_measure(s: stream.Score) -> dict[int, int]:
    """Left-hand pitch span (semitones) per measure, for measures with >=1 note."""
    hands = _hands_or_none(s)
    if hands is None:
        return {}
    lh = hands[1]
    spans: dict[int, int] = {}
    for m in lh.getElementsByClass(stream.Measure):
        midis: list[int] = []
        for el in m.flatten().getElementsByClass([note.Note, chord.Chord]):
            if isinstance(el, chord.Chord):
                midis.extend(p.midi for p in el.pitches)
            else:
                midis.append(el.pitch.midi)
        if midis:
            spans[int(m.number)] = max(midis) - min(midis)
    return spans


def build_prescriptive_analysis(
    s: stream.Score,
    *,
    texture_spans: list[TextureSpan] | None = None,
    metadata: Metadata | None = None,
) -> list[PrescriptiveMeasure]:
    """
    Recommend, per measure, whether the LH should be simplified and to what texture.

    Descriptive extractors say what the music *is*; this says what to *do* about
    it. It reuses existing signals (texture, tempo, LH span) rather than adding a
    new theory engine, and marks every recommendation as "recommend" so the LLM
    keeps final musical judgment. Optional precomputed inputs let callers avoid
    recomputing analysis that ``build_analysis_bundle`` already produced.
    """
    texture_spans = texture_spans if texture_spans is not None else classify_lh_texture(s)
    if not texture_spans:
        # No LH texture (e.g. single-part score); nothing to recommend.
        return []
    metadata = metadata if metadata is not None else extract_metadata(s)
    span_semitones_by_measure = _lh_span_semitones_by_measure(s)

    recommendations: list[PrescriptiveMeasure] = []
    for span in texture_spans:
        start, end = span.mRange
        for number in range(int(start), int(end) + 1):
            tempo_qpm = _tempo_at(number, metadata.tempi)
            unit = span.smallestUnit
            busy = unit in BUSY_SMALLEST_UNITS
            wide_span = span_semitones_by_measure.get(number, 0) > WIDE_SPAN_SEMITONES
            tempo_clause = " under a fast tempo" if tempo_qpm >= FAST_TEMPO_QPM else ""
            span_clause = "; wide LH span" if wide_span else ""

            if span.pattern in SIMPLIFIABLE_PATTERNS and busy:
                recommendations.append(
                    PrescriptiveMeasure(
                        number=number,
                        shouldSimplify=True,
                        targetTexture="block",
                        reason=f"{span.pattern} at {unit} density{tempo_clause}{span_clause}; reduce to block chords",
                        confidence=_confidence_for_unit(unit, tempo_qpm),
                        authority="recommend",
                    )
                )
            elif span.pattern == "octaves" and busy:
                recommendations.append(
                    PrescriptiveMeasure(
                        number=number,
                        shouldSimplify=True,
                        targetTexture="dyad",
                        reason=f"busy octaves at {unit}{tempo_clause}; sustain as dyads",
                        confidence=round(max(0.0, _confidence_for_unit(unit, tempo_qpm) - 0.1), 2),
                        authority="recommend",
                    )
                )
            else:
                recommendations.append(
                    PrescriptiveMeasure(
                        number=number,
                        shouldSimplify=False,
                        targetTexture="preserve",
                        reason=f"{span.pattern} at {unit} is already beginner-appropriate",
                        confidence=0.5,
                        authority="recommend",
                    )
                )
    return recommendations

# -------------------------------
# Orchestrator
# -------------------------------

def build_analysis_bundle(path: str) -> dict[str, Any]:
    """
    Parse the score and assemble the full analysis bundle that a downstream
    "simplify the accompaniment, keep the melody" engine can consume.
    """
    s = score_utils.load_score(path)

    provenance = build_provenance(s, source_path=Path(path))
    conventions = build_conventions(s)
    metadata = extract_metadata(s)
    keys = detect_key_map(s)
    harmonies = extract_harmonies(s)
    melody = extract_melody(s)
    bassline = extract_bassline(s)
    left_hand_texture = classify_lh_texture(s)
    nct_mask = build_nct_mask(s, harmonies)
    ranges = extract_ranges(s)
    cadences = detect_cadences(harmonies, keys)
    prescriptive = build_prescriptive_analysis(
        s,
        texture_spans=left_hand_texture,
        metadata=metadata,
    )

    bundle = {
        "provenance": asdict(provenance),
        "conventions": asdict(conventions),
        "metadata": asdict(metadata),
        "keys": [asdict(k) for k in keys],
        "harmonies": [asdict(h) for h in harmonies],
        "melody": [asdict(m) for m in melody],
        "bassline": [asdict(b) for b in bassline],
        "textureLH": [asdict(t) for t in left_hand_texture],
        "nctMask": [asdict(e) for e in nct_mask],
        "ranges": asdict(ranges),
        "cadences": [asdict(c) for c in cadences],
        "prescriptiveLH": [asdict(p) for p in prescriptive],
    }
    return to_jsonable(bundle)

def generate_analysis_of_musicxml(musicxml_path: str,
                                  out_dir: str = ".") -> None:
    """
    CLI entry point: build the analysis bundle and write it to
    ``<out_dir>/<stem>_analysis.json``.
    """
    validate_source(Path(musicxml_path), Path(out_dir), stage="analysis")
    bundle = build_analysis_bundle(musicxml_path)

    # Write to JSON file in out_dir with _analysis suffix
    basename = Path(musicxml_path).stem
    out_path = Path(out_dir) / f"{basename}_analysis.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, ensure_ascii=False)
    logger.info(f"Wrote analysis to {out_path}")
