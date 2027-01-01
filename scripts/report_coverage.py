"""Turn coverage.py branch JSON into a small, source-free unit test report."""
import argparse
import json
import platform
import re
from pathlib import Path


def counts(summary):
    """Keep statement and branch opportunities separate, including zero totals."""
    return {
        "statements": [summary["covered_lines"], summary["num_statements"]],
        "branches": [summary["covered_branches"], summary["num_branches"]],
    }


def build_report(current, baseline=None):
    """Publish only repository module names, counts and missed line numbers."""
    meta = current["meta"]
    if not meta["branch_coverage"]:
        raise ValueError("Run coverage with --branch")
    modules = {}
    for name, data in sorted(current["files"].items()):
        if not re.fullmatch(r"src/(?:[\w-]+/)*[\w-]+\.py", name):
            raise ValueError("Expected a repository-relative Python module under src/")
        modules[name] = {
            **counts(data["summary"]),
            "missing_lines": data["missing_lines"],
            "missing_branches": data["missing_branches"],
        }

    comparable = (
        baseline is not None
        and baseline["meta"]["branch_coverage"]
        and baseline["meta"]["version"] == meta["version"]
    )
    return {
        "coverage_version": meta["version"],
        "python": platform.python_version(),
        "totals": counts(current["totals"]),
        "baseline": counts(baseline["totals"]) if comparable else None,
        "modules": modules,
    }


def percentage(pair):
    hit, total = pair
    return hit * 100 / total if total else None


def display(pair):
    value = percentage(pair)
    return f"{pair[0]}/{pair[1]} ({value:.2f}%)" if value is not None else "0/0 (n/a)"


def markdown(report):
    """Show aggregate changes and representative gaps. JSON retains every gap."""
    base = report["baseline"]
    yield "### Unit coverage under `src/`"
    yield ""
    yield f"Tested `{report['tested_sha']}` (head `{report['head_sha']}`)"
    yield ""
    if base:
        yield f"Baseline `{report['base_sha']}`. Changes are in percentage points."
    else:
        yield "Baseline unavailable or incompatible. No comparison."
    yield ""
    yield "| Metric | Base | Tested | Change |"
    yield "| --- | --- | --- | --- |"
    for key, pair in report["totals"].items():
        prior = base[key] if base else None
        delta = "n/a"
        if prior and prior[1] and pair[1]:
            delta = f"{percentage(pair) - percentage(prior):+.2f} pp"
        yield f"| {key.title()} | {display(prior) if prior else 'n/a'} | {display(pair)} | {delta} |"

    yield ""
    yield "First missed lines and transitions per module. See the JSON artifact for all gaps."
    yield ""
    yield "| Module | Statements | Branches | Lines | From → to |"
    yield "| --- | --- | --- | --- | --- |"
    for name, data in report["modules"].items():
        if not data["statements"][1]:
            continue
        lines = ", ".join(map(str, data["missing_lines"][:5]))
        arcs = ", ".join(f"{a}→{b if b > 0 else 'exit'}" for a, b in data["missing_branches"][:5])
        yield (f"| `{name}` | {display(data['statements'])} | {display(data['branches'])} "
               f"| {lines} | {arcs} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--tested-sha", required=True)
    parser.add_argument("--head-sha", required=True)
    parser.add_argument("--base-sha")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    baseline = None
    if args.baseline and args.baseline.is_file() and args.base_sha:
        baseline = json.loads(args.baseline.read_text())
    report = build_report(json.loads(args.current.read_text()), baseline)
    report.update(tested_sha=args.tested_sha, head_sha=args.head_sha, base_sha=args.base_sha)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    print("\n".join(markdown(report)))


if __name__ == "__main__":
    main()
