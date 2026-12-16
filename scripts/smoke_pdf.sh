#!/usr/bin/env bash
# Build from this checkout. Never mount the user's scores or pass Compose secrets.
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
docker run --rm --network none --platform linux/amd64 \
    --mount "type=bind,source=$out,target=/smoke" \
    "$(cat "$out/image.id")" python -m scripts.smoke_pdf /smoke 2>&1 | tee "$out/smoke.log"
