import logging
import os
import shlex
import shutil
from pathlib import Path

from src.piano_learning.utils import audiveris
from src.piano_learning.utils import metadata_utils
from src.piano_learning.utils.run_artifacts import raw_export_path
from src.piano_learning.utils.source_validation import SourceValidationError
from src.piano_learning.utils.source_validation import validate_source

logger = logging.getLogger(__name__)


def _log_repair_command(output_path: Path, out_dir: Path) -> None:
    """Suggest an unused sibling directory without creating repair artifacts."""
    blocked_dir = out_dir.resolve()
    base = blocked_dir.parent / f"{blocked_dir.name}-repair"
    repair_dir = base
    attempt = 2
    # lexists() is True for dangling symlinks and, unlike exists(), never raises OSError
    # (for example ENAMETOOLONG on Python 3.11 and 3.12), which would mask the validation error.
    while os.path.lexists(repair_dir):
        repair_dir = base.with_name(f"{base.name}-{attempt}")
        attempt += 1

    command = shlex.join(
        ["python3", "main.py", "--out-dir", str(repair_dir), "repair_musicxml", str(output_path.resolve())]
    )
    logger.warning(
        "Try repairing the exported MusicXML from the repository root:\n%s\n"
        "Review any candidate against the original PDF and resolve remaining findings. "
        "Then rerun generate_simplified_pdf --musicxml_path with the reviewed score in a fresh output directory.",
        command,
    )


def convert_pdf_to_musicxml(
    pdf_path: Path,
    out_dir: Path,
    prefer_rasterize: bool,
    dpi: int,
    *,
    simplifier: str | None = None,
):
    """Convert a PDF file to MusicXML using Audiveris."""
    result = audiveris.convert_pdf_to_musicxml(
        pdf_path=pdf_path,
        out_dir=out_dir,
        prefer_rasterize=prefer_rasterize,
        dpi=dpi,
    )

    logger.info(f"Audiveris outputs ({len(result.outputs)}):")
    for p in result.outputs:
        logger.info(f"  {p}")
    logger.info(f"Log: {result.log_path}")

    if len(result.outputs) != 1:
        raise RuntimeError(
            f"Expected Audiveris to produce a single merged MusicXML file for {pdf_path}, "
            f"but got {len(result.outputs)}: {', '.join(str(p) for p in result.outputs)}. "
            "This usually means the PDF was rasterized into per-page images before being "
            "passed to Audiveris, which exports one book per page."
        )

    output_path = result.outputs[0]
    # Preserve the evidence even if validation stops the run. A .raw suffix also
    # keeps this copy out of Audiveris output discovery on subsequent runs.
    shutil.copyfile(output_path, raw_export_path(output_path))
    try:
        validate_source(output_path, out_dir, simplifier, stage="conversion", pdf_path=pdf_path)
    except SourceValidationError:
        # Standalone conversion (no simplifier) has no simplification run to resume.
        if simplifier is not None:
            _log_repair_command(output_path, out_dir)
        raise

    # Audiveris only captures title/composer when it can OCR the printed text;
    # for image-only PDFs (and when OCR is unavailable) it emits none. Backfill
    # from the PDF's own document properties, but only where Audiveris left the
    # field blank so any OCR'd value keeps precedence.
    try:
        title, composer = metadata_utils.read_pdf_metadata(pdf_path)
        # Last resort when neither OCR nor PDF document properties yielded a title:
        # the source file name is usually the piece name. Precedence still holds --
        # backfill only writes fields Audiveris left blank, so any OCR'd title wins.
        if not title:
            title = metadata_utils.title_from_filename(pdf_path)
        if metadata_utils.backfill_musicxml_metadata(output_path, title=title, composer=composer):
            logger.info(
                "Backfilled MusicXML metadata from PDF document properties (title=%r, composer=%r).",
                title,
                composer,
            )
    except Exception:
        logger.warning("Failed to backfill MusicXML metadata from PDF; continuing.", exc_info=True)

    return output_path
