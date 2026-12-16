"""Run the repository hooks on the proposed PR's current working files."""
import argparse
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def main() -> int:
    """Check working files against the PR base and return the hook exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="origin/main")
    args = parser.parse_args()
    os.chdir(Path(__file__).resolve().parents[1])

    if not shutil.which("git"):
        sys.exit("Install Git to compare the branch with its base.")
    try:
        base = git("merge-base", "HEAD", "--end-of-options", args.base).decode().strip()
    except subprocess.CalledProcessError:
        sys.exit(
            f"Cannot resolve a merge base with {args.base}. "
            "Fetch the base and its history or specify another base ref."
        )

    # Diff against the working tree so staged and unstaged edits are included.
    tracked = git("diff", "--name-only", "-z", "--diff-filter=d", base, "--")
    new = git("ls-files", "--others", "--exclude-standard", "-z")
    paths = sorted({os.fsdecode(p) for p in (tracked + new).split(b"\0") if p})
    if not paths:
        print(f"No changed files against {args.base}. No hooks ran.")
        return 0

    if not find_spec("pre_commit"):
        sys.exit("Install pre-commit with .venv/bin/python -m pip install pre-commit")
    if not shutil.which("ruby"):
        sys.exit("Install Ruby and RubyGems for the Markdown hook (see AGENTS.md).")

    # Pre-commit normalizes away "./" before passing paths to hook CLIs.
    if any(path.startswith("-") for path in paths):
        sys.exit("Rename paths starting with '-' at the repository root before running hooks.")
    print(f"Checking {len(paths)} file(s) against merge base {base[:12]} ({args.base}).", flush=True)
    return subprocess.call([sys.executable, "-m", "pre_commit", "run", "--files", *paths])


if __name__ == "__main__":
    sys.exit(main())
