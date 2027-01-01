# Piano Learning

## Getting Set Up

With Docker Compose and GNU Make, put your score in `user/input/` and run
these commands from the repository root.

```shell
make build
make pdf INPUT="user/input/My Song.pdf"
```

Run `make` to see all [Docker shortcuts](docs/SETUP.md#docker-shortcuts).
If recognition produces a score that fails validation, use `make fix-score`
on the MusicXML export and [review the candidate](docs/DEBUGGING.md#review-an-omr-repair).

See [setup](docs/SETUP.md) for local and Docker instructions. With the project
environment active and an existing MusicXML score in `user/input/`, you can
simplify it locally without credentials or PDF tools.

```shell
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml
```

The run writes its simplified score and diagnostics under `user/output/`.
Start with `run_summary.json` if an input is blocked or the output is unexpected.
See [debugging artifacts](docs/DEBUGGING.md) for details.

For a scanned score with duplicate chord beams, try the optional
[MusicXML repair and review workflow](docs/DEBUGGING.md#review-an-omr-repair).
It writes a separate candidate and stops before simplification.

```shell
python main.py --out-dir user/output/review repair_musicxml user/input/Your_Score.musicxml
```

If overfull bars or a missing staff remain, you can ask OpenAI to read the
[original PDF for those measures](docs/DEBUGGING.md#pdf-assisted-repair).
This option sends the entire PDF and affected measure data to OpenAI and
may incur charges. The default repair stays offline.

```shell
make fix-score INPUT=user/input/Song.xml ARGS="--ai-pdf user/input/Song.pdf"
```

## Contributing

Before uploading any music, follow the [score sourcing guide](docs/SCORE_SOURCING.md).
Start with metadata only, even for small excerpts and bug reports.

Follow the [contributor guide](AGENTS.md) for development setup, local checks,
and the musical constraints to preserve. Use the [PR template](.github/pull_request_template.md)
to document the change and how you verified it.

## Architecture

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the end-to-end pipeline diagram and rendering instructions.

## How to Generate a Simplified Sheet

Given a sheet located at `user/input/Difficult_Sheet_Music.pdf`.

### Option A -- One command end-to-end (PDF → simplified PDF)

Run the entire pipeline in one step:

* From PDF using the default `music21` simplifier: `./main.py generate_simplified_pdf --pdf_path user/input/your_file.pdf`
* From MusicXML using the default `music21` simplifier: `./main.py generate_simplified_pdf --musicxml_path user/input/your_file.musicxml`
* From MusicXML using OpenAI via the Responses API background mode: `./main.py generate_simplified_pdf --musicxml_path user/input/your_file.musicxml --simplifier openai`
* From MusicXML using OpenAI via the experimental Agents SDK: `./main.py generate_simplified_pdf --musicxml_path user/input/your_file.musicxml --simplifier openai --use-agent`

Note: Outputs are written to a timestamped directory under `user/output/` unless you pass `--out-dir`.

### Option B -- Advanced: run individual steps

1. Convert a PDF to MusicXML:
    * `python main.py convert_pdf_to_musicxml user/input/Difficult_Sheet_Music.pdf`
1. Analyze a MusicXML file:
    * `python main.py generate_analysis_of_musicxml user/input/Difficult_Sheet_Music.xml`
1. Generate the simplified MusicXML file (automatic or manual for validation):
    * Automatic with `music21` (default): `python main.py generate_simplified_musicxml user/input/Difficult_Sheet_Music.xml`
    * Automatic with OpenAI Responses API background mode: `python main.py generate_simplified_musicxml user/input/Difficult_Sheet_Music.xml --simplifier openai`
    * Automatic with OpenAI Agents SDK (experimental): `python main.py generate_simplified_musicxml user/input/Difficult_Sheet_Music.xml --simplifier openai --use-agent`
    * Manual (validation):
        1. `python main.py generate_simplified_musicxml --simplifier openai --manual user/input/Difficult_Sheet_Music.xml`
        1. This renders the [system prompt](src/piano_learning/resources/system_instructions_for_chatgpt.j2), [user prompt](src/piano_learning/resources/user_prompt_for_chatgpt.j2), simplification-plan schema, and compact analysis.
        1. Save the returned JSON plan and apply it with `python main.py apply_simplification_plan user/input/Difficult_Sheet_Music.xml user/input/Difficult_Sheet_Music_plan.json`.
1. Convert the simplified MusicXML file to PDF:
    * `python main.py convert_musicxml_to_pdf user/input/Difficult_Sheet_Music_simplified.xml`

If you require List commands and help:

* `python main.py -h`
* `python main.py <sub-command> -h`

## Simplifier Backends

The repo currently supports two simplification backends:

* `music21` (default) runs locally without an API key. It groups consecutive left-hand attacks within a beat, keeping rests, offbeat starts and held notes in place.
  It keeps the bass and lowers higher notes by whole octaves as needed to fit each chord within an octave.
* `openai`: AI-backed LH planning that requires `OPENAI_API_KEY`; local code validates the plan and writes MusicXML

Key rules:

* `--simplifier music21` is the default for both `generate_simplified_musicxml` and `generate_simplified_pdf`.
* `--simplifier openai` uses the OpenAI Responses API in background mode by default.
* `--use-agent` only applies when `--simplifier openai` is selected.
* `--manual` only applies when `--simplifier openai` is selected.
* The old `--music21` flag is still accepted as a backward-compatible alias, but new work should prefer `--simplifier music21`.

OpenAI does not write full MusicXML anymore. It returns a compact left-hand simplification-plan JSON object. The local deterministic rewriter then copies the original score, preserves the right hand and structure, rewrites only the left-hand part, and validates measure parity before returning the simplified MusicXML. Non-`preserve` plan measures must cover the full source measure duration with explicit note/chord/rest events, so gaps and shortened measures are rejected before MusicXML is written.

If you're debugging backend selection in isolation, start here:

```shell
python main.py generate_simplified_musicxml -h
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml --simplifier openai
python main.py generate_simplified_musicxml user/input/Your_Score.musicxml --simplifier openai --manual
python main.py apply_simplification_plan user/input/Your_Score.musicxml user/input/Your_Score_plan.json
```

The selected backend is logged to `user/output/.../piano_learning.log`, which is the quickest way to confirm whether you are exercising `music21`, OpenAI background mode, or the experimental agent path.

## Validating the External Dependencies

This repo makes use of various external tools.

### MuseScore vs. LilyPond

MuseScore is the preferred renderer for PDF output in this project due to better engraving for many scores. The Docker image installs MuseScore and configures a headless Qt environment, so `convert_musicxml_to_pdf` will work with MuseScore out-of-the-box. LilyPond remains available as an optional alternative.

Inside Docker, you can run the end-to-end flow and rely on MuseScore for final PDF generation:

```shell
docker compose run --rm piano-learning python3 main.py generate_simplified_pdf --musicxml_path user/input/Your_Score.musicxml
```

Or run just the MusicXML → PDF step with MuseScore:

```shell
docker compose run --rm piano-learning python3 main.py convert_musicxml_to_pdf user/input/Your_Score.musicxml --convert-with-musescore --overwrite
```

### Debugging Issues with OpenAI

For additional details for validating issues:

* [OpenAI's Observability](https://platform.openai.com/logs)

OpenAI-specific notes:

* Only live OpenAI requests require `OPENAI_API_KEY`.
* The default OpenAI execution path is the Responses API in background mode.
* `--use-agent` is supported as an experimental path for isolated validation only.
* `--manual` renders the plan-generation prompts without calling the API, which is useful when you want to inspect the exact prompt payload independently of local code.
* OpenAI runs save the artifacts available for the mode and stages reached. Check `run_summary.json` for paths and status. See [docs/DEBUGGING.md](docs/DEBUGGING.md) for the full artifact map.

Run `python main.py generate_simplified_musicxml --simplifier openai --manual user/input/Difficult_Sheet_Music.xml` to generate the prompt files.
