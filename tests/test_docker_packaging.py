"""Guard the Docker build-context contract without needing Docker.

``scripts/check_docker_context.sh`` is the authoritative check: it builds a real
context. It needs Docker, BuildKit and a base image, so it is not run by the
unit suite. These tests cover the structure that keeps the allowlist meaningful
and run anywhere the suite runs. They skip inside the image, which is not a git
checkout. A checkout without ``.dockerignore`` fails them instead of skipping.
"""
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERIGNORE = ROOT / ".dockerignore"
DOCKERFILE = ROOT / "Dockerfile"
COMPOSE = ROOT / "docker-compose.yml"

# Tracked top-level paths kept out of the image on purpose. A new top-level path
# must be allowlisted in .dockerignore or listed here, so the choice is explicit.
INTENTIONALLY_EXCLUDED = frozenset({
    ".agents", ".claude", ".coveragerc", ".dockerignore", ".github", ".gitignore",
    ".markdownlint.rb", ".pre-commit-config.yaml", ".vscode", ".yamllint.yaml",
    "AGENTS.md", "CLAUDE.md", "Dockerfile", "LICENSE", "Makefile", "README.md",
    "docker-compose.yml", "docs", "pyrightconfig.json", "user",
})

# Private names the allowlist must refuse at the root and inside every directory
# it opens. Upper-case extensions are included because matching is case-sensitive.
PRIVATE_NAMES = (
    ".env", ".env.local", ".envrc", ".netrc", ".DS_Store", "run.log", "notes.txt",
    "secrets.json", "credentials.json", "private.json", "id_rsa", "server.pem",
    "server.key", "private.pdf", "private.PDF", "private.xml", "private.XML",
    "private.musicxml", "private.MUSICXML", "private.mxl", "private.omr",
    "private.mscz", "private.mscx", "private.mid", "private.midi", "private.ly",
)
PRIVATE_DIRS = (
    "", "user/input", "src", "src/piano_learning", "src/piano_learning/resources",
    "tests", "tests/data", "scripts",
)

# Sources the Dockerfile may copy from the filtered context.
ALLOWED_COPY_SOURCES = frozenset({"requirements.txt", "."})


