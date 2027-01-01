# Unit coverage

Use the two counts in the **coverage** Actions summary to review a change.
Statements count executable lines reached. Branches count possible transitions
from a decision to its destinations. A line can execute without taking every
path. Coverage.py's branch-mode `Cover` combines both metrics, so comparing
that column with the historical 88% would be misleading.

## Baseline and goals

On 2027-01-01, commit `0d6aeb4fd731913786d5fc53d9ffe17b635904a7` passed
364 tests in each mode on CPython 3.13.5 with coverage.py 7.18.0.
The [original main job](https://github.com/robert-7/piano-sheet-music-simplifier/actions/runs/53183693354/job/164692973739)
reported 88% rounded. Rerunning both modes gave identical missed statement
lines in every module.

| Mode | Executed statements | Taken branches |
| --- | --- | --- |
| Line only | 2,438/2,786 (87.51%) | Unmeasured |
| With branches | 2,438/2,786 (87.51%) | 743/966 (76.92%) |

Both measure Python under `src/` using [.coveragerc](../.coveragerc).
It omits `__pycache__`. Coverage's defaults exclude four lines in the
`_Reader` protocol in `source_validation.py`. Empty modules add no opportunities.
Tests, `main.py` and standalone scripts are outside that denominator. Keep CLI
and tooling tests in discovery and report their coverage separately if needed.
The offline Docker PDF and score checks have separate results. Neither unit
metric measures how playable an arrangement is (see #105).

Aim first for **90% statements** (70 additional lines at the same denominator).
Leave this advisory. Review the following missed cases before considering
92-95%. Collect base and tested counts across routine PRs and repeated runs
on unchanged commits to assess variability before proposing a threshold.
Keep ordinary checks on Python 3.11 through 3.15.

| Area | Missed statements | Missed branches | Assertions to prioritize and tracking issues |
| --- | --- | --- | --- |
| Analysis | 112 | 75 | Known harmony and cadence locations (#14, #104) |
| OpenAI utilities | 45 | 15 | Polling, transport failures and retry limits (#84, #132, #52) |
| Audiveris and images | 44 | 21 | Process failures, missing exports and bad pages (#163) |
| Simplification plan | 28 | 25 | Reject invalid plans before rewrite (#23) |
| AI repair | 23 | 22 | Exact rejection reason and safe output (#144) |
| MusicXML rewriter | 17 | 8 | Preserve structure, melody and voices (#82, #126) |
| MuseScore, LilyPond and build utilities | 37 | 24 | Renderer failure and stale files (#164) |

For each follow-up, record before and after counts, the missed paths that
remain and the behavior asserted. Avoid tests that only execute code. Request
review for each exclusion with a line-specific reason and evidence the path
cannot be exercised. Check its effect on both denominators. Avoid broad
omissions and never discard a useful assertion to hit a percentage.

## Reproduce from a clean checkout

From the repository root with Git, Make, Bash, rsync and Python 3.13 installed,
use the host checkout to avoid a stale Docker image. Check for skipped tests.

```bash
set -e
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt coverage==7.18.0
sha=$(git rev-parse HEAD)
echo "$sha"
out=$(mktemp -d)
coverage run --branch -m unittest discover -s tests
coverage json -o "$out/tested.json"
python scripts/report_coverage.py "$out/tested.json" --tested-sha "$sha" \
  --head-sha "$sha" --output "$out/unit-coverage.json"
coverage report -m
coverage html -d "$out/html"
echo "$out/html/index.html"
```

Open the HTML report and select a partially covered line. In the summary,
`2→4` means the jump from line 2 to line 4 never ran. A negative destination
in JSON means an exit. The summary shows the first five misses of each kind
per module. The seven-day `unit-coverage` artifact keeps all missed lines and
transitions, relative module names and count pairs in covered/total order.
Raw coverage data, HTML and source text stay out of the artifact.

To reproduce the old metric, rerun the same discovery command without
`--branch` on the same checkout and save a second JSON file. Compare
`covered_lines`, `num_statements` and each module's `missing_lines`.
A small check for the difference between the metrics is to call only
`normalize(True)` in this isolated example.

```python
def normalize(flag):
    if flag:
        flag = False
    return flag


assert normalize(True) is False
```

Running that file alone under `coverage run --branch` outside the checkout
gives 5/5 statements but 1/2 branches. The false path from 2 to 4 is missing.

## Comparing revisions

CI tests the PR merge (or main push) and records the head and tested SHA
separately. It reruns the base SHA (or pre-push SHA) in a detached worktree
with the same Python, package pins, coverage config and discovery command.
Compare rates in percentage points and inspect both denominators. A missing
commit, changed requirements or failed base run yields an unavailable baseline,
never a zero. A failed tested suite fails the job and produces no valid report.

For the same comparison locally, run the branch commands in a clean base
worktree with the same active environment and `COVERAGE_RCFILE` set to the
tested checkout's absolute `.coveragerc` path. Save the base JSON separately
and add `--baseline "$out/base.json" --base-sha "$base"` to the reporting
command, with `base` set to the verified base commit. Follow the
[PR verification steps](TESTING.md#verify-the-pr-head) after every push.
