"""Offline, known-answer checks of exported arrangements, independent of OMR.

The cases come from ``tests/fixtures.py``. The Docker image ships ``tests/`` (see
``.dockerignore``), so keep that file importable and update ``_expected`` with it.
"""
import argparse
import json
import subprocess
import sys
import time
from itertools import groupby
from itertools import zip_longest
from pathlib import Path

from music21 import bar
from music21 import meter
from music21 import stream
from pypdf import PdfReader

from src.piano_learning.utils import musicxml_rewriter
from src.piano_learning.utils import score_utils
from src.piano_learning.utils.score_utils import SoundingEvent
from tests import fixtures

CASES = {
    "arpeggio": fixtures.two_measure_broken_arpeggio_score,
    "wide": fixtures.wide_chord_score,
    "walking": fixtures.walking_bass_score,
    "hold": fixtures.held_bass_score,
    "pickup": fixtures.pickup_measure_score,
    "compound": fixtures.inherited_compound_score,
}
# Intermediate pianist's reach in the left hand. The analyser's own wide-chord
# threshold differs on purpose, so this check stays an independent oracle.
MAX_LH_SPAN_SEMITONES = 12
COMMAND_TIMEOUT_SECONDS = 90


def metrics(part: stream.Part) -> dict:
    """Measure attacks after merging ties. Include still-sounding pitches in reach."""
    measures = {}
    signature = meter.TimeSignature("4/4")
    for measure in part.getElementsByClass(stream.Measure):
        signature = measure.timeSignature or signature
        measures[measure.number] = (measure, signature)

    events = score_utils.sounding_events(part)
    active = []
    previous = None
    result = {"attacks": 0, "notes": len(events), "span": None, "jump": None}
    for (number, offset), onset in groupby(events, key=lambda e: (e.bar, e.offset)):
        measure, signature = measures[number]
        beat = signature.getBeatProportion(offset + measure.paddingLeft)
        now = float(measure.offset) + offset
        active = [(end, p) for end, p in active if end > now]
        active.extend((now + e.duration, e.midi) for e in onset)
        pitches = [p for _, p in active]
        bass = min(pitches)
        result["attacks"] += 1
        values = {"span": max(pitches) - bass}
        if previous is not None:
            values["jump"] = abs(bass - previous)
        for key, value in values.items():
            if result[key] is None or value > result[key]["semitones"]:
                result[key] = {"semitones": value, "bar": number, "beat": round(float(beat), 4)}
        previous = bass
    return result


def _repeat(mark):
    return (mark.direction, mark.times) if isinstance(mark, bar.Repeat) else None


def _structure(part):
    return [
        (m.number, m.timeSignature.ratioString if m.timeSignature else None,
         _repeat(m.leftBarline), _repeat(m.rightBarline))
        for m in part.getElementsByClass(stream.Measure)
    ]


def _lengths(part):
    return [float(m.highestTime) for m in part.getElementsByClass(stream.Measure)]


def _expected(name, source):
    if name == "arpeggio":
        return [SoundingEvent(m, beat, 1, p) for m in (1, 2) for beat in range(4) for p in (36, 40, 43)]
    if name == "wide":
        # Only the opening chord moves. Keep the inversion and last chord intact.
        return [SoundingEvent(1, 0, 1, p) for p in (48, 55, 57)] + source[3:]
    if name == "compound":
        return [SoundingEvent(m, beat, 1.5, 48) for m in (1, 2) for beat in (0, 1.5)]
    return source


