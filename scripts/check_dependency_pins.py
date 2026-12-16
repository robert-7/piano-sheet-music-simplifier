"""Check that the runtime pins in requirements.txt are mirrored in the pre-commit hooks.

The ``pyright`` and ``unittests`` hooks build isolated environments from their own
``additional_dependencies``, and CI does not install ``requirements.txt`` for them, so each
runtime pin is declared twice more. pre-commit caches a hook environment by the text of that
list, which is why the list cannot simply reference ``requirements.txt``. This check keeps the
copies identical.

The scan is standard-library only: the unit tests that cover it also run in the hook and
coverage environments, which have no YAML parser. It understands only ``NAME==VERSION``
entries and the shape of this repository's ``.pre-commit-config.yaml``. Anything else is an
error rather than a silent pass.

Exit status: 0 consistent, 1 drift, 2 unreadable or unparseable input.
"""
import argparse
import re
import sys
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]

# Dependencies a hook may carry that are not runtime pins, keyed by hook id. Its keys are also
# the hooks that must mirror every runtime pin.
TOOL_ONLY: dict[str, frozenset[str]] = {
    "pyright": frozenset({"pyright"}),
    "unittests": frozenset(),
}

_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9][A-Za-z0-9.!+_-]*)")
_HOOK_START = re.compile(r"^(\s*)-\s+id:\s*(\S+)")
_DEPS_KEY = re.compile(r"^(\s*)additional_dependencies:\s*(?:#.*)?$")
_LIST_ITEM = re.compile(r"^(\s*)-\s+(.*)$")


class PinFormatError(ValueError):
    """An input line or block the checker cannot interpret safely."""


class Pin(NamedTuple):
    name: str  # normalized
    version: str
    text: str  # NAME==VERSION as written, for the suggested replacement
    line: int  # 1-based


