"""Guard the Docker build-context contract without needing Docker.

``scripts/check_docker_context.sh`` is the authoritative check: it builds a real
context. It needs Docker, BuildKit and a base image, so it is not run by the
unit suite. These tests cover the structure that keeps the allowlist meaningful
and run anywhere the suite runs. They skip inside the image, which has neither
``.dockerignore`` nor ``git``.
"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERIGNORE = ROOT / ".dockerignore"
DOCKERFILE = ROOT / "Dockerfile"
COMPOSE = ROOT / "docker-compose.yml"

# Tracked top-level paths kept out of the image on purpose. A new top-level path
# must be allowlisted in .dockerignore or listed here, so the choice is explicit.
INTENTIONALLY_EXCLUDED = frozenset({
    ".claude", ".coveragerc", ".dockerignore", ".github", ".gitignore",
    ".markdownlint.rb", ".pre-commit-config.yaml", ".vscode", ".yamllint.yaml",
    "AGENTS.md", "CLAUDE.md", "Dockerfile", "LICENSE", "README.md",
    "docker-compose.yml", "docs", "pyrightconfig.json", "user",
})

# Private names the allowlist must refuse at the root and inside every directory
# it opens. Upper-case extensions are included because matching is case-sensitive.
PRIVATE_NAMES = (
    ".env", ".env.local", ".envrc", ".netrc", ".DS_Store", "run.log", "notes.txt",
    "secrets.json", "credentials.json", "private.json", "id_rsa", "server.pem",
    "server.key", "private.pdf", "private.PDF", "private.xml", "private.XML",
    "private.musicxml", "private.MUSICXML", "private.mxl", "private.omr",
    "private.mscz", "private.mscx", "private.mid", "private.midi",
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


@unittest.skipUnless(DOCKERIGNORE.is_file(), "needs the repository checkout")
class DockerBuildContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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
        self.assertTrue(sources, "expected a COPY from the build context")
        self.assertLessEqual(sources, ALLOWED_COPY_SOURCES)

    def test_no_dockerfile_specific_ignore_file(self):
        # BuildKit prefers Dockerfile.dockerignore over .dockerignore, which would
        # silently bypass the allowlist.
        self.assertEqual([], sorted(p.name for p in ROOT.glob("*.dockerignore")
                                    if p.name != ".dockerignore"))

    def test_compose_builds_the_repository_root_with_the_checked_dockerfile(self):
        text = COMPOSE.read_text()
        self.assertRegex(text, r"(?m)^\s+context:\s*\.\s*$")
        self.assertRegex(text, r"(?m)^\s+dockerfile:\s*Dockerfile\s*$")

    def test_compose_passes_dotenv_at_run_time_and_it_stays_optional(self):
        # .env is excluded from the image, so Compose must supply it, or settings
        # such as LOG_LEVEL and OPENAI_MODEL are silently ignored in the container.
        text = COMPOSE.read_text()
        self.assertRegex(text, r"(?m)^\s+env_file:\s*$")
        self.assertRegex(text, r"(?m)^\s+-\s+path:\s*\.env\s*$")
        self.assertRegex(text, r"(?m)^\s+required:\s*false\s*$")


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
