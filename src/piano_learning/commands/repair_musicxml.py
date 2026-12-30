"""Produce an inspectable candidate without invoking a simplifier."""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path

from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils.chord_beams import BeamPlan
from src.piano_learning.utils.source_validation import check_source
from src.piano_learning.utils.source_validation import diagnostic
from src.piano_learning.utils.source_validation import ERROR
from src.piano_learning.utils.source_validation import PASSED
from src.piano_learning.utils.source_validation import safe_label
from src.piano_learning.utils.source_validation import SourceValidationError

logger = logging.getLogger(__name__)


class OutputDirectoryInUseError(FileExistsError):
    """The output directory already holds artifacts of an earlier attempt."""

_DEFAULT_QUESTION = "What does the printed measure show?"
_QUESTIONS = {
    "duplicate_beam_start": "Does the page beam every note of this chord, or only the lead note?",
    "uncertain_chord_beam": "Which beam, voice and duration does the page show? Is this a grace note?",
    "missing_staff_events": "Does the page show missing notes or an explicit rest on this staff?",
    "measure_sequence_mismatch": "Is a measure missing, or does the printed numbering restart?",
    "overfull_measure": "Which durations are printed? Is a note a grace note or in another voice?",
    "invalid_duration": "Is this a grace note, or what duration is printed?",
    "orphan_chord": "Which lead note and voice does this chord tone belong to?",
    "backup_before_start": "Where does the next voice start on the page?",
    "invalid_musicxml": "Which value does the page show where the file has an invalid one?",
    "unreadable_source": "Can the original file be opened? Export it again from the recognition tool.",
}


def _bounded(edit: dict) -> dict:
    """Bound XML-sourced labels like the validation report does, so a crafted file cannot inflate the log."""
    return {key: safe_label(value) if isinstance(value, str) else value for key, value in edit.items()}


def _refuse_existing(targets: list[Path]) -> None:
    for target in targets:
        if target.exists() or target.is_symlink():
            message = f"Refusing to overwrite {target}. Choose a fresh --out-dir."
            logger.error(message)
            raise OutputDirectoryInUseError(message)


def _write_summary(
    path: Path,
    out_dir: Path,
    roles: list[str],
    report: dict,
    report_file: Path,
    repair: dict,
    error: str | None,
) -> None:
    summary = run_artifacts.build_run_summary(
        input_source="musicxml",
        input_path=str(path),
        stem=path.stem,
        simplifier=None,
        model=repair.get("ai", {}).get("model"),
        outcome="failed" if error else "success",
        out_dir=out_dir,
        artifact_roles=roles,
        validation=dict(status=report["status"], findings=report["findingCount"], report=report_file.name),
        error=error,
    )
    summary.update(stage="repair", repair=repair)
    run_artifacts.write_run_summary(out_dir, summary)


def _changed(changes: list[dict]) -> str:
    """Name each rewritten staff so a reviewer knows exactly where to look."""
    pairs = sorted({(c["measureIndex"], c["staff"]) for c in changes})
    return ", ".join(f"measure index {index} staff {staff}" for index, staff in pairs)