def glob_to_regex(pattern):
    """Translate a .dockerignore pattern to a regex, following Docker's rules.

    ``*`` and ``?`` stay within one path segment, ``**`` crosses segments and
    ``**/`` also matches no directory at all.
    """
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def read_rules():
    """Return the pattern lines of .dockerignore, without comments or blanks."""
    lines = (line.strip() for line in DOCKERIGNORE.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def copy_sources(dockerfile_text):
    """Yield the source arguments of each COPY or ADD that reads the context."""
    joined = re.sub(r"\\\n", " ", dockerfile_text)
    for line in joined.splitlines():
        match = re.match(r"\s*(?:COPY|ADD)\s+(.*)", line, re.IGNORECASE)
        if not match:
            continue
        words = match.group(1).split()
        if any(word.startswith("--from") for word in words):
            continue
        yield [word for word in words if not word.startswith("--")][:-1]


# `.git` is a file in a linked worktree, so test for existence, not for a directory.
# Keying the skip on `.dockerignore` would let deleting it skip its own tests.
IN_CHECKOUT = (ROOT / ".git").exists()


@unittest.skipUnless(IN_CHECKOUT, "needs the repository checkout")
class DockerBuildContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DOCKERIGNORE.is_file():
            raise AssertionError(".dockerignore is missing from the repository")
        try:
            listing = subprocess.run(
                ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True,
            ).stdout
        except (OSError, subprocess.CalledProcessError) as error:
            raise unittest.SkipTest(f"needs a git checkout: {error}")
        cls.tracked = sorted(p for p in listing.decode().split("\0") if p)
        cls.rules = read_rules()
        # Docker cleans each pattern, so a trailing slash does not change it.
        cls.allow = [glob_to_regex(rule[1:].rstrip("/")) for rule in cls.rules[1:]]
        cls.allowed_top = {rule[1:].split("/")[0] for rule in cls.rules[1:]}

    @staticmethod
    def matches(rx, path):
        """True if the rule matches the path or one of its parent directories."""
        parts = path.split("/")
        return any(rx.fullmatch("/".join(parts[:n])) for n in range(1, len(parts) + 1))

    def included(self, path):
        """True if the context keeps the path.

        After the leading ``*`` only allow rules remain, so a path is excluded
        unless one of them matches, which is how Docker's last-match-wins rule
        plays out for this file.
        """
        return any(self.matches(rx, path) for rx in self.allow)

    def test_everything_is_excluded_unless_allowed(self):
        self.assertEqual("*", self.rules[0])
        denies = [rule for rule in self.rules[1:] if not rule.startswith("!")]
        self.assertEqual([], denies, "only allow rules may follow the leading *")

    def test_allow_rules_start_with_a_literal_top_level_path(self):
        for rule in self.rules[1:]:
            top = rule[1:].split("/")[0]
            self.assertRegex(top, r"^[^*?\[\]!/]+$", rule)

    def test_every_allow_rule_matches_a_tracked_file(self):
        for rule, rx in zip(self.rules[1:], self.allow):
            matches = [p for p in self.tracked if self.matches(rx, p)]
            self.assertTrue(matches, f"stale or mistyped allow rule: {rule}")

    def test_tracked_files_under_allowed_paths_reach_the_image(self):
        dropped = [
            p for p in self.tracked
            if p.split("/")[0] in self.allowed_top and not self.included(p)
        ]
        self.assertEqual(
            [], dropped,
            "tracked files under an allowlisted path that no rule keeps; add a rule",
        )

    def test_tracked_files_outside_allowed_paths_stay_out(self):
        leaked = [
            p for p in self.tracked
            if p.split("/")[0] not in self.allowed_top and self.included(p)
        ]
        self.assertEqual([], leaked)

    def test_every_top_level_path_has_an_explicit_decision(self):
        top_level = {p.split("/")[0] for p in self.tracked}
        undecided = top_level - self.allowed_top - INTENTIONALLY_EXCLUDED
        self.assertEqual(
            set(), undecided,
            "new top-level path: allowlist it in .dockerignore if the image needs "
            "it, otherwise add it to INTENTIONALLY_EXCLUDED",
        )
        self.assertEqual(
            set(), INTENTIONALLY_EXCLUDED - top_level,
            "INTENTIONALLY_EXCLUDED lists a path that is no longer tracked",
        )
        self.assertEqual(set(), INTENTIONALLY_EXCLUDED & self.allowed_top)

    def test_private_names_are_refused_everywhere(self):
        kept = [
            f"{directory}/{name}".lstrip("/")
            for directory in PRIVATE_DIRS
            for name in PRIVATE_NAMES
            if self.included(f"{directory}/{name}".lstrip("/"))
        ]
        self.assertEqual(
            [], kept,
            "the allowlist keeps private names; name files by extension or path "
            "instead of allowing a whole directory or a broad glob",
        )

    def test_env_template_is_the_only_env_file_allowed(self):
        env_rules = [rule for rule in self.rules if ".env" in rule]
        self.assertEqual(["!.env.template"], env_rules)

    def test_dockerfile_copies_only_the_filtered_context(self):
        sources = {s for group in copy_sources(DOCKERFILE.read_text()) for s in group}
        # Equality, not a subset: dropping `COPY . .` would build an image with
        # dependencies but no application, and still satisfy a subset check.
        self.assertEqual(ALLOWED_COPY_SOURCES, sources)

    def test_no_dockerfile_specific_ignore_file(self):
        # BuildKit prefers Dockerfile.dockerignore over .dockerignore, which would
        # silently bypass the allowlist.
        self.assertEqual([], sorted(p.name for p in ROOT.glob("*.dockerignore")
                                    if p.name != ".dockerignore"))

    def test_compose_builds_the_repository_root_with_the_checked_dockerfile(self):
        text = COMPOSE.read_text()
        self.assertRegex(text, r"(?m)^\s+context:\s*\.\s*$")
        self.assertRegex(text, r"(?m)^\s+dockerfile:\s*Dockerfile\s*$")

    def test_compose_passes_every_variable_the_app_reads(self):
        # .env is excluded from the image, so Compose must supply settings such as
        # LOG_LEVEL and OPENAI_MODEL, or the container silently ignores them. A
        # bare name passes the host value and leaves it unset otherwise, which
        # keeps the app's own defaults; `NAME=${NAME:-}` would override them
        # with an empty string.
        read = set()
        for path in [ROOT / "main.py", *(ROOT / "src").rglob("*.py")]:
            read.update(re.findall(
                r"""(?:getenv|_get_required_env)\(\s*["']([A-Z][A-Z0-9_]*)["']""",
                path.read_text(),
            ))
        text = COMPOSE.read_text()
        passed = set(re.findall(r"(?m)^\s+-\s+([A-Z][A-Z0-9_]*)\s*$", text))
        self.assertTrue(read, "found no environment variables in the code")
        self.assertEqual(
            set(), read - passed,
            "docker-compose.yml must pass each variable the app reads, by bare name",
        )
        self.assertNotRegex(text, r"(?m)^\s+env_file:", "pass variables by name instead")


SHIM = textwrap.dedent("""\
    #!/bin/sh
    # Stand-in for docker: answers `info`, records the build context, then fails
    # the build so the script stops right after it has planted its files.
    case "$1" in
        info) exit 0 ;;
        build)
            for last; do :; done
            find "$last" | sort > "$SHIM_LISTING"
            find "$last" -type l | sort > "$SHIM_LINKS"
            exit 1 ;;
    esac
    exit 0
""")


@unittest.skipUnless(
    IN_CHECKOUT and all(shutil.which(t) for t in ("git", "rsync", "bash")),
    "needs a git checkout with git, rsync and bash",
)
class CheckScriptContextTests(unittest.TestCase):
    """Run scripts/check_docker_context.sh against a throwaway repository.

    A fake ``docker`` records the context the script assembles, so these cover
    the script's own file handling without a Docker daemon.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.repo, self.outside, self.bin = base / "repo", base / "outside", base / "bin"
        for directory in (self.repo / "scripts", self.outside, self.bin):
            directory.mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "check_docker_context.sh", self.repo / "scripts")
        (self.repo / "Dockerfile").write_text("FROM scratch\nCOPY . .\n")
        (self.repo / ".gitignore").write_text("local_settings.py\n.venv/\n")
        self.write("main.py", "")
        self.write("requirements.txt", "")
        self.write("src/piano_learning/app.py", "")
        shim = self.bin / "docker"
        shim.write_text(SHIM)
        shim.chmod(0o755)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            SHIM_LISTING=str(base / "listing"), SHIM_LINKS=str(base / "links"),
        )
        self.base = base

    def write(self, relative, text):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run_check(self):
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True, env=self.env)
        subprocess.run(["git", "add", "-A"], cwd=self.repo, check=True, env=self.env)
        result = subprocess.run(
            ["bash", "scripts/check_docker_context.sh"], cwd=self.repo, env=self.env,
            capture_output=True, text=True,
        )
        # Exit 3 is the fake build failing, which happens after every file is planted.
        self.assertEqual(3, result.returncode, result.stderr)
        listing = (self.base / "listing").read_text().splitlines()
        links = (self.base / "links").read_text().split()
        return listing, links

    def test_tracked_symlinks_cannot_redirect_planted_files_outside_the_context(self):
        victim = self.outside / "victim.txt"
        victim.write_text("keep me")
        (self.repo / "credentials.json").symlink_to(victim)
        (self.outside / ".env").write_text("keep me too")
        (self.repo / "tests").symlink_to(self.outside, target_is_directory=True)
        _, links = self.run_check()
        self.assertEqual("keep me", victim.read_text())
        self.assertEqual("keep me too", (self.outside / ".env").read_text())
        self.assertEqual({"victim.txt", ".env"}, {p.name for p in self.outside.iterdir()})
        self.assertEqual([], links, "no symlink may remain in the checked context")

    def test_git_ignored_files_under_image_paths_are_part_of_the_checked_context(self):
        # Docker never reads .gitignore, so an ignored file the allowlist admits
        # reaches the image. The check must see it to report it.
        self.write("src/piano_learning/local_settings.py", "")
        self.write(".venv/lib/stray.py", "")
        listing, _ = self.run_check()
        self.assertTrue(
            any(p.endswith("src/piano_learning/local_settings.py") for p in listing),
            "a git-ignored file the allowlist admits must reach the checked context",
        )
        self.assertFalse(
            any(".venv" in p for p in listing),
            "ignored paths outside the image paths stay out of the copy",
        )


class GlobToRegexTests(unittest.TestCase):
    def test_star_stays_within_a_path_segment(self):
        rx = glob_to_regex("scripts/*.sh")
        self.assertTrue(rx.fullmatch("scripts/check.sh"))
        self.assertFalse(rx.fullmatch("scripts/nested/check.sh"))

    def test_double_star_crosses_directories_and_may_match_none(self):
        rx = glob_to_regex("src/**/*.py")
        self.assertTrue(rx.fullmatch("src/a.py"))
        self.assertTrue(rx.fullmatch("src/pkg/sub/a.py"))
        self.assertFalse(rx.fullmatch("src/pkg/a.PY"))

    def test_literal_dots_do_not_act_as_wildcards(self):
        self.assertFalse(glob_to_regex(".env.template").fullmatch("xenvxtemplate"))

    def test_copy_sources_skip_multi_stage_copies(self):
        text = "COPY --from=build /x /y\nCOPY requirements.txt ./\nRUN echo COPY a b\n"
        self.assertEqual([["requirements.txt"]], list(copy_sources(text)))


if __name__ == "__main__":
    unittest.main()
