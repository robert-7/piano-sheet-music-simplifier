#!/usr/bin/env python3
import argparse
import logging
import os
from datetime import datetime
from pathlib import Path

from src.piano_learning.utils import fs_utils
from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils.source_validation import SourceValidationError

try:
    import dotenv
except ImportError:  # pragma: no cover - exercised indirectly in lightweight environments
    dotenv = None

logger = logging.getLogger(__name__)

SIMPLIFIER_MUSIC21 = "music21"
SIMPLIFIER_OPENAI = "openai"
DEFAULT_LOG_LEVEL = "INFO"

if dotenv is not None:
    dotenv.load_dotenv(dotenv_path=dotenv.find_dotenv(usecwd=True), override=False)


def add_simplifier_args(parser: argparse.ArgumentParser, *, include_manual: bool) -> None:
    """
    Adds simplifier-selection arguments to a sub-command.
    """
    parser.add_argument(
        "--simplifier",
        choices=[SIMPLIFIER_MUSIC21, SIMPLIFIER_OPENAI],
        default=SIMPLIFIER_MUSIC21,
        help="Which simplifier backend to use (default: music21).",
    )
    if include_manual:
        parser.add_argument(
            "--manual",
            action="store_true",
            help="Generate OpenAI prompt files only; requires --simplifier openai.",
        )
    parser.add_argument(
        "--use-agent",
        action="store_true",
        default=False,
        help=(
            "Use the experimental OpenAI Agents SDK when --simplifier=openai. "
            "The default OpenAI path uses the Responses API in background mode."
        ),
    )
    # Backward-compatible alias for older command examples.
    parser.add_argument("--music21", dest="legacy_music21", action="store_true", help=argparse.SUPPRESS)
    # Backward-compatible no-op: OpenAI uses background mode unless --use-agent is set.
    parser.add_argument(
        "--run-model-response-in-background",
        dest="legacy_background_mode",
        action="store_true",
        help=argparse.SUPPRESS,
    )


def resolve_simplifier(args: argparse.Namespace) -> str:
    """
    Resolves the simplifier backend, honoring the deprecated --music21 flag.
    """
    if getattr(args, "legacy_music21", False):
        return SIMPLIFIER_MUSIC21
    return getattr(args, "simplifier", SIMPLIFIER_MUSIC21)


def validate_simplifier_args(args: argparse.Namespace) -> None:
    """
    Validates the selected simplifier and related flags.
    """
    simplifier = resolve_simplifier(args)
    if getattr(args, "manual", False) and simplifier != SIMPLIFIER_OPENAI:
        raise ValueError("--manual requires --simplifier openai.")
    if getattr(args, "use_agent", False) and simplifier != SIMPLIFIER_OPENAI:
        raise ValueError("--use-agent requires --simplifier openai.")


def resolve_log_level() -> int:
    """
    Resolves the configured log level from LOG_LEVEL in the environment or .env.
    """
    raw_value = os.getenv("LOG_LEVEL", DEFAULT_LOG_LEVEL).strip().upper()
    level = logging.getLevelName(raw_value)
    if not isinstance(level, int):
        raise ValueError(
            f"Invalid LOG_LEVEL={raw_value!r}. Expected one of DEBUG, INFO, WARNING, ERROR, or CRITICAL."
        )
    return level


def log_generate_simplified_pdf_context(args: argparse.Namespace) -> None:
    """
    Logs the raw and resolved arguments used by generate_simplified_pdf.
    """
    simplifier = resolve_simplifier(args)
    input_source = "pdf" if args.pdf_path else "musicxml"
    openai_execution_mode = "disabled"
    if simplifier == SIMPLIFIER_OPENAI:
        openai_execution_mode = "agent" if args.use_agent else "responses_background"

    logger.debug(
        "generate_simplified_pdf raw args: pdf_path=%s, musicxml_path=%s, simplifier=%s, "
        "use_agent=%s, legacy_music21=%s, legacy_background_mode=%s, out_dir=%s",
        args.pdf_path,
        args.musicxml_path,
        getattr(args, "simplifier", None),
        args.use_agent,
        getattr(args, "legacy_music21", False),
        getattr(args, "legacy_background_mode", False),
        args.out_dir,
    )
    logger.debug(
        "generate_simplified_pdf resolved context: input_source=%s, resolved_simplifier=%s, "
        "openai_execution_mode=%s",
        input_source,
        simplifier,
        openai_execution_mode,
    )


