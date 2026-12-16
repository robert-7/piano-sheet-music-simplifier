#!/usr/bin/env bash
# Verify the Docker build context excludes local secrets and private scores.
#
# Copies the tracked files of this checkout (with your current .dockerignore) to
# a temporary directory, adds synthetic sentinel files, and builds a throwaway
# stage that copies the context exactly as the Dockerfile's `COPY . .` does. It
# then checks the exported file list and searches file contents for the sentinel
# value. Only paths and PASS/FAIL are printed; no file contents are shown.
#
# Needs Docker with BuildKit, rsync, and the ubuntu:24.04 base image (the same
# base as the Dockerfile). Usage: scripts/check_docker_context.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

for tool in docker rsync git; do
    command -v "$tool" >/dev/null || { echo "Install $tool to run this check." >&2; exit 2; }
done

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
sentinel="SENTINEL_$(date +%s)_$$"

mkdir "$work/ctx" "$work/out"
git ls-files -z | rsync -a --from0 --files-from=- ./ "$work/ctx/"

# Files that must NOT reach the image. Includes score and project formats the
# old extension-based rules missed (.xml, .omr, .mscz) and files at the root,
# under user/, and inside an otherwise-allowed directory.
leaks=(
    .env
    .env.local
    .env.production
    notes.xml
    user/input/private.xml
    user/input/private.omr
    user/input/private.mscz
    user/input/private.mid
    user/input/private.musicxml
    user/input/private.pdf
    user/output/run/private_output.txt
    src/piano_learning/.env
    tests/data/private_score.omr
)
for path in "${leaks[@]}"; do
    mkdir -p "$work/ctx/$(dirname "$path")"
    printf '%s\n' "$sentinel" > "$work/ctx/$path"
done

# Files that MUST still reach the image.
required=(
    main.py
    requirements.txt
    .env.template
    src/piano_learning/commands
    tests/data/omr_voice_overshoot.musicxml
)

cat > "$work/Dockerfile" <<'EOF'
FROM ubuntu:24.04 AS scan
ARG SENTINEL
COPY . /ctx
RUN find /ctx \( -type f -o -type d \) | sed 's#^/ctx/*##' | sort > /manifest; \
    grep -rlF "$SENTINEL" /ctx | sed 's#^/ctx/##' | sort > /leaks || true
FROM scratch AS out
COPY --from=scan /manifest /leaks /
EOF

docker build --quiet --no-cache --target out --build-arg "SENTINEL=$sentinel" \
    --file "$work/Dockerfile" --output "type=local,dest=$work/out" "$work/ctx" >/dev/null

status=0
for path in "${leaks[@]}"; do
    if grep -qxF "$path" "$work/out/manifest"; then
        echo "FAIL  in build context: $path"; status=1
    else
        echo "PASS  excluded: $path"
    fi
done
if [ -s "$work/out/leaks" ]; then
    echo "FAIL  sentinel value found in:"; sed 's/^/        /' "$work/out/leaks"; status=1
else
    echo "PASS  sentinel value absent from every copied file"
fi
for path in "${required[@]}"; do
    if grep -qxF "$path" "$work/out/manifest"; then
        echo "PASS  present: $path"
    else
        echo "FAIL  missing from build context: $path"; status=1
    fi
done
exit "$status"