def compare(name: str, source: Path, output: Path) -> dict:
    """Validate the files on disk, keeping structural checks independent of LH expectations."""
    musicxml_rewriter.validate_musicxml_against_source(source, output)
    original = score_utils.load_score(str(source))
    arranged = score_utils.load_score(str(output))
    rh, lh = score_utils.locate_hands(original)
    for hand, index in (("RH", rh), ("LH", lh)):
        if _structure(original.parts[index]) != _structure(arranged.parts[index]):
            raise ValueError(f"{hand} meter or repeats changed")
    if _lengths(original.parts[rh]) != _lengths(arranged.parts[rh]):
        raise ValueError("RH measure lengths changed")

    before, after = original.parts[lh], arranged.parts[lh]
    result = {"source": metrics(before), "output": metrics(after), "status": "pass"}
    expected = _expected(name, score_utils.sounding_events(before))
    actual = score_utils.sounding_events(after)
    lengths = _lengths(after)
    errors = []
    if lengths != _lengths(before):
        errors.append(f"LH measure lengths changed from {_lengths(before)} to {lengths}")
    span = result["output"]["span"]
    if span and span["semitones"] > MAX_LH_SPAN_SEMITONES:
        errors.append(
            "LH span {semitones} semitones at bar {bar}, beat {beat:g} exceeds {limit}".format(
                limit=MAX_LH_SPAN_SEMITONES, **span))
    for want, got in zip_longest(expected, actual):
        if want != got:
            errors.append(f"LH expected {want}, got {got}")
            break
    if errors:
        result["status"] = "fail"
        result["reason"] = ". ".join(errors)
    return result


def _extreme(value):
    return "{semitones} at {bar}/{beat:g}".format(**value) if value else "-"


def summary(results, seconds):
    lines = [
        "### Offline score checks",
        "",
        "Source to export. Span and bass jump show semitones at bar/beat.",
        "",
        "| Case | Result | Attacks | Notes | Span | Jump |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, row in results.items():
        cells = [name, row["status"]]
        for key in ("attacks", "notes", "span", "jump"):
            fmt = str if key in ("attacks", "notes") else _extreme
            cells.append(f"{fmt(row['source'][key])} to {fmt(row['output'][key])}" if "output" in row else "-")
        lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", f"Added runtime {seconds:.2f} seconds.", ""])
    for name, row in results.items():
        if "reason" in row:
            lines.append(f"- {name} ({row['status']}) {row['reason']}")
    return "\n".join(lines) + "\n"


def _command(directory, command, path):
    subprocess.run([
        sys.executable, "main.py", "--out-dir", str(directory), command, str(path),
    ], check=True, timeout=COMMAND_TIMEOUT_SECONDS)


def run(out: Path, *, render=False):
    """Use a fresh subdirectory so stale exports cannot satisfy the checks."""
    start = time.monotonic()
    root = out / "scores"
    root.mkdir(parents=True)
    results = {}
    for name, build in CASES.items():
        directory = root / name
        directory.mkdir()
        source = directory / f"{name}.musicxml"
        output = directory / f"{name}_simplified.musicxml"
        print(f"Checking {name}...", flush=True)
        try:
            build().write("musicxml", fp=str(source))
            _command(directory, "generate_simplified_musicxml", source)
            results[name] = compare(name, source, output)
            if render and name == "wide" and results[name]["status"] == "pass":
                _command(directory, "convert_musicxml_to_pdf", output)
                pdf = directory / "wide_simplified.MuseScore.pdf"
                if not PdfReader(pdf, strict=True).pages:
                    raise ValueError("No pages in wide chord PDF")
                rendered = compare(name, source, pdf.with_suffix(".musicxml"))
                if rendered["status"] != "pass":
                    raise ValueError(f"MuseScore input: {rendered['reason']}")
        except Exception as exc:  # noqa: BLE001 - isolate cases so every measurement is still published
            results.setdefault(name, {}).update(status="fail", reason=f"{type(exc).__name__}: {exc}")

    elapsed = time.monotonic() - start
    (out / "score_metrics.json").write_text(json.dumps(results, indent=2, allow_nan=False) + "\n")
    report = summary(results, elapsed)
    (out / "score_summary.md").write_text(report)
    print(report, flush=True)
    if any(row["status"] == "fail" for row in results.values()):
        raise ValueError("Score regression detected. See score_summary.md.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--render", action="store_true", help="Also render the wide chord with MuseScore")
    args = parser.parse_args()
    run(args.out, render=args.render)
