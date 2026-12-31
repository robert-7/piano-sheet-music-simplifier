# Getting Set Up

## Local MusicXML workflow

Use Python 3.11 through 3.15. For an Ubuntu system whose default Python is in
that range, install Python and virtual environment support.

```shell
sudo apt update
sudo apt install -y python3 python3-venv
```

If you use a separately installed Python version, create the virtual environment
with that interpreter. From the repository root, run the following.

```shell
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

This is enough for the default MusicXML-to-MusicXML workflow when pip can
install compatible wheels. If pip builds a dependency from source and reports
missing headers or a compiler, install the build tools and the development
packages named in the error. Common Ubuntu packages include `build-essential`,
`python3-dev` (matching the Python version), `libffi-dev`, and `libssl-dev`.

For development checks on Ubuntu, also install Git, Ruby and build tools for
the hooks.

```shell
sudo apt install -y git ruby-full build-essential
```

Install pre-commit in the virtual environment using
[local checks](../AGENTS.md#local-checks). To install the optional Git hook,
run `.venv/bin/pre-commit install`.

## Docker shortcuts

Run `make` from the repository root for help. The shortcuts need GNU Make
and Docker Compose v2. Build once with `make build` and rebuild after changing
application code, requirements or the Dockerfile. The score commands reuse
the image. Only `user/` is mounted, so use paths under `user/` for inputs,
plans and outputs. Quote paths containing spaces.

```shell
make build
make pdf INPUT="user/input/My Song.pdf"
make pdf INPUT="user/input/My Song.musicxml"
make simplify INPUT="user/input/My Song.musicxml"
```

Each example runs independently. Both `make pdf` commands produce a simplified
PDF. The MusicXML input skips recognition. `make simplify` produces MusicXML
without rendering a PDF. Both targets use the local `music21` backend by default.

| Command | Purpose |
| --- | --- |
| `make convert INPUT=user/input/Song.pdf` | Recognize a PDF without simplifying it. |
| `make fix-score INPUT=user/input/Song.mxl OUT=user/output/review` | Write a separate candidate for [review](DEBUGGING.md#review-an-omr-repair). |
| `make analyze INPUT=user/input/Song.xml` | Analyze the harmony. |
| `make render INPUT=user/input/Song.xml` | Render the score as a PDF without simplifying it. |
| `make apply-plan INPUT=user/input/Song.xml PLAN=user/input/plan.json` | Apply a saved plan. |
| `make compare A=user/output/first B=user/output/second` | Compare two runs. |
| `make shell` | Open Bash in the image. |
| `make test` | Rebuild the image and run the unit suite inside it. Checkout-only tests run on the host. |
| `make smoke` | Build and run the [offline PDF check](TESTING.md#end-to-end-checks) on a synthetic score. |

Score commands write to a timestamped directory under `user/output/`. Set
`OUT` to choose a directory. Use a fresh one for each repair. Pass extra
flags as whitespace-separated words in `ARGS`, for example to rasterize a
PDF or generate prompts without a live API call.

```shell
make convert INPUT=user/input/Song.pdf ARGS="--rasterize --dpi 300"
make simplify INPUT=user/input/Song.xml ARGS="--simplifier openai --manual"
```

For [PDF-assisted repair](DEBUGGING.md#pdf-assisted-repair), use a PDF path
without spaces in `ARGS` or pass a quoted path directly to the Python CLI.
The opt-in request sends the entire PDF and affected measure data to OpenAI.

## PDF workflow

The [Docker image](../Dockerfile) supplies the PDF tooling. It uses Audiveris
and Java for recognition, with Poppler utilities and Tesseract language data,
and includes MuseScore and LilyPond for rendering. The Docker configuration is
the reference for the tool versions and packages.

For local PDF input on Ubuntu, install Poppler and the Java runtime required
by your Audiveris release. The Dockerfile uses `openjdk-21-jre-headless` for
its pinned Audiveris version.

```shell
sudo apt install -y poppler-utils
```

Install Audiveris from the [release for your platform](https://github.com/Audiveris/audiveris/releases)
and ensure `audiveris` resolves on `PATH`. Check with `java -version`,
`audiveris -version`, and `pdfinfo -v`.

For local PDF output, install MuseScore (the default) or LilyPond.

```shell
sudo apt install -y lilypond
which lilypond
lilypond --version

