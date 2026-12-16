"""Guard the runtime-pin mirror between requirements.txt and the pre-commit hooks.

Most tests run on synthetic text so each rule is exercised in isolation. The
``RealRepositoryTests`` read the checked-in files, which proves the parser
understands the real file shapes and cannot pass vacuously. They skip when the
files are absent (the Docker image is not a checkout).
"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from scripts import check_dependency_pins as cdp

ROOT = Path(__file__).resolve().parents[1]
REAL_REQUIREMENTS = ROOT / "requirements.txt"
REAL_CONFIG = ROOT / ".pre-commit-config.yaml"

RUNTIME = ["Jinja2==3.1.6", "music21==10.5.0", "python-dotenv==1.2.3"]


def requirements(*lines):
    return "\n".join(lines) + "\n"


def config(pyright, unittests, eol="\n"):
    """Render a minimal config with both hooks, framed by unrelated YAML."""
    def items(entries):
        return [f"          - {entry}" for entry in entries]

    lines = [
        "repos:",
        "  - repo: local",
        "    hooks:",
        "      - id: other-hook",
        "        entry: true",
        "        additional_dependencies:",
        "          - unrelated==9.9",
        "      - id: pyright",
        "        language: python",
        "        additional_dependencies:",
        *items(pyright),
        "        pass_filenames: true",
        "      - id: unittests",
        "        language: python",
        "        additional_dependencies:",
        *items(unittests),
        "        pass_filenames: false",
    ]
    return eol.join(lines) + eol


def drift(req_lines, pyright, unittests):
    return cdp.find_drift(requirements(*req_lines), config(pyright, unittests))


class ParseTests(unittest.TestCase):
    def test_names_compare_after_normalization(self):
        self.assertEqual(
            drift(["Jinja2==3.1.6", "python_dotenv==1.2.3"],
                  ["jinja2==3.1.6", "python-dotenv==1.2.3", "pyright==1.1.411"],
                  ["JINJA2==3.1.6", "python.dotenv==1.2.3"]),
            [],
        )

    def test_comments_blank_lines_quotes_inline_comments_and_crlf_parse(self):
        req = "# runtime pins\r\n\r\nmusic21==10.5.0  # parser\r\n"
        cfg = config(['"music21==10.5.0"  # why', "pyright==1.1.411"],
                     ["'music21==10.5.0'"], eol="\r\n")
        self.assertEqual(cdp.find_drift(req, cfg), [])

    def test_unsupported_requirement_lines_are_rejected(self):
        for bad in ["x>=1", "x", "x[extra]==1", 'x==1; python_version<"3.12"', "-r other.txt"]:
            with self.subTest(line=bad), self.assertRaises(cdp.PinFormatError) as ctx:
                cdp.parse_requirements(requirements("ok==1", bad), "requirements.txt")
            message = str(ctx.exception)
            self.assertIn("requirements.txt", message)
            self.assertIn(":2", message)
            self.assertIn("NAME==VERSION", message)

    def test_unsupported_hook_dependency_is_rejected_with_its_location(self):
        cfg = config(["music21>=10"], ["music21==10.5.0"])
        with self.assertRaises(cdp.PinFormatError) as ctx:
            cdp.parse_hook_dependencies(cfg, "pyright", ".pre-commit-config.yaml")
        self.assertIn(".pre-commit-config.yaml", str(ctx.exception))
        self.assertIn("NAME==VERSION", str(ctx.exception))

    def test_missing_hook_is_an_error(self):
        with self.assertRaises(cdp.PinFormatError) as ctx:
            cdp.parse_hook_dependencies("repos: []\n", "unittests", "cfg.yaml")
        self.assertIn("unittests", str(ctx.exception))

    def test_hook_without_additional_dependencies_is_an_error(self):
        cfg = "repos:\n  - repo: local\n    hooks:\n      - id: unittests\n        entry: x\n"
        with self.assertRaises(cdp.PinFormatError) as ctx:
            cdp.parse_hook_dependencies(cfg, "unittests", "cfg.yaml")
        self.assertIn("unittests", str(ctx.exception))
        self.assertIn("additional_dependencies", str(ctx.exception))

    def test_dependencies_of_a_neighbouring_hook_are_not_attributed(self):
        # `other-hook` precedes `pyright` and carries its own list.
        pins = cdp.parse_hook_dependencies(config(["a==1"], ["b==2"]), "pyright", "cfg.yaml")
        self.assertEqual(sorted(pins), ["a"])

    def test_duplicate_requirement_is_an_error(self):
        with self.assertRaises(cdp.PinFormatError) as ctx:
            cdp.parse_requirements(requirements("a==1", "A==2"), "requirements.txt")
        self.assertIn("twice", str(ctx.exception))


HOOK_HEAD = "repos:\n  - repo: local\n    hooks:\n"


def hook(hook_id, *body):
    return f"      - id: {hook_id}\n" + "".join(f"        {line}\n" for line in body)


class HookBlockShapeTests(unittest.TestCase):
    """Layouts a maintainer could plausibly write that must neither pass nor mislead."""

    def parse(self, text, hook_id="unittests"):
        return cdp.parse_hook_dependencies(HOOK_HEAD + text, hook_id, "cfg.yaml")

    def test_duplicate_hook_id_is_an_error(self):
        text = hook("pyright", "additional_dependencies:", "  - a==1") + hook(
            "pyright", "additional_dependencies:", "  - a==2")
        with self.assertRaises(cdp.PinFormatError) as ctx:
            self.parse(text, "pyright")
        self.assertIn("more than once", str(ctx.exception))
        self.assertIn("pyright", str(ctx.exception))

    def test_deeper_indented_item_is_an_error_not_a_second_pin(self):
        text = hook("unittests", "additional_dependencies:", "  - a==1", "    - b==2")
        with self.assertRaises(cdp.PinFormatError) as ctx:
            self.parse(text)
        self.assertIn("cfg.yaml:", str(ctx.exception))
        self.assertIn("indent", str(ctx.exception))

    def test_bare_dash_item_is_an_error_not_the_end_of_the_list(self):
        text = hook("unittests", "additional_dependencies:", "  - a==1", "  -", "  - b==2")
        with self.assertRaises(cdp.PinFormatError) as ctx:
            self.parse(text)
        self.assertIn("empty list item", str(ctx.exception))

    def test_continuation_line_after_the_last_item_is_an_error(self):
        # YAML folds this line into the previous scalar, turning the pin into a conditional one.
        text = hook("unittests", "additional_dependencies:", "  - a==1",
                    "  - b==2", "    ; python_version < '3.13'", "pass_filenames: false")
        with self.assertRaises(cdp.PinFormatError) as ctx:
            self.parse(text)
        self.assertIn("cfg.yaml:", str(ctx.exception))
        self.assertIn("continuation", str(ctx.exception))
        self.assertIn("one line", str(ctx.exception))

    def test_continuation_line_in_the_middle_of_the_list_is_an_error(self):
        text = hook("unittests", "additional_dependencies:", "  - a==1",
                    "    ; python_version < '3.13'", "  - b==2")
        with self.assertRaises(cdp.PinFormatError) as ctx:
            self.parse(text)
        self.assertIn("continuation", str(ctx.exception))

    def test_full_line_comments_inside_the_list_are_skipped(self):
        text = hook("unittests", "additional_dependencies:", "  - a==1",
                    "  # why b", "  - b==2")
        self.assertEqual(sorted(self.parse(text)), ["a", "b"])

    def test_list_last_in_a_hook_does_not_take_the_next_hooks_dependencies(self):
        text = (hook("pyright", "language: python", "additional_dependencies:", "  - a==1")
                + hook("unittests", "language: python", "additional_dependencies:", "  - b==2"))
        self.assertEqual(sorted(self.parse(text, "pyright")), ["a"])
        self.assertEqual(sorted(self.parse(text, "unittests")), ["b"])

    def test_items_at_the_key_indent_are_read(self):
        text = hook("unittests", "additional_dependencies:", "- a==1", "- b==2", "pass_filenames: false")
        self.assertEqual(sorted(self.parse(text)), ["a", "b"])

    def test_flow_list_and_alias_are_rejected(self):
        for value in ["[a==1]", "*runtime"]:
            with self.subTest(value=value), self.assertRaises(cdp.PinFormatError) as ctx:
                self.parse(hook("unittests", f"additional_dependencies: {value}"))
            self.assertIn("block list", str(ctx.exception))

    def test_key_with_no_items_is_an_error(self):
        for body in (["additional_dependencies:"], ["additional_dependencies:", "pass_filenames: false"]):
            with self.subTest(body=body), self.assertRaises(cdp.PinFormatError) as ctx:
                self.parse(hook("unittests", *body))
            self.assertIn("no additional_dependencies entries", str(ctx.exception))


class DriftTests(unittest.TestCase):
    def test_matching_pins_have_no_drift(self):
        self.assertEqual(
            drift(RUNTIME, RUNTIME + ["pyright==1.1.411"], RUNTIME), [])

    def test_version_mismatch_names_package_and_both_locations(self):
        pyright = ["Jinja2==3.1.6", "music21==10.6.0", "python-dotenv==1.2.3",
                   "pyright==1.1.411"]
        problems = drift(RUNTIME, pyright, RUNTIME)
        self.assertEqual(len(problems), 1)
        message = problems[0]
        for expected in ["music21", "10.5.0", "10.6.0", "requirements.txt:2",
                         ".pre-commit-config.yaml:", "pyright", "music21==10.5.0"]:
            self.assertIn(expected, message)
        self.assertNotIn("unittests", message)

    def test_requirements_only_change_is_reported_for_both_hooks(self):
        req = ["Jinja2==3.1.6", "music21==10.7.0", "python-dotenv==1.2.3"]
        problems = drift(req, RUNTIME + ["pyright==1.1.411"], RUNTIME)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all("music21" in p and "10.7.0" in p for p in problems))

    def test_pin_missing_from_hook_is_reported(self):
        problems = drift(RUNTIME, RUNTIME + ["pyright==1.1.411"],
                         ["music21==10.5.0", "python-dotenv==1.2.3"])
        self.assertEqual(len(problems), 1)
        for expected in ["jinja2", "unittests", "Jinja2==3.1.6", "missing"]:
            self.assertIn(expected.lower(), problems[0].lower())

    def test_unlisted_hook_dependency_is_reported(self):
        problems = drift(RUNTIME, RUNTIME + ["pyright==1.1.411"], RUNTIME + ["requests==2.0"])
        self.assertEqual(len(problems), 1)
        self.assertIn("requests", problems[0])
        self.assertIn("requirements.txt", problems[0])
        self.assertIn("TOOL_ONLY", problems[0])

    def test_pyright_is_allowed_as_tool_only_in_pyright_hook_only(self):
        self.assertEqual(drift(RUNTIME, RUNTIME + ["pyright==1.1.411"], RUNTIME), [])
        problems = drift(RUNTIME, RUNTIME + ["pyright==1.1.411"], RUNTIME + ["pyright==1.1.411"])
        self.assertEqual(len(problems), 1)
        self.assertIn("unittests", problems[0])


class MainTests(unittest.TestCase):
    def run_main(self, req_text, cfg_text, config_name=".pre-commit-config.yaml"):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "requirements.txt").write_text(req_text)
            (root / ".pre-commit-config.yaml").write_text(cfg_text)
            argv = ["--requirements", str(root / "requirements.txt"),
                    "--config", str(root / config_name)]
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                status = cdp.main(argv)
        return status, out.getvalue(), err.getvalue()

    def test_consistent_files_exit_zero_and_say_what_was_checked(self):
        status, out, err = self.run_main(
            requirements(*RUNTIME), config(RUNTIME + ["pyright==1.1.411"], RUNTIME))
        self.assertEqual((status, err), (0, ""))
        for expected in ["OK", "3 runtime pins", "pyright", "unittests"]:
            self.assertIn(expected, out)

    def test_drift_exits_one_and_prints_each_problem_to_stderr(self):
        status, out, err = self.run_main(
            requirements("music21==10.5.0"),
            config(["music21==10.6.0", "pyright==1.1.411"], ["music21==10.4.0"]))
        self.assertEqual(status, 1)
        self.assertEqual(out, "")
        self.assertIn("10.6.0", err)
        self.assertIn("10.4.0", err)
        self.assertIn("requirements.txt", err)

    def test_unparseable_input_exits_two(self):
        status, _, err = self.run_main(
            requirements("music21>=10"), config(["music21==10.5.0"], ["music21==10.5.0"]))
        self.assertEqual(status, 2)
        self.assertIn("NAME==VERSION", err)

    def test_unreadable_file_exits_two_naming_the_path(self):
        status, _, err = self.run_main(requirements(*RUNTIME), "", config_name="absent.yaml")
        self.assertEqual(status, 2)
        self.assertIn("absent.yaml", err)


# Keyed on the checkout, not on the files under test, so deleting or renaming one of them
# fails these tests instead of skipping them (the Docker image has no .git).
@unittest.skipUnless((ROOT / ".git").exists(), "requires a repository checkout")
class RealRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.req_text = REAL_REQUIREMENTS.read_text()
        self.cfg_text = REAL_CONFIG.read_text()

    def test_repository_pins_are_consistent(self):
        self.assertEqual(cdp.find_drift(self.req_text, self.cfg_text), [])

    def test_parser_finds_every_runtime_pin_in_both_hooks(self):
        required = cdp.parse_requirements(self.req_text, "requirements.txt")
        self.assertTrue(required, "requirements.txt parsed to no pins")
        for hook in cdp.TOOL_ONLY:
            with self.subTest(hook=hook):
                found = cdp.parse_hook_dependencies(self.cfg_text, hook, ".pre-commit-config.yaml")
                self.assertLessEqual(set(required), set(found))

    def test_changing_one_real_hook_pin_is_detected(self):
        # Mutate the exact line the parser located, so quoting or key order cannot
        # redirect the edit to another hook.
        pins = cdp.parse_hook_dependencies(self.cfg_text, "pyright", ".pre-commit-config.yaml")
        pin = pins["music21"]
        lines = self.cfg_text.splitlines(keepends=True)
        lines[pin.line - 1] = lines[pin.line - 1].replace(pin.text, "music21==0.0.1")
        problems = cdp.find_drift(self.req_text, "".join(lines))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("music21", problems[0])
        self.assertIn("hook 'pyright'", problems[0])


if __name__ == "__main__":
    unittest.main()
