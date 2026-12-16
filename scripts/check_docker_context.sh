#!/usr/bin/env bash
# Verify the Docker build context holds exactly the files the image needs.
#
# Copies your working files (tracked or untracked, plus files .gitignore hides
# inside main.py, src/, tests/ and scripts/, since Docker ignores .gitignore)
# to a temporary directory, adds synthetic private files (local .env
# files, credentials, and score or recognition-project formats at the root,
# under user/, and inside src/, tests/ and scripts/), and builds a throwaway
# stage that copies the context exactly as the Dockerfile's `COPY . .` does,
# with your current .dockerignore. The exported file list must equal the tracked
# files under the paths the image is meant to contain. That reports three
# problems: a private file that reached the context, an unexpected file such as
# a new untracked score, and a tracked file the allowlist wrongly drops. A new
# file the image needs shows up as unexpected until it is added to git. Only
# paths and PASS/FAIL are printed; no file contents are shown.
#
# Needs git, rsync, and a running Docker daemon with BuildKit. The scan stage
# uses the base image named in the Dockerfile, pulled on first use. The check
# refuses to run when a Dockerfile.dockerignore exists, because BuildKit prefers
# it over .dockerignore and this script does not model it.
#
# Exit status: 0 the context is as expected; 1 a leak, unexpected file or missing
# file; 2 a required tool is missing; 3 the check could not run (Docker daemon
# unreachable or the build failed).
# Usage: scripts/check_docker_context.sh
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Paths the image is meant to contain. Keep in sync with the allowlist in
# .dockerignore; a mismatch shows up as an unexpected or missing file below.
image_paths=(main.py requirements.txt run_e2e.sh .env.template src tests scripts)

for tool in docker rsync git; do
    command -v "$tool" >/dev/null || { echo "Install $tool to run this check." >&2; exit 2; }
done
if ! docker info >/dev/null 2>&1; then
    echo "ERROR: Docker daemon not reachable; the leak check did not run." >&2
    exit 3
fi
if [ -e Dockerfile.dockerignore ]; then
    echo "FAIL  Dockerfile.dockerignore exists and overrides .dockerignore for builds;" \
        "this check does not model it. Merge its rules into .dockerignore." >&2
    exit 1
fi

# Base image of the real Dockerfile (first FROM, ignoring --platform style flags).
base="$(sed -En 's/^FROM[[:space:]]+(--[^[:space:]]+[[:space:]]+)*([^[:space:]]+).*/\2/p' Dockerfile | head -n 1)"
if [ -z "$base" ]; then
    echo "ERROR: could not read the base image from the Dockerfile's FROM line." >&2
    exit 3
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir "$work/ctx" "$work/out"
export LC_ALL=C  # keep sort and comm in one collation

# Working files git knows about, minus tracked files deleted from the working
# tree (git still lists them, and rsync exits 23 on a missing source). Docker
# never reads .gitignore, so files git ignores inside the image paths (such as a
# local_settings.py) are copied too; ignored files elsewhere (.venv, user/) are
# not, because the allowlist already refuses everything outside the image paths.
{
    git ls-files -z --cached --others --exclude-standard
    git ls-files -z --others --ignored --exclude-standard -- "${image_paths[@]}"
} | sort -zu | while IFS= read -r -d '' path; do
    if [ -e "$path" ] || [ -L "$path" ]; then printf '%s\0' "$path"; fi
done > "$work/files0"
rsync -a --from0 --files-from="$work/files0" ./ "$work/ctx/"

# rsync keeps symbolic links, and writing to a path that goes through one would
# land outside the temporary directory (planting a file would truncate whatever
# the link points at). Replace each link with an empty file, or an empty
# directory when it points at one, so the planting below stays inside $work.
find "$work/ctx" -type l -print0 | while IFS= read -r -d '' link; do
    if [ -d "$link" ]; then
        rm "$link" && mkdir "$link"
    else
        rm "$link" && : > "$link"
    fi
done

# Files the image must contain: every tracked file under the image paths.
git ls-files -z -- "${image_paths[@]}" | while IFS= read -r -d '' path; do
    if [ -e "$path" ] || [ -L "$path" ]; then printf '%s\n' "$path"; fi
done | sort > "$work/expected"

# Private files that must NOT reach the image: at the root and under user/, and
# inside each allowlisted directory, where the allowlist must still refuse them.
# Names cover local state, credentials, score and project formats (including
# upper-case extensions, which matching treats as different) and editor files.
leaks=(
    .env .env.local .env.production .envrc .netrc credentials.json id_rsa notes.xml
    user/input/private.xml user/input/private.omr user/input/private.mscz
    user/input/private.mid user/input/private.musicxml user/input/private.pdf
    user/output/run/private_output.txt
)
for dir in src/piano_learning src/piano_learning/resources tests tests/data scripts; do
    for name in .env .env.local .envrc .netrc .DS_Store run.log secrets.json \
        credentials.json server.pem server.key id_rsa notes.txt private.json \
        private.pdf private.PDF private.xml private.XML private.musicxml \
        private.MUSICXML private.mxl private.omr private.mscz private.mscx \
        private.mid private.midi private.ly; do
        leaks+=("$dir/$name")
    done
done
for path in "${leaks[@]}"; do
    mkdir -p "$work/ctx/$(dirname "$path")"
    : > "$work/ctx/$path"
done
printf '%s\n' "${leaks[@]}" | sort > "$work/planted"

cat > "$work/Dockerfile" <<EOF
FROM $base AS scan
COPY . /ctx
RUN find /ctx \( -type f -o -type l \) | sed 's#^/ctx/##' | LC_ALL=C sort > /manifest
FROM scratch AS out
COPY --from=scan /manifest /
EOF

if ! docker build --quiet --no-cache --target out --file "$work/Dockerfile" \
    --output "type=local,dest=$work/out" "$work/ctx" >/dev/null 2>"$work/build.log"; then
    echo "ERROR: docker build failed; the leak check did not run. Last log lines:" >&2
    tail -n 20 "$work/build.log" >&2
    exit 3
fi

sort "$work/out/manifest" > "$work/actual"
comm -13 "$work/expected" "$work/actual" > "$work/extra"       # in the context, not expected
comm -12 "$work/extra" "$work/planted" > "$work/leaked"        # ...of which planted private files
comm -23 "$work/extra" "$work/planted" > "$work/unexpected"    # ...of which other files
comm -23 "$work/expected" "$work/actual" > "$work/missing"     # expected, absent from the context

problems=0
report() {  # report <file> <message>
    while IFS= read -r path; do
        echo "FAIL  $2: $path"
        problems=$((problems + 1))
    done < "$1"
}
report "$work/leaked" "private file reached the build context"
report "$work/unexpected" "unexpected file in the build context (untracked or git-ignored, or an allowlist rule is too broad)"
report "$work/missing" "tracked file missing from the build context (an allowlist rule is too narrow)"

if [ "$problems" -eq 0 ]; then
    echo "PASS  $(wc -l < "$work/planted" | tr -d ' ') planted private files stayed out of the build context"
    echo "PASS  the build context holds exactly the $(wc -l < "$work/expected" | tr -d ' ') tracked files the image needs"
    echo "RESULT: PASS"
else
    echo "RESULT: FAIL ($problems finding(s)). Edit .dockerignore: a later rule may re-include a" \
        "private path, and a new file the image needs must be allowlisted."
    exit 1
fi