def run_simplification_backend(
    musicxml_path: str | Path,
    out_dir: Path,
    simplifier: str,
    *,
    use_agent: bool = False,
    pdf_run: run_artifacts.RunProgress | None = None,
) -> str | Path | None:
    """
    Runs the selected simplifier backend and returns the generated MusicXML path.
    """
    if simplifier == SIMPLIFIER_MUSIC21:
        from src.piano_learning.commands import generate_simplified_musicxml_using_music21

        logger.info("Using simplifier backend: music21")
        return generate_simplified_musicxml_using_music21.generate_simplified_musicxml_using_music21(
            str(musicxml_path),
            str(out_dir),
            pdf_run=pdf_run,
        )

    from src.piano_learning.commands import generate_simplified_musicxml_using_ai

    if use_agent:
        logger.info("Using simplifier backend: openai (experimental Agents SDK)")
    else:
        logger.info("Using simplifier backend: openai (Responses API background mode)")

    return generate_simplified_musicxml_using_ai.generate_simplified_musicxml(
        str(musicxml_path),
        out_dir,
        use_agent=use_agent,
        pdf_run=pdf_run,
    )


def generate_simplified_pdf(args: argparse.Namespace) -> None:
    """Own the overall outcome until the renderer has produced a PDF."""
    source = args.pdf_path or args.musicxml_path
    if not source:
        logger.error("Either --pdf_path or --musicxml_path must be provided.")
        raise SystemExit(1)

    simplifier = resolve_simplifier(args)
    out_dir = args.out_dir
    run = run_artifacts.RunProgress(pdf_path=args.pdf_path)
    # The new summary is written only after rendering, so drop an earlier run's summary now.
    # If this process is killed mid-render, a missing summary is better than a stale success.
    try:
        (Path(out_dir) / run_artifacts.RUN_SUMMARY_FILENAME).unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove the previous run summary in %s.", out_dir, exc_info=True)
    try:
        musicxml_path = args.musicxml_path
        if args.pdf_path:
            run.stage = "conversion"
            from src.piano_learning.commands import convert_pdf_to_musicxml

            musicxml_path = convert_pdf_to_musicxml.convert_pdf_to_musicxml(
                args.pdf_path, out_dir, False, 400, simplifier=simplifier
            )
            if not musicxml_path:
                raise RuntimeError("Conversion produced no MusicXML.")

        run.stage = "simplification"
        simplified = run_simplification_backend(
            musicxml_path, out_dir, simplifier, use_agent=args.use_agent, pdf_run=run
        )
        if not simplified:
            raise RuntimeError("Simplification produced no MusicXML.")

        run.stage = "render"
        from src.piano_learning.commands import convert_musicxml_to_pdf

        outputs = convert_musicxml_to_pdf.convert_musicxml_to_pdf(
            str(simplified), out_dir=out_dir, convert_with_lilypond=False, convert_with_musescore=True, overwrite=True
        )
        if not outputs or not all(path.is_file() and path.stat().st_size for path in outputs.values()):
            raise RuntimeError("Rendering produced no PDF.")
        run.render = "passed"
        run.stage = "summary"
        run.finish(out_dir)
    except (Exception, KeyboardInterrupt) as exc:
        logger.exception("Error processing %s at stage=%s. Logs in %s: %s", source, run.stage, out_dir, exc)
        # Source validation already published its detailed findings and summary.
        if not isinstance(exc, SourceValidationError):
            try:
                if run.summary is None:
                    run.summary = run_artifacts.build_run_summary(
                        input_source="pdf" if args.pdf_path else "musicxml",
                        input_path=str(source),
                        stem=source.stem,
                        simplifier=simplifier,
                        outcome="failed",
                        out_dir=out_dir,
                    )
                run.finish(out_dir, exc)
            except Exception:
                logger.exception("Failed to write PDF failure summary.")
        if isinstance(exc, KeyboardInterrupt):
            raise
        raise SystemExit(1) from None