def repair_musicxml(path: Path, out_dir: Path, *, ai_pdf: Path | None = None) -> Path:
    """Write a fresh review candidate, optionally consulting the explicitly supplied PDF.

    Reject reused outputs and raise SourceValidationError if review is still required.
    """
    roles = ["source_validation", "source_candidate", "candidate_validation", "source_repair"]
    files = {role: run_artifacts.artifact_path(out_dir, path.stem, role) for role in roles}
    _refuse_existing([*files.values(), out_dir / run_artifacts.RUN_SUMMARY_FILENAME])

    plan = BeamPlan()
    original = check_source(path, beam_plan=plan)
    run_artifacts.write_artifact(out_dir, path.stem, "source_validation", original)
    report = original
    report_role = "source_validation"
    edits = []
    ai = None
    if ai_pdf is not None:
        ai = dict(
            status="skipped",
            requested=False,
            reason="The source did not yield a candidate, so no AI repair was attempted.",
        )
    candidate = files["source_candidate"]
    if plan.root is not None and not original["validationAborted"]:
        edits = [_bounded(edit) for edit in plan.apply()]
        if plan.root.tag.startswith("{"):
            # Keep the source's default namespace so the candidate stays close to the original size.
            ET.register_namespace("", plan.root.tag[1:].split("}")[0])
        with candidate.open("xb") as stream:
            ET.ElementTree(plan.root).write(stream, encoding="utf-8", xml_declaration=True)
        ai_root = plan.root if ai_pdf is not None else None
        plan.release()
        report = check_source(candidate)
        if ai is not None and report["status"] == PASSED:
            ai["reason"] = "The candidate already passed validation, so no request was made."
        elif ai_pdf is not None and ai_root is not None:
            # Deferred so the offline path never imports the OpenAI client.
            from src.piano_learning.utils import ai_repair

            ai = dict(model=ai_repair.openai_utils.OPENAI_MODEL, status="rejected", requested=False)
            try:
                report, changes = ai_repair.repair_candidate(ai_root, candidate, report, ai_pdf)
            except ai_repair.RepairError as exc:
                ai.update(reason=str(exc), requested=exc.requested)
            except Exception as exc:
                # Anything unexpected here arose before the request. Keep the artifacts regardless.
                logger.debug("AI repair failed locally.", exc_info=True)
                ai["reason"] = f"Check the PDF, MusicXML values and output directory ({type(exc).__name__})."
            else:
                ai.update(status="applied", requested=True, requiresHumanReview=True)
                edits.extend(changes)
                logger.warning(
                    "AI repair changed %s. Compare each with the page: a passing rhythm check cannot confirm "
                    "pitches, and missed ornaments in bars without findings are not covered.",
                    _changed(changes),
                )
            if "reason" in ai:
                logger.warning("AI repair rejected. %s", ai["reason"])
        report_role = "candidate_validation"
        run_artifacts.write_artifact(out_dir, path.stem, report_role, report)
    if ai is not None and ai["status"] == "skipped":
        logger.info("--ai-pdf not used. %s", ai["reason"])

    unresolved = [dict(f, question=_QUESTIONS.get(f["rule"], _DEFAULT_QUESTION)) for f in report["findings"]]
    log: dict = dict(
        schemaVersion=1,
        source=str(path),
        candidate=candidate.name if candidate.exists() else None,
        edits=edits,
        unresolved=unresolved,
        truncated=report["truncated"],
        ruleCounts=report["ruleCounts"],
    )
    if ai is not None:
        log["ai"] = ai
    log_path = run_artifacts.write_artifact(out_dir, path.stem, "source_repair", log)
    for edit in edits:
        if edit["rule"] == "ai_staff_repair":
            logger.info("Review AI repair at measure index %s, staff %s.", edit["measureIndex"], edit["staff"])
            continue
        logger.info(
            "Removed %s at measure %s, note %s, level %s.",
            edit["rule"], edit["measure"], edit["noteIndex"], edit["level"],
        )
    passed = report["status"] == PASSED
    error = None
    if not passed:
        error = f"{diagnostic(report, files[report_role])}. Edit log and questions: {log_path}"
    repair: dict = dict(edits=len(edits), unresolved=report["findingCount"], sourceStatus=original["status"])
    if ai is not None:
        repair["ai"] = ai
    _write_summary(path, out_dir, roles, report, files[report_role], repair, error)
    if error:
        # Findings that need a reviewer are expected; only errors are failures.
        logger.log(logging.ERROR if report["status"] == ERROR else logging.WARNING, "%s", error)
        raise SourceValidationError(error)
    logger.info("Inspect %s and %s before simplifying (%d edits).", candidate, log_path, len(edits))
    return candidate
