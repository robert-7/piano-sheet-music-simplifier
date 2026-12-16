"""Regressions for the release check that do not require the external score tools."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fixtures import two_measure_broken_arpeggio_score

from scripts import smoke_pdf

ROOT = Path(__file__).resolve().parents[1]


class SmokePdfTests(unittest.TestCase):
    def test_failure_survives_tee_and_keeps_diagnostics_in_a_fresh_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            wrapper = scripts / "smoke_pdf.sh"
            shutil.copy(ROOT / "scripts" / wrapper.name, wrapper)
            # Stand in for Docker so this test also runs inside the project image.
            docker = root / "docker"
            docker.write_text("""#!/usr/bin/env bash
if [[ "$1" == build ]]; then
    while [[ "$1" != --iidfile ]]; do shift || exit 2; done
    echo image > "$2"
    exit 0
fi
echo "MuseScore failed" >&2
exit 23
""")
            docker.chmod(0o755)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}", GITHUB_OUTPUT="")
            for _ in range(2):
                result = subprocess.run(["bash", str(wrapper)], env=env, capture_output=True, text=True)
                self.assertEqual(23, result.returncode, result.stderr)
            logs = list((root / "user/output").glob("pdf-smoke.*/smoke.log"))
            self.assertEqual(2, len(logs))
            for log in logs:
                self.assertIn("MuseScore failed", log.read_text())

    def test_missing_measures_are_rejected_even_when_both_hands_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "short.musicxml"
            two_measure_broken_arpeggio_score().write("musicxml", fp=path)
            with self.assertRaisesRegex(ValueError, "expected bars"):
                smoke_pdf.read_hands(path)
