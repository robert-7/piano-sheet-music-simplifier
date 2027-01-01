#!/usr/bin/env bash
# Build this checkout and run the offline PDF pipeline on a synthetic score.
# Never mount the user's scores or pass Compose secrets.
#
# Usage: scripts/smoke_pdf.sh   (from anywhere; needs a running Docker daemon)
# Each run writes to a fresh user/output/pdf-smoke.* directory, which is not
# removed. Exit status: 0 on success, otherwise the failing docker command's.
# CI sets PDF_SMOKE_REVIEW_DIR (an absolute path that must not exist) to stage a
# review copy after all checks pass; a missing or unsafe review file exits 1.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p user/output
out=$(mktemp -d "$PWD/user/output/pdf-smoke.XXXXXXXX")
echo "PDF smoke artifacts: $out"

echo "Building linux/amd64 image..."
docker build --platform linux/amd64 --iidfile "$out/image.id" .
# Run as the invoking user, as docker-compose.yml does, so the run directory is not root-owned.
status=0
docker run --rm --network none --platform linux/amd64 \
    --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$out,target=/smoke" \
    "$(cat "$out/image.id")" python -m scripts.smoke_pdf /smoke 2>&1 | tee "$out/smoke.log" || status=$?

# Keep the measurements visible even when an arrangement fails an assertion.
summary="$out/score_summary.md"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" && -f "$summary" && ! -L "$summary" ]]; then
    cat "$summary" >> "$GITHUB_STEP_SUMMARY"
fi
if (( status != 0 )); then exit "$status"; fi

# upload-artifact only checks for an entirely empty selection. Require each file
# from this run and stage it outside the container mount in a fresh directory.
review=${PDF_SMOKE_REVIEW_DIR:-}
if [[ -n "$review" ]]; then
    files=(
        exercise.pdf
        direct/exercise.xml
        direct/exercise_simplified.musicxml
        direct/exercise_simplified.MuseScore.pdf
        direct/run_summary.json
        direct/exercise_simplification_report.json
        score_metrics.json
        score_summary.md
        scores/wide/wide.musicxml
        scores/wide/wide_simplified.musicxml
        scores/wide/wide_simplified.MuseScore.pdf
    )
    for directory in direct scores scores/wide; do
        if [[ -L "$out/$directory" ]]; then
            echo "Missing or unsafe PDF smoke review file: $directory" >&2
            exit 1
        fi
    done
    for file in "${files[@]}"; do
        if [[ ! -f "$out/$file" || ! -s "$out/$file" || -L "$out/$file" ]]; then
            echo "Missing or unsafe PDF smoke review file: $file" >&2
            exit 1
        fi
    done
    mkdir "$review"
    mkdir "$review/direct" "$review/scores" "$review/scores/wide"
    for file in "${files[@]}"; do
        cp "$out/$file" "$review/$file"
    done
fi
