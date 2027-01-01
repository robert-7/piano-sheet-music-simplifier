"""Exercise the public offline pipeline in the image built by smoke_pdf.sh.

Run it as ``python -m scripts.smoke_pdf <output dir>`` from the repository root.
It imports the application package and reads ``tests/data/pdf_smoke.ly`` by a
relative path. The expected notes below mirror that exercise bar for bar.
"""
import json
import subprocess
import sys
from pathlib import Path

from music21 import stream
from PIL import Image
from pypdf import PdfReader

from scripts import check_scores
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils import score_utils
from src.piano_learning.utils.score_utils import SoundingEvent


LILYPOND_TIMEOUT_SECONDS = 120
PIPELINE_TIMEOUT_SECONDS = 600
RASTER_TIMEOUT_SECONDS = 180
# Right hand of tests/data/pdf_smoke.ly: E4 G4 A4 G4 / F4 A4 G4 F4 / E4 D4 E4 G4 / F4 E4 D4 E4.
# Written out here, not read from the pipeline, so a note Audiveris misreads fails the check.
RIGHT_HAND_PITCHES = [64, 67, 69, 67, 65, 69, 67, 65, 64, 62, 64, 67, 65, 64, 62, 64]


def read_hands(path: Path) -> tuple[list[SoundingEvent], list[SoundingEvent]]:
    """Reparse each stage from disk, including the file sent to MuseScore."""
    rh, lh = score_utils.split_hands(score_utils.load_score(str(path)))
    for part in (rh, lh):
        numbers = [m.number for m in part.getElementsByClass(stream.Measure)]
        if numbers != [1, 2, 3, 4]:
            raise ValueError(f"{path}: expected bars 1-4 in order, got {numbers} in {part.id}")
    return score_utils.sounding_events(rh), score_utils.sounding_events(lh)


