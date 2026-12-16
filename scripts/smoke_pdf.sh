#!/usr/bin/env bash
# Build this checkout and run the offline PDF pipeline on a synthetic score.
# Never mount the user's scores or pass Compose secrets.
#
# Usage: scripts/smoke_pdf.sh   (from anywhere; needs a running Docker daemon)
# Each run writes to a fresh user/output/pdf-smoke.* directory, which is not
# removed. Exit status: 0 on success, otherwise the failing docker command's.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p user/output
out=$(mktemp -d "$PWD/user/output/pdf-smoke.XXXXXXXX")
echo "PDF smoke artifacts: $out"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    echo "directory=$out" >> "$GITHUB_OUTPUT"
fi

echo "Building linux/amd64 image..."
docker build --platform linux/amd64 --iidfile "$out/image.id" .
# Run as the invoking user, as docker-compose.yml does, so the run directory is not root-owned.
docker run --rm --network none --platform linux/amd64 \
    --user "$(id -u):$(id -g)" \
    --mount "type=bind,source=$out,target=/smoke" \
    "$(cat "$out/image.id")" python -m scripts.smoke_pdf /smoke 2>&1 | tee "$out/smoke.log"
