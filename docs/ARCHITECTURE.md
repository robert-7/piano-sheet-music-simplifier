# Architecture / End-to-end flow

The high-level pipeline below mirrors the CLI sub-commands and outputs. GitHub renders this Mermaid diagram directly in the README; update it when commands change.

```mermaid
flowchart LR
    %% Inputs
    A1[PDF in user/input/*.pdf]
    A2[MusicXML in user/input/*.musicxml]

    %% Conversion: PDF -> MusicXML (Audiveris)
    A1 -- convert_pdf_to_musicxml --> B[MusicXML]

    %% Direct MusicXML path
    A2 --> B
    A1 -. preserve Audiveris export .-> RAW[Raw MusicXML copy]
    B --> V{Source validation}
    V -. findings .-> VR[Source validation report]
    V -. repair_musicxml .-> RC[Candidate and repair log]
    RC -- revalidate candidate --> RV{Candidate validation}
    RV -. eligible findings with PDF .-> AP[PDF transcription plan]
    AP -- validate and stage locally --> RV
    RV -- passed; reviewer supplies the candidate as new input --> A2
    RC -. repair summary .-> S
    V -- passed --> OK[Checked score]

    %% Analyze MusicXML
    OK -- generate_analysis_of_musicxml --> C[Analysis JSON]

    %% Simplify MusicXML
    OK -- generate_simplified_musicxml --> P[LH Simplification Plan JSON]
    C -. "compact analysis + prescriptiveLH recommendations" .- P
    P -- shape and source timing --> T[Validated plan]
    T -- rewrite and verify export --> D[Simplified MusicXML]
    OK -- music21 reduction and verified export --> D

    %% Instrumentation: compare source LH vs plan/simplified LH
    B -. source LH .-> R[Simplification Report JSON]
    P -. plan LH .-> R
    D -. simplified LH .-> R

    %% Observability: per-run index of what was sent, returned, and written
    D -. export outcome .-> S[Run Summary JSON]
    E -. render outcome .-> S
    T -. plan validation .-> S
    R -. highlights .-> S

    %% Render to PDF
    D -- convert_musicxml_to_pdf --> E[Simplified PDF]

    %% Outputs
    subgraph "Outputs (timestamped)"
        E --> O1[user/output/TIMESTAMP/]
        C --> O1
        P --> O1
        D --> O1
        R --> O1
        S --> O1
        RAW --> O1
        VR --> O1
    end

    %% External tools (behind the commands)
    classDef ext fill:#f7f7f7,stroke:#bbb,color:#333;
    subgraph External Tools
        W[Audiveris]:::ext
        X[OpenAI]:::ext
        Y["MuseScore (preferred)"]:::ext
        Z["LilyPond (optional)"]:::ext
    end

    %% Show tool involvement (informational)
    A1 -. uses .-> W
    P -. optional .-> X
    AP -. one request .-> X
    D  -. uses .-> Y
    D  -. optional .-> Z
```

## Container image

