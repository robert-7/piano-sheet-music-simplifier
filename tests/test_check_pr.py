import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import check_pr


class CheckPrTests(unittest.TestCase):
    def test_passes_current_changed_paths_to_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

            def commit(message):
                git("-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-qm", message)

            git("init", "-q")
            for name, content in {
                ".gitignore": "ignored.md\n",
                "unstaged.md": "Before\n",
                "deleted.md": "Remove me\n",
            }.items():
                (root / name).write_text(content)
            git("add", ".")
            commit("Base")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            (root / "committed.md").write_text("Committed\n")
            git("add", "committed.md")
            commit("Branch change")

            (root / "deleted.md").unlink()
            (root / "unstaged.md").write_text("After\n")
            (root / "staged.py").write_text("# Staged\n")
            git("add", "staged.py")
            (root / "new file.md").write_text("Untracked\n")
            (root / "ignored.md").touch()

            original_directory = Path.cwd()
            try:
                with (
                    patch.object(check_pr, "__file__", str(root / "scripts/check_pr.py")),
                    patch.object(sys, "argv", ["check_pr.py"]),
                    patch.object(check_pr.shutil, "which", return_value="available"),
                    patch.object(check_pr, "find_spec", return_value=True),
                    patch.object(check_pr.subprocess, "call", return_value=1) as run,
                ):
                    self.assertEqual(check_pr.main(), 1)
            finally:
                os.chdir(original_directory)

            run.assert_called_once_with([
                sys.executable, "-m", "pre_commit", "run", "--files",
                "committed.md", "new file.md", "staged.py", "unstaged.md",
            ])
