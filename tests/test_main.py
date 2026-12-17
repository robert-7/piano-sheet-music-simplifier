import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from music21 import note
from music21 import stream

import main

REPO_ROOT = Path(__file__).resolve().parents[1]


class MainCliTests(unittest.TestCase):
    def test_resolve_log_level_defaults_to_info(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(main.resolve_log_level(), main.logging.INFO)

    def test_resolve_log_level_reads_env(self):
        with mock.patch.dict(os.environ, {"LOG_LEVEL": "debug"}, clear=True):
            self.assertEqual(main.resolve_log_level(), main.logging.DEBUG)

    def test_resolve_log_level_rejects_invalid_values(self):
        with mock.patch.dict(os.environ, {"LOG_LEVEL": "chatty"}, clear=True):
            with self.assertRaisesRegex(ValueError, "Invalid LOG_LEVEL"):
                main.resolve_log_level()

    def test_import_main_without_openai_api_key(self):
        env = dict(os.environ)
        env.pop("OPENAI_API_KEY", None)

        result = subprocess.run(
            [sys.executable, "-c", "import main; print('ok')"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("ok", result.stdout)

    def test_generate_simplified_musicxml_defaults_to_music21(self):
        parser = main.build_parser()

        args = parser.parse_args(["generate_simplified_musicxml", "user/input/example.musicxml"])

        self.assertEqual(main.resolve_simplifier(args), main.SIMPLIFIER_MUSIC21)
        main.validate_simplifier_args(args)

    def test_generate_simplified_musicxml_can_select_openai(self):
        parser = main.build_parser()

        args = parser.parse_args(
            [
                "generate_simplified_musicxml",
                "user/input/example.musicxml",
                "--simplifier",
                "openai",
            ]
        )

        self.assertEqual(main.resolve_simplifier(args), main.SIMPLIFIER_OPENAI)
        main.validate_simplifier_args(args)

    def test_manual_requires_openai_simplifier(self):
        parser = main.build_parser()

        args = parser.parse_args(
            [
                "generate_simplified_musicxml",
                "user/input/example.musicxml",
                "--manual",
            ]
        )

        with self.assertRaisesRegex(ValueError, "--manual requires --simplifier openai."):
            main.validate_simplifier_args(args)

    def test_use_agent_requires_openai_simplifier(self):
        parser = main.build_parser()

        args = parser.parse_args(
            [
                "generate_simplified_musicxml",
                "user/input/example.musicxml",
                "--use-agent",
            ]
        )

        with self.assertRaisesRegex(ValueError, "--use-agent requires --simplifier openai."):
            main.validate_simplifier_args(args)

    def test_generate_simplified_pdf_supports_openai_backend(self):
        parser = main.build_parser()

        args = parser.parse_args(
            [
                "generate_simplified_pdf",
                "--musicxml_path",
                "user/input/example.musicxml",
                "--simplifier",
                "openai",
                "--use-agent",
            ]
        )

        self.assertEqual(main.resolve_simplifier(args), main.SIMPLIFIER_OPENAI)
        main.validate_simplifier_args(args)

    def _run_generate_simplified_pdf_failing(self, argv_tail, error):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["main.py", "--out-dir", tmp, "generate_simplified_pdf", *argv_tail]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(main.logging, "basicConfig"),
                mock.patch.object(main, "run_simplification_backend", side_effect=error),
                self.assertLogs(main.logger, level="ERROR") as logs,
                self.assertRaises(SystemExit) as raised,
            ):
                main.main()
        return raised.exception.code, "\n".join(logs.output)

    def test_generate_simplified_pdf_exits_nonzero_and_names_the_musicxml_input(self):
        code, log = self._run_generate_simplified_pdf_failing(
            ["--musicxml_path", "user/input/one_part.musicxml"],
            ValueError("expected exactly 2 parts, got 1"),
        )

        self.assertEqual(code, 1)
        self.assertIn("user/input/one_part.musicxml", log)
        self.assertNotIn("None", log.splitlines()[0])

    def _write_score_with_parts(self, directory: str, count: int) -> str:
        score = stream.Score()
        for index in range(count):
            part = stream.Part()
            bar = stream.Measure(number=1)
            bar.insert(0, note.Note("C4", quarterLength=4.0))
            part.append(bar)
            score.append(part)
        path = Path(directory) / f"{count}_parts.musicxml"
        score.write("musicxml", fp=str(path))
        return str(path)

    def test_unsupported_part_counts_are_refused_by_the_cli_with_nothing_written(self):
        for count in (1, 3):
            with self.subTest(parts=count), tempfile.TemporaryDirectory() as tmp:
                input_path = self._write_score_with_parts(tmp, count)
                out_dir = Path(tmp) / "out"
                argv = ["main.py", "--out-dir", str(out_dir), "generate_simplified_pdf", "--musicxml_path", input_path]

                with (
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(main.logging, "basicConfig"),
                    self.assertLogs(level="ERROR") as logs,
                    self.assertRaises(SystemExit) as raised,
                ):
                    main.main()

                self.assertEqual(raised.exception.code, 1)
                self.assertIn("exactly 2 parts", "\n".join(logs.output))
                self.assertEqual(list(out_dir.glob("*.musicxml")), [])
                self.assertEqual(list(out_dir.glob("*.pdf")), [])

    def test_generate_simplified_musicxml_refuses_a_one_part_score(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_path = self._write_score_with_parts(tmp, 1)
            out_dir = Path(tmp) / "out"
            argv = ["main.py", "--out-dir", str(out_dir), "generate_simplified_musicxml", input_path]

            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(main.logging, "basicConfig"),
                self.assertRaisesRegex(ValueError, "exactly 2 parts"),
            ):
                main.main()

            self.assertEqual(list(out_dir.glob("*.musicxml")), [])

    def test_apply_simplification_plan_parser(self):
        parser = main.build_parser()

        args = parser.parse_args(
            [
                "apply_simplification_plan",
                "user/input/example.musicxml",
                "user/input/example_plan.json",
            ]
        )

        self.assertEqual(args.command, "apply_simplification_plan")
        self.assertEqual(args.musicxml_path, "user/input/example.musicxml")
        self.assertEqual(args.plan_path, "user/input/example_plan.json")

    def test_compare_runs_parser(self):
        parser = main.build_parser()

        args = parser.parse_args(
            [
                "compare_runs",
                "user/output/run-a",
                "user/output/run-b",
            ]
        )

        self.assertEqual(args.command, "compare_runs")
        self.assertEqual(args.run_a, "user/output/run-a")
        self.assertEqual(args.run_b, "user/output/run-b")

    def test_run_simplification_backend_dispatches_to_music21(self):
        # Patch the function on the real module object so the mock holds
        # regardless of whether the submodule was already imported elsewhere.
        from src.piano_learning.commands import generate_simplified_musicxml_using_music21 as music21_cmd

        with mock.patch.object(
            music21_cmd,
            "generate_simplified_musicxml_using_music21",
            return_value="music21-output.musicxml",
        ) as mocked:
            result = main.run_simplification_backend(
                "user/input/example.musicxml",
                Path("user/output"),
                main.SIMPLIFIER_MUSIC21,
            )

        self.assertEqual(result, "music21-output.musicxml")
        mocked.assert_called_once()

    def test_run_simplification_backend_dispatches_to_openai(self):
        # Patch the function on the real module object so the mock holds
        # regardless of whether the submodule was already imported elsewhere.
        from src.piano_learning.commands import generate_simplified_musicxml_using_ai as ai_cmd

        with mock.patch.object(
            ai_cmd,
            "generate_simplified_musicxml",
            return_value="openai-output.musicxml",
        ) as mocked:
            result = main.run_simplification_backend(
                "user/input/example.musicxml",
                Path("user/output"),
                main.SIMPLIFIER_OPENAI,
                use_agent=True,
            )

        self.assertEqual(result, "openai-output.musicxml")
        mocked.assert_called_once_with(
            "user/input/example.musicxml",
            Path("user/output"),
            use_agent=True,
            pdf_run=None,
        )


if __name__ == "__main__":
    unittest.main()