The Docker image bundles the external tools above with the application code. Its
build context is an allowlist ([`.dockerignore`](../.dockerignore)), so local
`.env` files and scores never enter an image layer. Compose supplies `.env` and
the `./user` workspace at run time. Read
[what the image contains](SETUP.md#what-the-docker-image-contains) before you
change the Dockerfile's copy scope or add a top-level path the image needs.

## Source validation

The conversion command saves the original export before metadata backfill.
Standalone conversion returns readable scores with timing warnings so a pianist
can inspect and correct a copy. An unreadable file or an aborted scan stops conversion.
Analysis, plan application and both simplifiers require a passing score. This
prevents a missing staff from becoming an apparent rest or a timing error from
reaching paid inference. Review the [source report](DEBUGGING.md#check-the-source-before-simplifying)
and rerun with the corrected file.

Secondary chord tones that repeat a beam start, or carry a beam the lead note does not
support, also stop those commands for review. The opt-in `repair_musicxml` command removes
a duplicate start only when the lead note proves it. It never edits the input. It writes a
separate candidate, revalidates it and records each edit and each unresolved question.
With [`--ai-pdf`](DEBUGGING.md#pdf-assisted-repair), unresolved timing and
staff findings can trigger a structured OpenAI transcription request. Local
code limits the changes to damaged staves in flagged bars, checks exact
durations and only publishes a fully revalidated candidate. A failed proposal
leaves the beam-only result in place. This repair plan is independent of the
left-hand simplification plan. A reviewer selects the candidate as ordinary
input so the normal gate checks it again.

## Hand (staff) detection and output validation

LH-only simplification is defined for a score of **exactly two staves**. Which staff is the right
hand and which is the left is decided in exactly one place,
[`score_utils.locate_hands` / `split_hands`](../src/piano_learning/utils/score_utils.py); the music21
reducer, the plan rewriter, the harmony/texture analysis and the simplification reports all call it
instead of reading `parts[0]` / `parts[-1]` for hand-specific work (hand-agnostic reads such as key, time signature and tempo still use `parts[0]`), so they cannot disagree about which staff is the bass.
Engravers and OMR tools do not agree on staff order, so position is the last resort:

1. A part count other than two raises `ValueError` before anything is mutated or written.
1. One bass-clef staff plus one treble-clef staff: the bass staff is the LH.
1. Otherwise (same clefs, or none -- a treble-clef LH is legitimate): the staff with the lower mean
   pitch over the piece is the LH.
1. If the means differ by less than 3 semitones, or a staff is empty: the last part is the LH and a warning
   says it was a guess.

Reports locate the LH once on the *source* and read that same staff index from the output, so a
rewritten LH cannot be re-detected as the other staff.

Both backends write their MusicXML to a temporary file first and run
`musicxml_rewriter.validate_musicxml_against_source` against the **original source file** before
replacing the final path, so a failed check never clobbers a previous good output. Besides part
count and measure numbering, that check requires the RH staff to be unchanged in pitches, durations,
ties and position within each bar. It compares `score_utils.sounding_events`, which merges tied notes,
ignores voice layout and positions every event by (bar number, offset in bar) rather than offset from
the start of the piece, so a changed pitch, shifted onset or lost tie is rejected.

That check only works because the RH is written back as read. Both backends write with
`score_utils.write_musicxml`, which skips music21's re-notation pass: on raw Audiveris output that
pass clips or splits notes that overshoot the barline, moves notes in overfull bars, adds bars,
and can crash with `KeyError` on voice ids that come and go. Skipping it means the code that
rewrites the LH owns the LH's notation: the local backend flattens the LH's voices
(`score_utils.dissolve_voices`) and fills its gaps with rests, and the plan rewriter splits events
that are not one notatable value into tied notes (`score_utils.split_complex_durations`). The RH
keeps its voices untouched. Repeat, meter and bar-duration checks are tracked separately (issue #82).

## Plan contract

The OpenAI backend requests a JSON left-hand plan. The model never emits MusicXML.
`validate_plan` in `simplification_plan.py` checks the plan, including that measures
marked `preserve` contain no events. The OpenAI command checks the normalized
events against the source grid with `validate_plan_timing` before publishing a
plan. The rewriter repeats both checks for callers that supply their own plans.
Both backends verify the staged MusicXML against the original before replacing
the destination. For PDF jobs, the CLI holds the backend summary in memory
until rendering succeeds or a stage fails.

## Instrumentation

Every simplification run (both the OpenAI and music21 backends) also emits a
`<stem>_simplification_report.json` alongside its other outputs. The report quantifies how much
the left hand actually changed -- measures preserved vs. changed, `pctChanged`, a texture
histogram, LH note-count delta, and (for the AI path) how many `prescriptiveLH` recommendations
the model followed vs. overrode. An `unmodifiedFlag` is logged as a warning when a run comes back
nearly unchanged. The report also records which staff was treated as the left hand
(`lhPartIndex`, 0-based) and how it was chosen (`handDetection`: `clef`, `register` or `order`),
so a wrong guess on an ambiguous score is visible. The `compare_runs` sub-command diffs two runs' reports so regressions in
simplification strength are visible run over run.

## Observability artifacts

Each run also leaves a standardized, flat set of debugging artifacts and a single
`run_summary.json` indexing what was sent to the model, what came back, what failed validation,
and what was finally written. The OpenAI path additionally saves prompt inputs, the raw model
output and reasoning (written *before* validation, so a failed run is still inspectable), and a
`validation_report.json`. Naming and layout are owned by
[`src/piano_learning/utils/run_artifacts.py`](../src/piano_learning/utils/run_artifacts.py) and
documented in full in [DEBUGGING.md](DEBUGGING.md).

Optional: validate or render this diagram locally

* Validate syntax in pre-commit: the repo includes a hook that checks the Mermaid block using [scripts/diagram.sh](../scripts/diagram.sh).
* Render an SVG for docs/slides

Try it:

```shell
docker run --rm -u "$(id -u):$(id -g)" -v "$PWD":/data -w /data minlag/mermaid-cli:11.10.1 -i docs/ARCHITECTURE.md -o docs/architecture.svg
```
