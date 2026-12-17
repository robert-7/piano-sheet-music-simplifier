"""Produce an inspectable candidate without invoking a simplifier."""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from pathlib import Path

from src.piano_learning.utils import run_artifacts
from src.piano_learning.utils.chord_beams import BeamPlan
from src.piano_learning.utils.source_validation import check_source
from src.piano_learning.utils.source_validation import PASSED
from src.piano_learning.utils.source_validation import SourceValidationError

logger = logging.getLogger(__name__)

_QUESTIONS = {
    "missing_staff_events": "Does the page show missing notes or an explicit rest on this staff?",
    "measure_sequence_mismatch": "Is a measure missing, or does the printed numbering restart?",
    "overfull_measure": "Which durations are printed? Is a note a grace note or in another voice?",
    "invalid_duration": "Is this a grace note, or what duration is printed?",
    "orphan_chord": "Which lead note and voice does this chord tone belong to?",
    "backup_before_start": "Where does the next voice start on the page?",
}


def repair_musicxml(path: Path, out_dir: Path) -> Path:
    """Require a fresh set of artifacts so a stale candidate cannot look approved."""
    roles = ["source_validation", "source_candidate", "candidate_validation", "source_repair"]
    files = {role: run_artifacts.artifact_path(out_dir, path.stem, role) for role in roles}
    for target in [*files.values(), out_dir / run_artifacts.RUN_SUMMARY_FILENAME]:
        if target.exists() or target.is_symlink():
            message = f"Refusing to overwrite {target}. Choose a fresh --out-dir."
            logger.error(message)
            raise SourceValidationError(message)

    plan = BeamPlan()
    original = check_source(path, beam_plan=plan)
    run_artifacts.write_artifact(out_dir, path.stem, "source_validation", original)
    report = original
    report_role = "source_validation"
    edits = []
    candidate = files["source_candidate"]
    if plan.root is not None and not original["validationAborted"]:
        edits = plan.apply()
        with candidate.open("xb") as stream:
            ET.ElementTree(plan.root).write(stream, encoding="utf-8", xml_declaration=True)
        report = check_source(candidate)
        report_role = "candidate_validation"
        run_artifacts.write_artifact(out_dir, path.stem, report_role, report)

    unresolved = [
        dict(f, question=_QUESTIONS.get(f["rule"], f.get("detail", "What does the printed measure show?")))
        for f in report["findings"]
    ]
    log = dict(
        schemaVersion=1,
        source=str(path),
        candidate=candidate.name if candidate.exists() else None,
        edits=edits,
        unresolved=unresolved,
        truncated=report["truncated"],
        ruleCounts=report["ruleCounts"],
    )
    log_path = run_artifacts.write_artifact(out_dir, path.stem, "source_repair", log)
    passed = report["status"] == PASSED
    error = None if passed else f"Check {path} against the page. See {log_path} for unresolved findings."
    summary = run_artifacts.build_run_summary(
        input_source="musicxml",
        input_path=str(path),
        stem=path.stem,
        simplifier=None,
        outcome="success" if passed else "failed",
        out_dir=out_dir,
        artifact_roles=roles,
        validation=dict(
            status=report["status"], findings=report["findingCount"], report=files[report_role].name
        ),
        error=error,
    )
    summary["stage"] = "repair"
    run_artifacts.write_run_summary(out_dir, summary)
    if error:
        logger.error(error)
        raise SourceValidationError(error)
    logger.info("Inspect %s and %s before simplifying (%d edits).", candidate, log_path, len(edits))
    return candidate
