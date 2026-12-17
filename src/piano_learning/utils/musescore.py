import logging
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from music21 import environment
from pypdf import PdfReader

from src.piano_learning.utils import build_utils
from src.piano_learning.utils import score_utils

logger = logging.getLogger(__name__)


def _detect_musescore() -> str | None:
    """
    Detect the MuseScore executable on the system, preferring a Flatpak wrapper if present.

    Returns:
        str | None: The path to the MuseScore executable if found, otherwise None.
    """
    # Prefer your Flatpak wrapper if you created it:
    wrapper = Path("/usr/local/bin/musescore")
    if wrapper.exists():
        logger.debug(f"Found musescore at: {wrapper} (using wrapper)")
        return str(wrapper)
    # Otherwise, try native binaries
    for name in ("musescore", "mscore", "musescore3"):
        p = shutil.which(name)
        if p:
            logger.debug(f"Found musescore at: {p} (using native binary)")
            return p
    logger.warning("Could not find musescore executable.")
    return None


def convert_musicxml_to_pdf(musicxml_path: str, out_dir: Path, overwrite: bool = False) -> Path:
    """
    Render a MusicXML/MXL file to PDF with MuseScore.
    Output file is <stem>.MuseScore.pdf in the same directory.

    Returns: Path to the generated PDF.
    Raises:  FileNotFoundError if input doesn't exist; RuntimeError if MuseScore fails.
    """
    src = Path(musicxml_path).resolve()
    if not src.exists():
        raise FileNotFoundError(src)

    mscore = _detect_musescore()
    if not mscore:
        raise RuntimeError("MuseScore executable not found.")

    stem = src.stem
    us = environment.UserSettings()
    us["musicxmlPath"] = mscore
    us['musescoreDirectPNGPath'] = mscore
    dst = out_dir / f"{stem}.MuseScore.pdf"

    if build_utils.needs_build(src, dst, overwrite=overwrite):
        logger.info(f"Converting {src} to {dst} with MuseScore...")
        score = score_utils.load_score(str(src))
        # A renderer can exit successfully without writing anything. Use a fresh
        # directory on the destination filesystem so only this run can supply the PDF.
        with TemporaryDirectory(dir=out_dir) as staging:
            staged = Path(staging) / dst.name
            score.write("musicxml.pdf", fp=str(staged))
            if not staged.is_file() or not staged.stat().st_size:
                raise RuntimeError(f"MuseScore produced no PDF for {src}.")
            with staged.open("rb") as stream:
                if not PdfReader(stream, strict=True).pages:
                    raise RuntimeError(f"MuseScore produced a PDF with no pages for {src}.")

            # Keep music21's renderer input available for diagnostics and the PDF smoke test.
            staged.with_suffix(".musicxml").replace(dst.with_suffix(".musicxml"))
            staged.replace(dst)
    else:
        logger.info(f"Skipping {dst}, already up to date.")

    return dst
