.DEFAULT_GOAL := help
.PHONY: help build shell test smoke require-input pdf convert analyze simplify fix-score render apply-plan compare

service := piano-learning
run := docker compose run --rm $(service)
# docker-compose.yml runs the container as ${UID}:${GID}; Make must export them
# or Compose silently falls back to 1000:1000 and owns outputs as the wrong user.
export UID := $(shell id -u)
export GID := $(shell id -g)
# Keep paths as single shell arguments, even for names with spaces or apostrophes.
# A and B are short because they are the documented `make compare A=... B=...` interface.
export INPUT OUT PLAN A B ARGS
cli = $(run) python3 main.py $(if $(OUT),--out-dir "$$OUT")

help:
	@printf '%s\n' \
	  'make build                         Build or refresh the Docker image' \
	  'make shell                         Open Bash in the image' \
	  'make test                          Rebuild and run unit tests in Docker' \
	  'make smoke                         Run the offline Docker PDF smoke test' \
	  '' \
	  'make pdf INPUT=user/input/Song.pdf Simplify a PDF or MusicXML score to PDF' \
	  'make convert INPUT=...             Recognize a PDF as MusicXML' \
	  'make fix-score INPUT=...           Repair MusicXML/MXL and stop for review' \
	  'make analyze INPUT=...             Analyze MusicXML harmony' \
	  'make simplify INPUT=...            Simplify MusicXML to MusicXML' \
	  'make render INPUT=...              Render MusicXML to PDF without simplifying' \
	  'make apply-plan INPUT=... PLAN=... Apply a saved JSON plan' \
	  'make compare A=... B=...           Compare two run directories or reports' \
	  '' \
	  'Use paths under user/. Outputs default to a new timestamp under user/output/.' \
	  'make fix-score INPUT="user/input/My Song.mxl" OUT=user/output/review' \
	  'make fix-score INPUT=user/input/Song.xml ARGS="--ai-pdf user/input/Song.pdf" (sends PDF to OpenAI)' \
	  'make simplify INPUT=user/input/Song.musicxml ARGS="--simplifier openai --manual"'

build:
	docker compose build $(service)

shell:
	$(run) bash

test:
	docker compose run --rm --build $(service) python3 -m unittest discover -s tests -v

smoke:
	scripts/smoke_pdf.sh

require-input:
	@test -n "$$INPUT" || { echo 'Set INPUT to a score path under user/ (see make help).' >&2; exit 2; }
	@case "$$INPUT" in -*) echo 'INPUT must be a path, not an option (prefix with ./ if needed).' >&2; exit 2 ;; esac

# ARGS is a whitespace-separated list of CLI flags. Disable pathname expansion.
pdf: require-input
	@case "$$INPUT" in \
	  *.[pP][dD][fF]) flag=--pdf_path ;; \
	  *) flag=--musicxml_path ;; \
	esac; \
	set -f; $(cli) generate_simplified_pdf "$$flag" "$$INPUT" $$ARGS

convert: command = convert_pdf_to_musicxml
analyze: command = generate_analysis_of_musicxml
simplify: command = generate_simplified_musicxml
fix-score: command = repair_musicxml
render: command = convert_musicxml_to_pdf
convert analyze simplify fix-score render: require-input
	@set -f; $(cli) $(command) "$$INPUT" $$ARGS

apply-plan: require-input
	@test -n "$$PLAN" || { echo 'Set PLAN to the saved JSON plan path.' >&2; exit 2; }
	@set -f; $(cli) apply_simplification_plan "$$INPUT" "$$PLAN" $$ARGS

compare:
	@test -n "$$A" && test -n "$$B" || { echo 'Set A and B to two run directories or reports.' >&2; exit 2; }
	@set -f; $(cli) compare_runs "$$A" "$$B" $$ARGS
