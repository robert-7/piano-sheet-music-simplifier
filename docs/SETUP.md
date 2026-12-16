# Getting Set Up

## Local MusicXML workflow

Use Python 3.11 through 3.14. For an Ubuntu system whose default Python is in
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
credentials. [`.dockerignore`](../.dockerignore) is an allowlist: only `main.py`,
`requirements.txt`, `run_e2e.sh`, `.env.template`, `src/`, `tests/` and `scripts/`
enter the build context, and score and recognition-project formats (PDF, XML,
MusicXML, MXL, OMR, MSCZ, MIDI) are excluded even inside those directories,
except the tracked fixtures in `tests/data/`. Local `.env` files, `user/` and
run artifacts never reach the image. A new file type needs no new rule, but a
new top-level directory the image needs must be added to the allowlist.

Configuration and data reach the container at run time:

* `./user` is mounted at `/app/user`. Put inputs in `user/input/` and read
  outputs from `user/output/`, or pass `--out-dir /app/user/output/<name>`. The
  container runs as your user, so outputs are not owned by root.
* `OPENAI_API_KEY` is passed from your shell or the project's `.env` when
  `docker compose` substitutes variables. It is an environment variable of the
  running container, not part of the image. Only `--simplifier openai` needs it.
* Application code is baked into the image. After editing source, rebuild with
  `docker compose build` (see the host `.venv` instructions above for fast
  edit-and-test cycles).

Check the build context any time you change `.dockerignore`, without printing
any file contents:

```shell
scripts/check_docker_context.sh
```

It copies the tracked files to a temporary directory, adds synthetic sentinel
files (including ones the older extension-based rules missed), and prints
`PASS` or `FAIL` per path.

### Images built before the allowlist

Excluding files changes only future builds. An image built earlier with
`COPY . .` and the previous rules may still contain local `.env` files or
private scores in its layers. To check an existing image without printing
contents, list names only:

```shell
docker run --rm --entrypoint sh piano-learning:latest -c 'ls -A /app /app/user 2>/dev/null'
```

If it lists `.env`, `user/` contents or score files, do not push or share that
image. Rebuild with `docker compose build --no-cache`, remove the old image with
`docker image rm <image-id>`, and rotate any API key that was present in the
image if it was ever shared.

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
