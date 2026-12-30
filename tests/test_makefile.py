"""Exercise the host shortcuts without Docker, private scores or credentials."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = ["compose", "run", "--rm", "piano-learning", "python3", "main.py"]


@unittest.skipUnless((ROOT / ".git").exists() and shutil.which("make"), "needs a checkout with Make")
class MakefileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        docker = Path(directory.name) / "docker"
        docker.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit "${DOCKER_STATUS:-0}"\n')
        docker.chmod(0o755)
        self.env = {"PATH": directory.name + os.pathsep + os.environ["PATH"]}

    def invoke(self, *args, success=True):
        result = subprocess.run(
            ["make", "-s", *args], cwd=ROOT, env=self.env, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def test_default_help_does_not_run_docker(self):
        self.env["DOCKER_STATUS"] = "1"
        self.assertIn("make fix-score", self.invoke().stdout)

    def test_score_commands_preserve_paths_and_option_order(self):
        path = "user/input/Pianist's Study (1).mxl"
        for target, command, extra in [
            ("pdf", "generate_simplified_pdf", ["--musicxml_path"]),
            ("simplify", "generate_simplified_musicxml", []),
            ("fix-score", "repair_musicxml", []),
            ("analyze", "generate_analysis_of_musicxml", []),
            ("render", "convert_musicxml_to_pdf", []),
        ]:
            with self.subTest(target=target):
                result = self.invoke(target, f"INPUT={path}", "OUT=user/output/new run")
                self.assertEqual(result.stdout.splitlines(), RUN + ["--out-dir", "user/output/new run", command, *extra, path])

    def test_pdf_input_and_options(self):
        path = "user/input/My Song.PDF"
        result = self.invoke("pdf", f"INPUT={path}", "ARGS=--simplifier openai --use-agent")
        self.assertEqual(result.stdout.splitlines(), RUN + [
            "generate_simplified_pdf", "--pdf_path", path, "--simplifier", "openai", "--use-agent",
        ])
        result = self.invoke("convert", f"INPUT={path}", "ARGS=--rasterize --dpi 300")
        self.assertEqual(result.stdout.splitlines(), RUN + ["convert_pdf_to_musicxml", path, "--rasterize", "--dpi", "300"])

    def test_repair_can_opt_in_to_pdf_transcription(self):
        result = self.invoke("fix-score", "INPUT=music.xml", "ARGS=--ai-pdf original.pdf")
        self.assertEqual(result.stdout.splitlines(), RUN + ["repair_musicxml", "music.xml", "--ai-pdf", "original.pdf"])

    def test_two_path_commands(self):
        result = self.invoke("apply-plan", "INPUT=a.xml", "PLAN=my plan.json")
        self.assertEqual(result.stdout.splitlines(), RUN + ["apply_simplification_plan", "a.xml", "my plan.json"])
        result = self.invoke("compare", "A=run one", "B=run two")
        self.assertEqual(result.stdout.splitlines(), RUN + ["compare_runs", "run one", "run two"])

    def test_two_path_commands_honor_out_and_args(self):
        result = self.invoke("apply-plan", "INPUT=a.xml", "PLAN=p.json", "OUT=user/output/x", "ARGS=--manual")
        self.assertEqual(result.stdout.splitlines(), RUN + [
            "--out-dir", "user/output/x", "apply_simplification_plan", "a.xml", "p.json", "--manual",
        ])
        result = self.invoke("compare", "A=a", "B=b", "OUT=user/output/x", "ARGS=--json")
        self.assertEqual(result.stdout.splitlines(), RUN + [
            "--out-dir", "user/output/x", "compare_runs", "a", "b", "--json",
        ])

    def test_args_are_not_glob_expanded(self):
        # The repo root always contains a Makefile, so an expanded "*" would differ from the literal.
        result = self.invoke("simplify", "INPUT=a.xml", "ARGS=--x *")
        self.assertEqual(result.stdout.splitlines(), RUN + ["generate_simplified_musicxml", "a.xml", "--x", "*"])

    def test_input_cannot_be_an_option(self):
        result = self.invoke("fix-score", "INPUT=--help", success=False)
        self.assertIn("INPUT", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_docker_targets(self):
        self.assertEqual(self.invoke("build").stdout.splitlines(), ["compose", "build", "piano-learning"])
        self.assertEqual(self.invoke("shell").stdout.splitlines(), ["compose", "run", "--rm", "piano-learning", "bash"])
        self.assertEqual(self.invoke("test").stdout.splitlines(), [
            "compose", "run", "--rm", "--build", "piano-learning",
            "python3", "-m", "unittest", "discover", "-s", "tests", "-v",
        ])

    def test_host_user_is_exported_to_compose(self):
        script = Path(self.env["PATH"].split(os.pathsep)[0]) / "docker"
        script.write_text('#!/bin/sh\nprintf "%s:%s\\n" "$UID" "$GID"\n')
        expected = f"{os.getuid()}:{os.getgid()}"
        self.assertEqual(self.invoke("shell").stdout.strip(), expected)

    def test_missing_arguments_stop_before_docker(self):
        for args, missing in [(("fix-score",), "INPUT"), (("apply-plan", "INPUT=a.xml"), "PLAN"), (("compare", "A=a"), "B")]:
            with self.subTest(args=args):
                result = self.invoke(*args, success=False)
                self.assertIn(missing, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_docker_failure_fails_make(self):
        self.env["DOCKER_STATUS"] = "1"
        for args in [("fix-score", "INPUT=broken.xml"), ("apply-plan", "INPUT=a.xml", "PLAN=p.json"),
                     ("compare", "A=a", "B=b"), ("build",)]:
            with self.subTest(args=args):
                self.invoke(*args, success=False)
