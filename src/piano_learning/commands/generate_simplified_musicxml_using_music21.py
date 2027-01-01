#!/usr/bin/env python3
from __future__ import annotations

import logging
from copy import deepcopy
from pathlib import Path
from typing import Literal

from music21 import chord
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


def _members(event: note.Note | chord.Chord) -> list[note.Note]:
    return list(event.notes) if isinstance(event, chord.Chord) else [event]


def _write_run(target: stream.Measure, run: list[note.Note | chord.Chord]) -> None:
    """Collapse contiguous attacks only. Preserve a playable singleton verbatim."""
    if not run:
        return
    first = run[0]
    members = [member for event in run for member in _members(event)]
    if len(run) == 1:
        heights = [n.pitch.ps for n in members]
        if max(heights) - min(heights) <= 12:
            target.insert(first.offset, deepcopy(first))
            return

    pitches = _compact_voicing(members)
    result = note.Note(pitches[0]) if len(pitches) == 1 else chord.Chord(pitches)
    if len(run) == 1:
        # Compaction can reorder a sustained chord. Follow each tied tone
        # by pitch class rather than assigning a tie to the whole chord.
        ties = {n.pitch.pitchClass: n.tie for n in members if n.tie}
        for member in _members(result):
            member.tie = deepcopy(ties.get(member.pitch.pitchClass))
    result.quarterLength = run[-1].offset + run[-1].quarterLength - first.offset
    target.insert(first.offset, result)


def _reduce_measure(source: stream.Measure, window: Literal["beat", "measure"]) -> stream.Measure:
    target = stream.Measure(number=source.number)
    target.paddingLeft = source.paddingLeft
    target.paddingRight = source.paddingRight
    if source.timeSignature:
        target.timeSignature = deepcopy(source.timeSignature)

    windows = score_utils.beat_windows(source) if window == "beat" else [(0.0, float(source.highestTime))]
    flat = source.flatten()
    # Overlapping OMR voices need explicit releases and ties before we can
    # treat them as a single sequence of attacks.
    if not flat.isSequence():
        flat = source.chordify()
    events = list(flat.notesAndRests)
    for start, end in windows:
        run: list[note.Note | chord.Chord] = []
        for event in events:
            if not start <= event.offset < end:
                continue
            if not isinstance(event, (note.Note, chord.Chord)) or event.quarterLength == 0:
                _write_run(target, run)
                run = []
                target.insert(event.offset, deepcopy(event))
                continue

            # Keep tied or sustained attacks separate on both sides. A wide
            # held chord still needs the same reach limit as a short one.
            sustained = event.offset + event.quarterLength > end or any(n.tie for n in _members(event))
            if sustained or (run and run[-1].offset + run[-1].quarterLength != event.offset):
                _write_run(target, run)
                run = []
            if sustained:
                _write_run(target, [event])
            else:
                run.append(event)
        _write_run(target, run)
    return target


def reduce_left_hand_part_to_chords(
    lh_part: stream.Part,
    window: Literal["beat", "measure"] = "beat",
) -> stream.Part:
    """Reduce adjacent left-hand attacks within each beat or measure in a new part.

    Keep the original onset and release of each run. Rests, ties and sustained
    notes separate runs so the reduction cannot fill silence or retrigger a bass.
    """
    out = stream.Part()
    out.id = lh_part.id
    out.partName = lh_part.partName or "LH (reduced)"
    for measure in lh_part.getElementsByClass(stream.Measure):
        out.insert(measure.offset, _reduce_measure(measure, window))
    return out


def reduce_left_hand_in_score_to_chords(
    s: stream.Score,
    window: Literal["beat", "measure"] = "beat",
) -> stream.Score:
    """
    Return the same Score with the left-hand staff reduced to block chords in-place.

    The LH staff is chosen by ``score_utils.locate_hands`` (clef, then register), not by
    position, and a score that is not exactly two staves raises ``ValueError`` before anything is
    modified. Only LH measures are modified; the RH is preserved. The LH part's OMR voices are
    flattened in place first (``score_utils.dissolve_voices``), so the input score is mutated even
    before the reduction is written back.
    """
    _, lh_index = score_utils.locate_hands(s)
    lh_part = s.parts[lh_index]
    score_utils.dissolve_voices(lh_part)
    reduced_lh = reduce_left_hand_part_to_chords(lh_part, window=window)

    # Replace contents of each LH measure with reduced chords while preserving measure containers
    orig_measures = list(lh_part.getElementsByClass(stream.Measure))
    reduced_measures = list(reduced_lh.getElementsByClass(stream.Measure))
    # Printed measure numbers can repeat. Pair bars in score order.
    if len(orig_measures) != len(reduced_measures):
        raise ValueError(
            f"Left-hand part {lh_part.id!r} has {len(orig_measures)} measures but the reduction "
            f"produced {len(reduced_measures)}"
        )
    for m, rm in zip(orig_measures, reduced_measures, strict=True):
        for event in list(m.notesAndRests):
            m.remove(event)
        for event in rm.notesAndRests:
            m.insert(event.offset, event)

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

    # Only the LH is rewritten. The reducer flattens its OMR voices first (see
    # score_utils.dissolve_voices): it wants one voice and the rest-filling below would
    # otherwise hit the same music21 voice-id crash. The RH keeps its voices, and is written back as read
    # (score_utils.write_musicxml) so a polyphonic or malformed RH is never re-notated.
    # locate_hands also rejects unsupported part counts before anything is modified.
    hands = score_utils.detect_hands(s)
    score_utils.log_hands(hands)
    lh_index = hands.lh_index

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
    for measure in s_reduced.parts[lh_index].getElementsByClass(stream.Measure):
        measure.makeRests(fillGaps=True, inPlace=True)
        score_utils.split_complex_durations(measure)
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
