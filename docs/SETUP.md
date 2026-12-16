# Getting Set Up

## Local MusicXML workflow

Use Python 3.11 through 3.14. On Ubuntu, install `python3-venv` if Python
cannot create the environment. From the repository root, run the following.

```shell
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

This is enough for the default MusicXML-to-MusicXML workflow. For development
checks, follow [local checks](../AGENTS.md#local-checks) for Ruby and pre-commit.
To install the optional Git hook, run `.venv/bin/pre-commit install`.

## PDF workflow

The [Docker image](../Dockerfile) supplies the PDF tooling. It uses Audiveris
and Java for recognition, with Poppler utilities and Tesseract language data,
and includes MuseScore and LilyPond for rendering. The Docker configuration is
the reference for the tool versions and packages.

For local PDF input, install Audiveris, the Java version required by your
Audiveris release, and `poppler-utils`. Ensure `audiveris` resolves on `PATH`.
Check with `audiveris -version` and `pdfinfo -v`.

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