def build_parser() -> argparse.ArgumentParser:
    """
    Builds the command-line argument parser.

    This parser provides sub-commands for processing piano music files, including:
    - Converting PDFs to MusicXML
    - Analyzing MusicXML files
    - Generating simplified MusicXML files
    - Converting MusicXML to PDF

    Each sub-command expects input files from 'user/input/' and writes outputs to a date-stamped
    directory under 'user/output/*/'.
    External tools (e.g., Audiveris, LilyPond, MuseScore) are invoked as needed.

    See README.md for usage examples and setup instructions.
    """
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    default_out_dir = Path(f"./user/output/{timestamp}")

    # Create the top-level parser with sub-commands
    parser = argparse.ArgumentParser(
        description="Process sheet music files: analyze harmony, convert to PDF, or process PDFs."
    )
    subparsers = parser.add_subparsers(dest="command", required=True, help="Available commands")
    parser.add_argument("--out-dir", type=Path, default=default_out_dir, help="Path to the output directory.")

    # --- Sub-parser for generate_simplified_pdf ---
    pdf_simplifier_parser = subparsers.add_parser("generate_simplified_pdf", help="Simplify a PDF file.")
    pdf_simplifier_parser.add_argument("--pdf_path", type=Path, help="Path to the input PDF")
    pdf_simplifier_parser.add_argument("--musicxml_path", type=Path, help="Path to the input MusicXML")
    add_simplifier_args(pdf_simplifier_parser, include_manual=False)

    # --- Sub-parser for convert_pdf_to_musicxml ---
    pdf_parser = subparsers.add_parser("convert_pdf_to_musicxml", help="Convert a PDF to MusicXML using Audiveris.")
    pdf_parser.add_argument("pdf_path", type=Path, help="Path to the input PDF")
    pdf_parser.add_argument(
        "--rasterize",
        action="store_true",
        help=(
            "Rasterize the PDF to per-page images before running Audiveris, instead of letting "
            "Audiveris read the PDF directly. Only produces a single merged MusicXML file for "
            "single-page input; multi-page input will emit one file per page."
        ),
    )
    pdf_parser.add_argument("--dpi", type=int, default=400, help="DPI for rasterization")

    repair_parser = subparsers.add_parser(
        "repair_musicxml", help="Write and validate a separate MusicXML candidate for review."
    )
    repair_parser.add_argument("musicxml_path", type=Path, help="Original MusicXML or MXL file")
    repair_parser.add_argument(
        "--ai-pdf", type=Path, metavar="PDF",
        help="Send this entire PDF and flagged measure data to OpenAI for optional repair (may incur charges).",
    )

    # --- Sub-parser for generate_analysis_of_musicxml ---
    analyze_parser = subparsers.add_parser(
        "generate_analysis_of_musicxml",
        help="Perform harmony analysis on a MusicXML file.",
    )
    analyze_parser.add_argument("musicxml_path", help="Path to the MusicXML or MXL file")

    # --- Sub-parser for generate_simplified_musicxml ---
    simplify_parser = subparsers.add_parser(
        "generate_simplified_musicxml",
        help="Generate a simplified version of the piece in a given MusicXML file (as a MusicXML file).",
    )
    simplify_parser.add_argument("musicxml_path", help="Path to the original MusicXML or MXL file")
    add_simplifier_args(simplify_parser, include_manual=True)

    # --- Sub-parser for apply_simplification_plan ---
    apply_plan_parser = subparsers.add_parser(
        "apply_simplification_plan",
        help="Apply a structured LH simplification-plan JSON file to a MusicXML score.",
    )
    apply_plan_parser.add_argument("musicxml_path", help="Path to the original MusicXML or MXL file")
    apply_plan_parser.add_argument("plan_path", help="Path to the simplification-plan JSON file")

    # --- Sub-parser for compare_runs ---
    compare_parser = subparsers.add_parser(
        "compare_runs",
        help="Compare the simplification reports of two runs (directories or report JSON files).",
    )
    compare_parser.add_argument("run_a", help="First run directory or *_simplification_report.json")
    compare_parser.add_argument("run_b", help="Second run directory or *_simplification_report.json")

    # --- Sub-parser for convert_musicxml_to_pdf ---
    convert_parser = subparsers.add_parser("convert_musicxml_to_pdf", help="Convert a MusicXML file to PDF.")
    convert_parser.add_argument("musicxml_path", help="Path to the MusicXML or MXL file")
    convert_parser.add_argument("--overwrite", action="store_true", help="Overwrite existing PDF files.")
    convert_parser.add_argument(
        "--convert-with-lilypond",
        action="store_true",
        default=False,
        help="Use LilyPond to convert to PDF (default: False)",
    )
    convert_parser.add_argument(
        "--convert-with-musescore",
        action="store_true",
        default=True,
        help="Use MuseScore to convert to PDF (default: True)",
    )

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    try:
        validate_simplifier_args(args)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        log_level = resolve_log_level()
    except ValueError as exc:
        parser.error(str(exc))

    # Ensure log directory exists, then configure logging to both console and file
    fs_utils.ensure_dir(Path(args.out_dir))
    log_path = args.out_dir / "piano_learning.log"
    # FileHandler appends before any command can check its output paths.
    if log_path.exists():
        for field in ("musicxml_path", "pdf_path", "plan_path", "ai_pdf"):
            source = getattr(args, field, None)
            if source and Path(source).exists() and log_path.samefile(source):
                parser.exit(1, f"Refusing to log to {log_path} because it is an input file. Choose a fresh --out-dir.\n")
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(log_path, encoding="utf-8"),
        ],
    )
    logger.info("Logging initialized at level: %s", logging.getLevelName(log_level))

    if args.command == "generate_simplified_pdf":
        log_generate_simplified_pdf_context(args)
        generate_simplified_pdf(args)

    elif args.command == "convert_pdf_to_musicxml":
        from src.piano_learning.commands import convert_pdf_to_musicxml

        convert_pdf_to_musicxml.convert_pdf_to_musicxml(args.pdf_path, args.out_dir, args.rasterize, args.dpi)

    elif args.command == "repair_musicxml":
        from src.piano_learning.commands.repair_musicxml import OutputDirectoryInUseError
        from src.piano_learning.commands.repair_musicxml import repair_musicxml

        try:
            repair_musicxml(args.musicxml_path, args.out_dir, ai_pdf=args.ai_pdf)
        except OutputDirectoryInUseError:
            # Already reported; there is no traceback worth reading for a reused directory.
            raise SystemExit(1) from None

    elif args.command == "generate_analysis_of_musicxml":
        from src.piano_learning.commands import generate_analysis_of_musicxml

        generate_analysis_of_musicxml.generate_analysis_of_musicxml(args.musicxml_path, out_dir=args.out_dir)

    elif args.command == "generate_simplified_musicxml":
        simplifier = resolve_simplifier(args)
        if args.manual:
            from src.piano_learning.commands import generate_simplified_musicxml_using_ai

            generate_simplified_musicxml_using_ai.generate_chatgpt_prompts_for_simplified_musicxml(
                args.musicxml_path,
                args.out_dir,
            )
        else:
            run_simplification_backend(
                args.musicxml_path,
                out_dir=args.out_dir,
                simplifier=simplifier,
                use_agent=args.use_agent,
            )

    elif args.command == "apply_simplification_plan":
        import json

        from src.piano_learning.utils import musicxml_rewriter
        from src.piano_learning.utils import simplification_plan

        from src.piano_learning.utils.source_validation import validate_source

        musicxml_path = Path(args.musicxml_path)
        validate_source(musicxml_path, args.out_dir, stage="apply_plan")
        plan_path = Path(args.plan_path)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        source_measure_numbers = musicxml_rewriter.get_measure_numbers(musicxml_path)
        validated_plan = simplification_plan.validate_plan(
            plan,
            source_measure_numbers=source_measure_numbers,
            require_all_measures=True,
        )
        output_path = Path(args.out_dir) / f"{musicxml_path.stem}_simplified.musicxml"
        musicxml_rewriter.write_simplified_musicxml_from_plan(
            musicxml_path,
            validated_plan,
            output_path,
        )

    elif args.command == "compare_runs":
        from src.piano_learning.commands import compare_runs

        compare_runs.compare_runs(args.run_a, args.run_b, out_dir=args.out_dir)

    elif args.command == "convert_musicxml_to_pdf":
        from src.piano_learning.commands import convert_musicxml_to_pdf

        convert_musicxml_to_pdf.convert_musicxml_to_pdf(
            args.musicxml_path,
            args.out_dir,
            convert_with_lilypond=args.convert_with_lilypond,
            convert_with_musescore=args.convert_with_musescore,
            overwrite=args.overwrite,
        )


if __name__ == "__main__":
    try:
        main()
    except SourceValidationError:
        raise SystemExit(1) from None
