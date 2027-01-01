#!/usr/bin/env python3
from __future__ import annotations

import logging
from copy import deepcopy
from pathlib import Path
from typing import Any
from typing import Literal

from music21 import chord
from music21 import duration
from music21 import meter
from music21 import note
from music21 import pitch
from music21 import stream

from src.piano_learning.utils import metadata_utils
from src.piano_learning.utils import musicxml_rewriter
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils import score_utils
from src.piano_learning.utils import simplification_report
from src.piano_learning.utils.source_validation import validate_source

logger = logging.getLogger(__name__)

def ql(e: Any) -> float:
    try:
        return float(e.quarterLength)
    except Exception:
        return 0.0


def _compact_voicing(bucket: list[note.Note]) -> list[pitch.Pitch]:
    """Keep the bass and the lowest instance of each pitch class, within an octave of it."""
    by_pc: dict[int, pitch.Pitch] = {}
    for n in bucket:
        p = n.pitch
        if p.pitchClass not in by_pc or p.ps < by_pc[p.pitchClass].ps:
            by_pc[p.pitchClass] = p

    bass = min(p.ps for p in by_pc.values())
    pitches: list[pitch.Pitch] = []
    for p in by_pc.values():
        span = p.ps - bass
        if span > 12:
            # Change only the octave so flats and sharps keep their spelling.
            p = deepcopy(p)
            p.octave = p.implicitOctave - int(span // 12)
            if p.accidental is not None:
                # Let music21 decide again whether the accidental must be shown.
                p.accidental.displayStatus = None
        pitches.append(p)
    return sorted(pitches, key=lambda p: p.ps)


def reduce_left_hand_part_to_chords(
    lh_part: stream.Part,
    window: Literal["beat", "measure"] = "beat",
) -> stream.Part:
    """
    Reduce an arpeggiated/stirred LH part to block chords by aggregating notes per time
    window (beat or measure) into a chord at the window start, with duration equal to the
    window length. Each chord keeps the lowest pitch and spans at most an octave.

    Returns a new Part; the original is not modified.
    """
    out = stream.Part()
    out.id = lh_part.id
    out.partName = lh_part.partName or "LH (reduced)"

    measures = list(lh_part.getElementsByClass(stream.Measure))

    for m in measures:
        m_out = stream.Measure(number=m.number)
        # Copy local time signature if there is one
        if m.timeSignature:
            m_out.timeSignature = m.timeSignature

        ts = m.timeSignature or meter.TimeSignature("4/4")
        bar_q = float(ts.barDuration.quarterLength)
        beat_len = bar_q / max(1, ts.beatCount)

        # Build windows in local (measure) time
        if window == "measure":
            windows = [(0.0, bar_q)]
        else:
            # Beat windows
            n_beats = int(round(bar_q / beat_len))
            windows = [(i * beat_len, min((i + 1) * beat_len, bar_q)) for i in range(n_beats)]

        # Collect notes per window and emit a block chord at window start
        # Expand chords to their member notes
        measure_notes: list[note.Note] = []
        for el in m.flatten().getElementsByClass([note.Note, chord.Chord]):
            if isinstance(el, note.Note):
                if ql(el) > 0:
                    measure_notes.append(el)
            else:
                for nn in el.notes:
                    if ql(nn) > 0:
                        # Place a lightweight clone at the chord's offset
                        try:
                            nn2 = nn.clone()
                        except Exception:
                            nn2 = note.Note(nn.pitch)
                            nn2.duration.quarterLength = ql(nn)
                        nn2.offset = float(el.offset)
                        measure_notes.append(nn2)

        for ws, we in windows:
            # Notes that start in [ws, we)
            bucket = [n for n in measure_notes if ws <= float(n.offset) < we]
            if not bucket:
                continue

            pitches = _compact_voicing(bucket)
            dur = max(we - ws, 0.0)
            if len(pitches) == 1:
                el_out = note.Note(pitches[0])
            else:
                el_out = chord.Chord(pitches)
            el_out.duration = duration.Duration(dur if dur > 0 else beat_len)
            # Insert at window start in the measure's local time
            m_out.insert(ws, el_out)

        out.append(m_out)

    return out

def reduce_left_hand_in_score_to_chords(
    s: stream.Score,
    window: Literal["beat", "measure"] = "beat",
) -> stream.Score:
    """
    Return the same Score with the left-hand staff reduced to block chords in-place.

    The LH staff is chosen by ``score_utils.locate_hands`` (clef, then register), not by
    position, and a score that is not exactly two staves raises ``ValueError`` before anything is
    modified. Only LH measures are modified; the RH is preserved.
    """
    _, lh_index = score_utils.locate_hands(s)
    lh_part = s.parts[lh_index]
    reduced_lh = reduce_left_hand_part_to_chords(lh_part, window=window)

    # Replace contents of each LH measure with reduced chords while preserving measure containers
    orig_measures = list(lh_part.getElementsByClass(stream.Measure))
    reduced_measures = list(reduced_lh.getElementsByClass(stream.Measure))
    reduced_by_number = {m.number: m for m in reduced_measures}

    for m in orig_measures:
        rm = reduced_by_number.get(m.number)
        if rm is None:
            continue

        # Clear only musical events; keep measure-level attributes (TS, KS, clefs, barlines)
        for el in list(m.notesAndRests):
            try:
                m.remove(el)
            except Exception:
                pass

        # Insert reduced notes/chords at original local offsets
        for el in rm.getElementsByClass([note.Note, chord.Chord, note.Rest]):
            try:
                el2 = el.clone()
            except Exception:
                el2 = el
            m.insert(float(el.offset), el2)

    return s

def generate_simplified_musicxml_using_music21(
    musicxml_path: str, out_dir: str = ".", *, pdf_run: run_artifacts.RunProgress | None = None
) -> str | None:
    """
    Parse MusicXML, simplify the left hand to block chords, and write a new MusicXML.

    Leaves the same standardized run trail as the OpenAI backend where it applies:
    the simplified MusicXML, a simplification report, and a ``run_summary.json``
    (see ``run_artifacts`` and ``docs/DEBUGGING.md``). This backend is
    fully local, so there are no prompt/model/plan artifacts.
    """
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    validate_source(Path(musicxml_path), Path(out_dir), "music21", mode="local")
    window = "beat"
    # Log the request characteristics for parity with the OpenAI path (issue #72).
    logger.info("music21 simplification request: mode=local, window=%s", window)

    return _simplify(musicxml_path, out_dir, window, pdf_run=pdf_run)


def _simplify(
    musicxml_path: str, out_dir: str, window: Literal["beat", "measure"],
    *, pdf_run: run_artifacts.RunProgress | None = None,
) -> str:
    run = pdf_run or run_artifacts.RunProgress()
    failure = None
    report_highlights = None
    try:
        out_path = _export_simplified_score(musicxml_path, out_dir, window, run)
        run.export = "passed"
        run.stage = "report"
        # The comparison report is optional once the validated score is published.
        try:
            report = simplification_report.build_music21_report(musicxml_path, out_path)
            simplification_report.write_report(report, out_dir, Path(musicxml_path).stem)
            report_highlights = run_artifacts.report_highlights_from_report(report)
            logger.info("Simplification report: %s", simplification_report.summary_line(report))
        except Exception:
            logger.exception("Failed to build simplification report for music21 output.")
        return str(out_path)
    except (Exception, KeyboardInterrupt) as exc:
        failure = exc
        logger.error(
            "music21 simplification of %s failed (%s). No output written; any previous output is kept.",
            musicxml_path,
            exc,
        )
        raise
    finally:
        try:
            run.summary = run_artifacts.build_run_summary(
                input_source="musicxml",
                input_path=str(musicxml_path),
                stem=Path(musicxml_path).stem,
                simplifier="music21",
                outcome="failed" if failure is not None else "success",
                out_dir=out_dir,
                mode="local",
                request={"window": window},
                report_highlights=report_highlights,
                artifact_roles=["source_validation", "simplified_musicxml", "simplification_report"],
            )
            if pdf_run is None:
                run.finish(out_dir, failure)
        except Exception:
            logger.exception("Failed to write run summary for music21 output.")


def _export_simplified_score(
    musicxml_path: str, out_dir: str, window: Literal["beat", "measure"], run: run_artifacts.RunProgress
) -> Path:
    s = score_utils.load_score(musicxml_path)

    # Only the LH is rewritten. Its OMR voices are flattened first (see score_utils.dissolve_voices):
    # the reducer wants one voice and the rest-filling below would otherwise hit the same
    # music21 voice-id crash. The RH keeps its voices, and is written back as read
    # (score_utils.write_musicxml) so a polyphonic or malformed RH is never re-notated.
    # locate_hands also rejects unsupported part counts before anything is modified.
    hands = score_utils.detect_hands(s)
    score_utils.log_hands(hands)
    lh_index = hands.lh_index
    score_utils.dissolve_voices(s.parts[lh_index])

    # Reduce LH to block chords
    s_reduced = reduce_left_hand_in_score_to_chords(s, window=window)

    # Write simplified MusicXML
    basename = Path(musicxml_path).stem
    out_path = Path(run_artifacts.artifact_path(out_dir, basename, "simplified_musicxml"))
    # Preserve the source title/composer and drop music21's export placeholders
    # (source-filename title, "Music21" composer) before writing.
    metadata_utils.normalize_output_metadata(s_reduced, source_name=musicxml_path)
    # Without music21's re-notation pass nothing fills the LH's gaps, so rest them explicitly
    # (as that pass would) -- on the LH only.
    s_reduced.parts[lh_index].makeRests(fillGaps=True, inPlace=True)
    # Stage the export and verify it against the *original* source (not the in-memory copy, which
    # the reducer has already rewritten) before replacing any previous good file.
    run.stage = "export"
    staged_path = out_path.with_name(f".{out_path.stem}.tmp{out_path.suffix}")
    try:
        score_utils.write_musicxml(s_reduced, staged_path)
        musicxml_rewriter.validate_musicxml_against_source(musicxml_path, staged_path)
        staged_path.replace(out_path)
    finally:
        # Runs on Ctrl-C too; after a successful replace the staged file is already gone.
        staged_path.unlink(missing_ok=True)
    logger.info(f"Wrote simplified MusicXML to {out_path} using music21.")

    return out_path