def normalize(name: str) -> str:
    """Normalize a package name as PEP 503 does, so ``Jinja2`` equals ``jinja2``."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_pin(entry: str, path: str, line: int) -> Pin:
    entry = entry.strip()
    match = _PIN.fullmatch(entry)
    if not match:
        raise PinFormatError(
            f"{path}:{line}: unsupported requirement {entry!r}. This check understands only "
            "NAME==VERSION pins (no ranges, extras, markers or includes); extend "
            "scripts/check_dependency_pins.py before using another form."
        )
    return Pin(normalize(match.group(1)), match.group(2), entry, line)


def _strip_comment(text: str) -> str:
    return re.sub(r"\s+#.*$", "", text).strip()


def _add(pins: dict[str, Pin], pin: Pin, path: str) -> None:
    if pin.name in pins:
        raise PinFormatError(
            f"{path}:{pin.line}: {pin.name} is declared twice "
            f"(first at line {pins[pin.name].line})."
        )
    pins[pin.name] = pin


def parse_requirements(text: str, path: str) -> dict[str, Pin]:
    """Return the pins of a requirements file keyed by normalized name."""
    pins: dict[str, Pin] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        entry = _strip_comment(raw)
        if entry and not entry.startswith("#"):
            _add(pins, _parse_pin(entry, path, number), path)
    return pins


def parse_hook_dependencies(text: str, hook_id: str, path: str) -> dict[str, Pin]:
    """Return the ``additional_dependencies`` pins of one hook, keyed by normalized name.

    A hook block runs from its ``- id:`` line until a line indented no deeper than that dash.
    A missing hook or an absent or empty list raises, so a layout change cannot make the check
    pass without comparing anything.
    """
    lines = text.splitlines()
    starts = [
        (index, len(match.group(1)))
        for index, raw in enumerate(lines)
        if (match := _HOOK_START.match(raw)) and match.group(2).strip("'\"") == hook_id
    ]
    if not starts:
        raise PinFormatError(f"{path}: no hook with id '{hook_id}' was found.")
    if len(starts) > 1:
        # pre-commit allows repeated ids, but the checker cannot tell which copy is meant.
        raise PinFormatError(
            f"{path}: hook id '{hook_id}' appears more than once (lines "
            f"{', '.join(str(index + 1) for index, _ in starts)}); rename one so the check "
            "compares the intended hook."
        )
    start, indent = starts[0]

    pins: dict[str, Pin] = {}
    key_indent = item_indent = None
    for index in range(start + 1, len(lines)):
        raw = lines[index]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        depth = len(raw) - len(raw.lstrip())
        if key_indent is None:
            if depth <= indent:
                break
            key = _DEPS_KEY.match(raw)
            if key:
                key_indent = len(key.group(1))
            elif stripped.startswith("additional_dependencies:"):
                raise PinFormatError(
                    f"{path}:{index + 1}: write hook '{hook_id}' additional_dependencies as a "
                    "block list (one '- NAME==VERSION' per line)."
                )
            continue
        if stripped == "-":
            raise PinFormatError(
                f"{path}:{index + 1}: empty list item in hook '{hook_id}' additional_dependencies."
            )
        item = _LIST_ITEM.match(raw)
        if not item and depth > key_indent:
            # YAML folds this line into the previous item, e.g. an appended environment marker.
            raise PinFormatError(
                f"{path}:{index + 1}: unexpected continuation line in hook '{hook_id}' "
                "additional_dependencies. Write each dependency on one line."
            )
        if not item or depth < key_indent:
            break
        if item_indent is None:
            item_indent = depth
        elif depth != item_indent:
            # YAML would read a deeper "- x" as part of the previous item's text.
            raise PinFormatError(
                f"{path}:{index + 1}: list item indent differs from the previous items of "
                f"hook '{hook_id}'. Align every '- NAME==VERSION' at the same indent."
            )
        entry = _strip_comment(item.group(2)).strip("'\"")
        _add(pins, _parse_pin(entry, path, index + 1), path)

    if not pins:
        raise PinFormatError(
            f"{path}: hook '{hook_id}' has no additional_dependencies entries to compare."
        )
    return pins


def find_drift(
    requirements_text: str,
    config_text: str,
    requirements_path: str = "requirements.txt",
    config_path: str = ".pre-commit-config.yaml",
) -> list[str]:
    """Return one actionable message per disagreement; empty when the files are consistent."""
    required = parse_requirements(requirements_text, requirements_path)
    problems: list[str] = []
    for hook, tool_only in sorted(TOOL_ONLY.items()):
        declared = parse_hook_dependencies(config_text, hook, config_path)
        for name, pin in sorted(required.items()):
            where = f"{name}: {requirements_path}:{pin.line} pins {pin.text}"
            found = declared.get(name)
            if found is None:
                problems.append(
                    f"{where} but it is missing from hook '{hook}' ({config_path}). "
                    f"Add '{pin.text}' to its additional_dependencies."
                )
            elif found.version != pin.version:
                problems.append(
                    f"{where}, hook '{hook}' ({config_path}:{found.line}) pins {found.text}. "
                    f"Set the hook entry to '{pin.text}'."
                )
        for name, found in sorted(declared.items()):
            if name not in required and name not in tool_only:
                problems.append(
                    f"{name}: hook '{hook}' ({config_path}:{found.line}) lists {found.text}, "
                    f"which is not in {requirements_path} and not an allowed tool-only "
                    "dependency. Add it to requirements.txt, or to TOOL_ONLY in "
                    "scripts/check_dependency_pins.py if it is a tool."
                )
    return problems


def _display(path: Path) -> str:
    """Show a path relative to the working directory when it lives under it."""
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path)


def main(argv: list[str] | None = None) -> int:
    """Compare the files and return the exit status described in the module docstring."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--requirements", type=Path, default=ROOT / "requirements.txt")
    parser.add_argument("--config", type=Path, default=ROOT / ".pre-commit-config.yaml")
    args = parser.parse_args(argv)

    try:
        requirements_text = args.requirements.read_text()
        config_text = args.config.read_text()
    except (OSError, UnicodeDecodeError) as error:
        path = getattr(error, "filename", None) or "input"
        print(f"Cannot read {path}: {error}", file=sys.stderr)
        return 2
    try:
        requirements_name, config_name = _display(args.requirements), _display(args.config)
        problems = find_drift(requirements_text, config_text, requirements_name, config_name)
        pin_count = len(parse_requirements(requirements_text, requirements_name))
    except PinFormatError as error:
        print(error, file=sys.stderr)
        return 2

    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print(
            f"\n{len(problems)} dependency pin problem(s). The pyright and unittests hooks must "
            "mirror every runtime pin in requirements.txt.",
            file=sys.stderr,
        )
        return 1
    print(
        f"OK: {pin_count} runtime pins in {requirements_name} match hooks "
        f"{', '.join(sorted(TOOL_ONLY))} in {config_name}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