sudo apt install -y musescore
which musescore
musescore --version
```

Note: If you're using Docker, the provided image already includes MuseScore and LilyPond. You can skip local installation and run:

```shell
docker compose build
docker compose run --rm piano-learning python3 main.py convert_musicxml_to_pdf user/input/Your_Score.musicxml --convert-with-musescore --overwrite
```

### What the Docker image contains

The image holds the application code and its tools, not your scores or
credentials. [`.dockerignore`](../.dockerignore) is an allowlist by name and
extension. The build context contains only `main.py`, `requirements.txt`,
`run_e2e.sh`, `.env.template`, the Python modules, prompt templates and sample
data under `src/`, the Python tests, four named MusicXML fixtures and the
synthetic LilyPond exercise under `tests/`, and the scripts in `scripts/`.
Everything else stays out, even inside those directories: local `.env` files,
credentials, scores and recognition projects in any format or letter case,
`user/` and run artifacts.

A new file the image needs must be added to `.dockerignore`. That includes a new
top-level path, a new kind of resource under `src/`, and a new fixture under
`tests/data/`. The check below fails when a tracked file is missing from the
build context.

Configuration and data reach the container at run time:

* `./user` is mounted at `/app/user`. Put inputs in `user/input/` and read
  outputs from `user/output/`, or pass `--out-dir /app/user/output/<name>`. The
  container runs as your user, so outputs are not owned by root.
* `.env` is not part of the image. `docker-compose.yml` lists the variables the
  app reads (`OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_AGENT_MODEL`,
  `OPENAI_RUN_ATTEMPTS` and `LOG_LEVEL`) and Compose fills them from your shell
  or the project `.env` when the container starts. Nothing else in `.env`
  reaches the container, and a variable set in neither place stays unset, so the
  app's own default applies. Add a name to that list when the app starts reading
  a new variable. Live simplification and PDF-assisted repair use `OPENAI_API_KEY`.
* Application code is baked into the image. After editing source, rebuild with
  `docker compose build` (see the host `.venv` instructions above for fast
  edit-and-test cycles).

Check the build context any time you change `.dockerignore`, the Dockerfile's
copy scope, or the files under `src/`, `tests/` and `scripts/`. It needs git,
rsync and a running Docker daemon, and prints no file contents:

```shell
scripts/check_docker_context.sh
```

It copies your working files to a temporary directory (Docker ignores
`.gitignore`, so files git hides inside `src/`, `tests/` and `scripts/` are
copied too, and symbolic links become empty placeholders so nothing outside the
temporary directory is touched), adds about 140 synthetic
private files (local `.env` files, credentials, and score formats at the root,
under `user/`, and inside `src/`, `tests/` and `scripts/`), and builds a
throwaway stage that copies the context the way `COPY . .` does. The context
must equal the tracked files the image needs. It reports a private file that got
in, an unexpected file such as an untracked or git-ignored score, and a tracked file the
allowlist wrongly drops, then prints `RESULT: PASS` or `RESULT: FAIL`. Exit status
`0` is a pass, `1` a finding, `2` a missing tool and `3` a check that could not
run (Docker daemon down or the build failed).
[`tests/test_docker_packaging.py`](../tests/test_docker_packaging.py) covers the
structure of the allowlist without Docker and runs with the unit suite.

### Images built before the allowlist

Excluding files changes only future builds. An image built earlier with
`COPY . .` and the previous rules may still contain local `.env` files or
private scores in its layers. This command is a quick look at the final `/app`
filesystem of an existing image. It prints only the names of credential, score
and project files:

```shell
docker run --rm --entrypoint find piano-learning:latest /app -type f \
  \( -iname '.env*' -o -iname '*.pdf' -o -iname '*.xml' -o -iname '*.musicxml' \
  -o -iname '*.mxl' -o -iname '*.omr' -o -iname '*.mscz' -o -iname '*.mscx' \
  -o -iname '*.ly' -o -iname '*.mid' -o -iname '*.midi' -o -iname '*.pem' -o -iname '*.key' \
  -o -iname 'credentials*' -o -iname 'secrets*' -o -name 'id_rsa*' -o -name '.netrc' \
  -o -path '/app/user/*' \) ! -name '.env.template' ! -name '.gitkeep'
```

An image built from the allowlist lists only the five fixtures under
`/app/tests/data/`, so an empty result is not expected. Any other path is a
leak, and an error from Docker (such as a missing image) means the check did not
run. The command does not search earlier image layers, so a clean result does
not prove a file was never copied and later removed, and it only knows the names
above. If you cannot rule out a leak, rebuild as described below. If the image
leaks:

1. Do not push, share or export it. Note its ID with `docker images piano-learning`.
1. Run `docker compose down`. The `piano-learning` container references the old
   image, and removal fails while it exists.
1. Rebuild with `docker compose build --no-cache`. This re-tags
   `piano-learning:latest`, so the old image becomes untagged and keeps its ID.
1. Run the command above on the new image and confirm it lists only the fixtures.
1. Remove the old image with `docker image rm <old-image-id>`, then clear the
   cached layers that still hold the files with `docker builder prune`.
1. Delete any copy that left your machine: a registry tag, a `docker save`
   tarball, or a pull on another host. If an image with a real `.env` was ever
   pushed, exported or shared, rotate the API key. Deleting the image does not
   recall copies.

## Optional OpenAI setup

Live OpenAI requests require `OPENAI_API_KEY`. The default MusicXML simplifier,
prompt-only export with `--manual`, and applying a saved plan work without it.
To configure live requests, copy [the environment template](../.env.template) to
`.env` if you do not already have one. Set `OPENAI_API_KEY` and optionally
override `OPENAI_MODEL`, `OPENAI_AGENT_MODEL`, or `LOG_LEVEL` there.

Supported `LOG_LEVEL` values are `DEBUG`, `INFO`, `WARNING`, `ERROR`, and `CRITICAL`.
If `LOG_LEVEL=DEBUG`, the app will emit debug logs such as the resolved execution context for `generate_simplified_pdf`.

Useful isolated checks after setup:

```shell
# does not require OPENAI_API_KEY
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml

# requires OPENAI_API_KEY
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml --simplifier openai

# prompt generation only; requires --simplifier openai but does not call the API
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml --simplifier openai --manual

# apply a saved simplification-plan JSON without calling OpenAI
python main.py apply_simplification_plan user/input/Your_Score.musicxml user/input/Your_Score_plan.json
```

## Recurring

To deactivate or reactivate your virtual environment, simply run:

```shell
deactivate                # deactivates virtualenv
source .venv/bin/activate # reactivates virtualenv
```