def check_recognition(source: Path) -> tuple[list[SoundingEvent], list[SoundingEvent]]:
    """Check what Audiveris read, and return the right hand and the expected arrangement."""
    melody, bass = read_hands(source)
    quarters = [
        SoundingEvent(i // 4 + 1, i % 4, 1, pitch) for i, pitch in enumerate(RIGHT_HAND_PITCHES)
    ]
    if melody != quarters:
        raise ValueError(f"{source}: expected 16 RH quarter notes {quarters}, got {melody}")

    # The last bar switches from F-A to G-B halfway through.
    gb, fa = (55, 59), (53, 57)
    pairs = [gb] * 4 + [fa] * 4 + [gb] * 4 + [fa] * 2 + [gb] * 2
    eighths = [
        SoundingEvent(i // 4 + 1, i % 4 + j * 0.5, 0.5, pitch)
        for i, pair in enumerate(pairs)
        for j, pitch in enumerate(pair)
    ]
    if bass != eighths:
        raise ValueError(f"{source}: expected 32 alternating LH eighths, got {bass}")
    chords = [
        SoundingEvent(i // 4 + 1, i % 4, 1, pitch)
        for i, pair in enumerate(pairs)
        for pitch in pair
    ]
    return melody, chords


def check_arrangement(path: Path, melody: list[SoundingEvent], expected_chords: list[SoundingEvent]) -> None:
    rh, lh = read_hands(path)
    if rh != melody:
        raise ValueError(f"{path}: RH pitches or timing changed: {rh}")
    if lh != expected_chords:
        raise ValueError(f"{path}: expected 16 LH quarter chords, got {lh}")


def verify(out: Path) -> None:
    print("Checking recognition and simplification diagnostics...")
    summary = json.loads((out / run_artifacts.RUN_SUMMARY_FILENAME).read_text())
    if (summary["outcome"], summary["simplifier"], summary["mode"]) != ("success", "music21", "local"):
        raise ValueError(f"Expected successful local music21 run: {summary}")
    # Resolve both sides so ".." components and symlinks cannot escape the run directory.
    source = Path(summary["input"]["path"]).resolve()
    if not source.is_relative_to(out.resolve()) or not run_artifacts.raw_export_path(source).is_file():
        raise ValueError(f"Missing Audiveris export or raw backup in {out}: {source}")
    validation = json.loads((out / run_artifacts.SOURCE_VALIDATION_FILENAME).read_text())
    report = json.loads(run_artifacts.artifact_path(out, source.stem, "simplification_report").read_text())
    if validation["status"] != "passed" or report["measuresChanged"] != 4:
        raise ValueError(f"Expected clean source and four changed bars: {validation}, {report}")

    print("Checking MusicXML...")
    simplified = run_artifacts.artifact_path(out, source.stem, "simplified_musicxml")
    melody, chords = check_recognition(source)
    check_arrangement(simplified, melody, chords)

    print("Checking MuseScore input and PDF...")
    pdf = out / f"{simplified.stem}.MuseScore.pdf"
    # music21 re-exports the score beside the PDF before invoking MuseScore.
    check_arrangement(pdf.with_suffix(".musicxml"), melody, chords)
    if not PdfReader(pdf, strict=True).pages:
        raise ValueError(f"No pages in {pdf}")


def verify_rasterized(out: Path) -> None:
    """Require a thresholded PNG and a clean export of that page, even if the CLI exited zero."""
    page = out / "images" / "page-001.png"
    print(f"Checking rasterized page and OpenCV preprocessing: {page}", flush=True)
    # Poppler produces RGB. Decoding as grayscale here would hide a skipped cleanup step.
    with Image.open(page, formats=["PNG"]) as image:
        if image.mode != "L" or image.getextrema() != (0, 255) or any(image.histogram()[1:255]):
            raise ValueError(f"{page}: expected a single-channel PNG with both black and white pixels only")

    print("Checking rasterized source validation and recognition...", flush=True)
    exports = [p for p in out.rglob("*") if p.suffix in {".musicxml", ".xml", ".mxl"} and p.is_file()]
    if len(exports) != 1 or exports[0].stem != page.stem:
        raise ValueError(f"Expected one MusicXML export of {page.name} in {out}, got {exports}")
    source = exports[0].resolve()
    report = json.loads((out / run_artifacts.SOURCE_VALIDATION_FILENAME).read_text())
    if not source.is_relative_to(out.resolve()) or Path(report["source"]).resolve() != source:
        raise ValueError(f"Expected validation of the rasterized export in {out}, got {report['source']}")
    if report["status"] != "passed":
        raise ValueError(f"{source}: rasterized source validation failed ({report['status']})")
    check_recognition(source)


def run(out: Path) -> None:
    print("Engraving synthetic input with LilyPond...", flush=True)
    # LilyPond changes into the output directory before parsing its input.
    # Feed the score directly so lookup never depends on its search path.
    with Path("tests/data/pdf_smoke.ly").open("rb") as fixture:
        subprocess.run(
            ["lilypond", "-o", str(out / "exercise"), "-"],
            stdin=fixture, check=True, timeout=LILYPOND_TIMEOUT_SECONDS,
        )
    pdf = str(out / "exercise.pdf")
    direct = out / "direct"
    rasterized = out / "rasterized"
    print("Running generate_simplified_pdf (Audiveris, music21, MuseScore)...", flush=True)
    # A hung tool fails here, as an ordinary failure, so the workflow still saves the diagnostics.
    subprocess.run([
        sys.executable, "main.py", "--out-dir", str(direct), "generate_simplified_pdf",
        "--pdf_path", pdf, "--simplifier", "music21",
    ], check=True, timeout=PIPELINE_TIMEOUT_SECONDS)
    verify(direct)

    print("Running rasterized conversion (Poppler, OpenCV, Audiveris at 300 DPI)...", flush=True)
    subprocess.run([
        sys.executable, "main.py", "--out-dir", str(rasterized), "convert_pdf_to_musicxml",
        pdf, "--rasterize", "--dpi", "300",
    ], check=True, timeout=RASTER_TIMEOUT_SECONDS)
    verify_rasterized(rasterized)
    check_scores.run(out, render=True)
    print("PDF smoke passed")


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
