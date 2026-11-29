"""Offline checks for the AWS release workflow, its s3deploy config, and the deploy helper."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER = REPO_ROOT / "scripts" / "deploy-aws.sh"
CONFIG_PATH = REPO_ROOT / ".s3deploy.aws.yml"
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "deploy-aws.yml"
PR_WORKFLOW_PATH = WORKFLOW_PATH.with_name("pr_build.yml")

BUCKET = "example-content-bucket"
DISTRIBUTION = "E1234567890ABC"
INVALIDATION_ID = "I2EXAMPLEINVALIDATION"
REQUIRED_FILES = ("index.html", "404.html", "sitemap.xml", "index.xml", "feed/index.xml")
MIN_FILES = 1000
CSS_CACHE = "public, max-age=300, s-maxage=3600"
IMMUTABLE_CACHE = "public, max-age=31536000, immutable"
DAY_CACHE = "public, max-age=86400"
SHORT_CACHE = "public, max-age=300"
HEX64 = "fbae904f66fbbfd9e7b92f97cd20c093a650acca8a4d3de216a7af3589f7bea6"
FINGERPRINT = f"css/bundle-all.min.{HEX64}.css"
MAX_DELETE = 256
UPLOAD_ARTIFACT = "cf430e030ddbb5b0abf93d22962f4752f3646cd9"
DOWNLOAD_ARTIFACT = "9000827ccba6bdab643e8b6fd33ac0654aef8333"
S3DEPLOY_SHA256 = "66ea2e9fe04b28784899c9d76c3813ffcd39ae602cc3933b205daa23a553f6dc"


def build_tree(root: Path, files: int = MIN_FILES, missing: str | None = None, empty: str | None = None) -> Path:
    """Create a public/ tree with exactly ``files`` eligible regular files."""
    public = root / "public"
    (public / "extra").mkdir(parents=True)
    (public / "feed").mkdir(parents=True, exist_ok=True)
    created = 0
    for name in REQUIRED_FILES:
        if name == missing:
            continue
        path = public / name
        path.write_text("" if name == empty else "<html></html>")
        created += 1
    for index in range(files - created):
        (public / "extra" / f"page-{index}.html").write_text("<html></html>")
    return public


def add_hidden_junk(public: Path) -> None:
    """Add hidden files and directories that s3deploy must not upload or count."""
    (public / ".well-known").mkdir()
    (public / ".well-known" / "webfinger").write_text("webfinger")
    (public / ".git").mkdir()
    (public / ".git" / "config").write_text("[core]")
    (public / ".DS_Store").write_text("junk")
    (public / "extra" / ".hidden.html").write_text("hidden")
    (public / "extra" / ".page.html.swp").write_text("swap")
    (public / "extra" / "..secret").write_text("hidden")
    (public / "..private").mkdir()
    (public / "..private" / "page.html").write_text("hidden")


class HelperTestCase(unittest.TestCase):
    """Shared fixtures: a valid public/ tree and fake s3deploy and aws binaries."""

    @classmethod
    def setUpClass(cls):
        """Build one release tree that meets every guard."""
        cls.class_tmp = Path(tempfile.mkdtemp(prefix="wp08-tree-"))
        cls.valid_public = build_tree(cls.class_tmp)
        add_hidden_junk(cls.valid_public)

    @classmethod
    def tearDownClass(cls):
        """Remove the shared release tree."""
        shutil.rmtree(cls.class_tmp, ignore_errors=True)

    def setUp(self):
        """Create an isolated repository root, log, fake CLI directory, and environment."""
        self.tmp = Path(tempfile.mkdtemp(prefix="wp08-run-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = self.tmp / "repo"
        self.root.mkdir()
        shutil.copy2(CONFIG_PATH, self.root / CONFIG_PATH.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"
        self.log.touch()
        self.count = self.tmp / "calls.count"
        self.env = {
            "PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "HOME": str(self.tmp),
            "LC_ALL": "C",
            "FAKE_CLI_LOG": str(self.log),
            "FAKE_CLI_COUNT": str(self.count),
            "S3DEPLOY_BIN": str(self.bin / "s3deploy"),
            "AWS_CONTENT_BUCKET": BUCKET,
            "AWS_REGION": "us-east-1",
            "AWS_CLOUDFRONT_DISTRIBUTION_ID": DISTRIBUTION,
        }

    def tree(self) -> Path:
        """Copy the shared release tree into this test's repository root."""
        public = self.root / "public"
        shutil.copytree(self.valid_public, public)
        return public

    def fake(self, name: str, body: str) -> None:
        """Install an executable stand-in that records its arguments."""
        script = self.bin / name
        script.write_text(
            "#!/usr/bin/env bash\n"
            f"printf '{name} %s\\n' \"$*\" >> \"$FAKE_CLI_LOG\"\n"
            f"{body}\n"
        )
        script.chmod(0o755)

    def run_helper(self, *args: str, env: dict[str, str] | None = None):
        """Run the deploy helper from the temporary repository root."""
        run_env = {**self.env, **(env or {})}
        return subprocess.run(
            [str(HELPER), *args],
            cwd=self.root,
            env=run_env,
            capture_output=True,
            text=True,
            check=False,
        )

    def calls(self, tool: str) -> list[str]:
        """Return the recorded argument lines for one fake tool."""
        return [line for line in self.log.read_text().splitlines() if line.startswith(f"{tool} ")]


class GuardTests(HelperTestCase):
    """Reject bad modes, region, variables, and unsafe builds before any CLI call."""

    def assert_rejected(self, result, message: str) -> None:
        """A guard failure is non-zero, explains itself, and never runs a CLI."""
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr.lower())
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_parameter_guards_fail_closed(self):
        """Bad options and variables fail before s3deploy or aws runs."""
        self.tree()
        self.fake("s3deploy", 'echo "should not run" >&2\nexit 9')
        self.fake("aws", 'echo "should not run" >&2\nexit 9')
        cases = {
            "unknown mode": (["--mode", "publish"], {}, "unsupported mode"),
            "missing mode value": (["--mode"], {}, "needs a value"),
            "removed source flag": (["--source", "public"], {}, "unknown argument"),
            "missing bucket": ([], {"AWS_CONTENT_BUCKET": ""}, "aws_content_bucket"),
            "wrong region": ([], {"AWS_REGION": "us-west-2"}, "us-east-1"),
            "missing region": ([], {"AWS_REGION": ""}, "us-east-1"),
            "live without distribution": (
                ["--mode", "live"],
                {"AWS_CLOUDFRONT_DISTRIBUTION_ID": ""},
                "aws_cloudfront_distribution_id",
            ),
        }
        for label, (args, env, message) in cases.items():
            with self.subTest(label):
                self.log.write_text("")
                self.assert_rejected(self.run_helper(*args, env=env), message)

    def test_validate_checks_prepack_tree_without_aws(self):
        """Only a safe, complete tree passes prepack validation without AWS settings."""
        public = self.tree()
        outside = self.tmp / "outside.html"
        outside.write_text("not part of the release")
        self.fake("s3deploy", "exit 9")
        self.fake("aws", "exit 9")
        for key in ("AWS_REGION", "AWS_CONTENT_BUCKET", "AWS_CLOUDFRONT_DISTRIBUTION_ID"):
            del self.env[key]

        link = public / "extra" / "link.html"
        link.symlink_to(outside)
        self.assert_rejected(self.run_helper("--mode", "validate"), "symlink")

        link.unlink()
        sentinel = public / "404.html"
        sentinel.write_text("")
        self.assert_rejected(self.run_helper("--mode", "validate"), "404.html")

        sentinel.write_text("<html></html>")
        page = public / "extra" / "page-0.html"
        page.unlink()
        self.assert_rejected(self.run_helper("--mode", "validate"), "expected at least")

        page.write_text("<html></html>")
        result = self.run_helper("--mode", "validate")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "")

    def test_failed_find_does_not_trust_partial_enumeration(self):
        """Even enough eligible paths cannot make a failed walk safe."""
        public = self.tree()
        (public / "omitted.html").write_text("<html></html>")
        self.fake("find", '/usr/bin/find public -mindepth 1 ! -name omitted.html -print0\nexit 1')
        self.fake("s3deploy", 'echo "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)"')
        self.fake("aws", "exit 9")

        for args in ((), ("--mode", "validate")):
            with self.subTest(args=args):
                self.log.write_text("")
                result = self.run_helper(*args)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("enumerate", result.stderr)
                self.assertEqual(self.calls("s3deploy"), [])
                self.assertEqual(self.calls("aws"), [])

    def test_tree_guards_fail_closed(self):
        """Missing, empty, padded, symlinked, special, or short trees fail before any CLI."""
        self.fake("s3deploy", 'echo "should not run" >&2\nexit 9')
        self.fake("aws", 'echo "should not run" >&2\nexit 9')

        cases = {
            "missing source": "source directory",
            "too few files": "expected at least",
        }
        for name in REQUIRED_FILES:
            cases[f"missing {name}"] = name
        cases["empty 404.html"] = "404.html"
        cases["padded sentinel"] = "404.html"

        for label, message in cases.items():
            with self.subTest(label):
                self.log.write_text("")
                shutil.rmtree(self.root / "public", ignore_errors=True)
                if label == "missing source":
                    pass  # no public directory at all
                elif label == "too few files":
                    build_tree(self.root, MIN_FILES - 1)
                elif label == "padded sentinel":
                    public = build_tree(self.root, missing="404.html")
                    (public / "404.html ").write_text("<html></html>")
                elif label == "empty 404.html":
                    build_tree(self.root, empty="404.html")
                else:
                    build_tree(self.root, missing=label.removeprefix("missing "))
                self.assert_rejected(self.run_helper(), message)

    def test_symlinks_and_special_files_fail_closed(self):
        """A symlinked root, symlinked sentinel, real symlink, or FIFO is rejected."""
        self.fake("s3deploy", 'echo "should not run" >&2\nexit 9')
        self.fake("aws", 'echo "should not run" >&2\nexit 9')
        cases = {
            "symlinked root": ("root", "symlink"),
            "symlinked sentinel": ("sentinel", "symlink"),
            "symlink in tree": ("tree", "symlink"),
            "special file": ("fifo", "special file"),
        }
        for label, (kind, message) in cases.items():
            with self.subTest(label):
                target = self.root / "public"
                if target.is_symlink():
                    target.unlink()
                else:
                    shutil.rmtree(target, ignore_errors=True)
                if kind == "root":
                    actual = self.tmp / "actual-public"
                    shutil.copytree(self.valid_public, actual)
                    (self.root / "public").symlink_to(actual)
                else:
                    public = self.tree()
                    if kind == "sentinel":
                        (public / "sitemap.xml").unlink()
                        (public / "sitemap.xml").symlink_to(public / "index.xml")
                    elif kind == "tree":
                        (public / "extra" / "link.html").symlink_to(public / "index.html")
                    else:
                        os.mkfifo(public / "extra" / "pipe")
                self.log.write_text("")
                self.assert_rejected(self.run_helper(), message)


class PreviewTests(HelperTestCase):
    """Preview mode reports changes with -try and never writes remotely."""

    def test_preview_is_the_default_and_passes_try(self):
        """Preview runs one -try deploy over exactly the eligible files and no invalidation."""
        self.tree()
        self.fake("s3deploy", 'echo "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)"')
        self.fake("aws", f'echo "{INVALIDATION_ID}"')
        for args in ((), ("--mode", "preview")):
            with self.subTest(args=args):
                self.log.write_text("")
                result = self.run_helper(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Preview: 1000 files", result.stdout)
                deploys = self.calls("s3deploy")
                self.assertEqual(len(deploys), 1, deploys)
                for token in ("-try", "-v", "-config .s3deploy.aws.yml", f"-bucket {BUCKET}",
                              "-region us-east-1", "-source public"):
                    self.assertIn(token, deploys[0])
                self.assertNotIn("-force", deploys[0])
                self.assertNotIn("-distribution-id", deploys[0])
                self.assertEqual(self.calls("aws"), [])


class LiveTests(HelperTestCase):
    """Live mode preflights, uploads, proves nothing is pending, then invalidates once."""

    def fake_staged(self, preflight: str, postflight: str) -> None:
        """Emit a distinct summary for the first -try and the later verification -try."""
        self.fake(
            "s3deploy",
            'count=0; [[ -f "$FAKE_CLI_COUNT" ]] && count=$(cat "$FAKE_CLI_COUNT")\n'
            'count=$((count + 1)); echo "$count" > "$FAKE_CLI_COUNT"\n'
            'if [[ "$*" == *" -try"* ]]; then\n'
            '  if (( count == 1 )); then\n'
            f'    echo "{preflight}"\n'
            "  else\n"
            f'    echo "{postflight}"\n'
            "  fi\n"
            "else\n"
            '  echo "Deleted 0 of 0, uploaded 1000, skipped 0 (100% changed)"\n'
            "fi",
        )

    def test_live_preflights_uploads_verifies_then_invalidates_once(self):
        """A clean live run uses three s3deploy passes and one /* invalidation."""
        self.tree()
        self.fake_staged(
            "Deleted 0 of 0, uploaded 1000, skipped 0 (100% changed)",
            "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)",
        )
        self.fake("aws", f'echo "{INVALIDATION_ID}"')
        env = {"AWS_ACCESS_KEY_ID": "AKIAFAKEVALUE", "AWS_SECRET_ACCESS_KEY": "fake-secret-value"}
        result = self.run_helper("--mode", "live", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        deploys = self.calls("s3deploy")
        self.assertEqual(len(deploys), 3, deploys)
        self.assertIn("-try", deploys[0])
        self.assertNotIn("-try", deploys[1])
        self.assertIn("-try", deploys[2])
        invalidations = self.calls("aws")
        self.assertEqual(len(invalidations), 1, invalidations)
        self.assertIn("cloudfront create-invalidation", invalidations[0])
        self.assertIn(f"--distribution-id {DISTRIBUTION}", invalidations[0])
        self.assertIn("--paths /*", invalidations[0])
        self.assertEqual(invalidations[0].count("--paths"), 1)
        self.assertIn(INVALIDATION_ID, result.stdout)
        combined = result.stdout + result.stderr
        self.assertNotIn("AKIAFAKEVALUE", combined)
        self.assertNotIn("fake-secret-value", combined)

    def test_preflight_rejects_deletes_above_the_cap_before_writing(self):
        """257 pending deletes stop before upload; exactly 256 is allowed."""
        cases = {
            "at the cap": ("Deleted 256 of 256, uploaded 1000, skipped 0 (100% changed)", 0),
            "above the cap": ("Deleted 256 of 257, uploaded 1000, skipped 0 (100% changed)", 1),
        }
        for label, (summary, expected_deploys) in cases.items():
            with self.subTest(label):
                self.log.write_text("")
                self.count.unlink(missing_ok=True)
                shutil.rmtree(self.root / "public", ignore_errors=True)
                self.tree()
                self.fake_staged(summary, "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)")
                self.fake("aws", f'echo "{INVALIDATION_ID}"')
                result = self.run_helper("--mode", "live")
                deploys = self.calls("s3deploy")
                if expected_deploys == 1:
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("cap", result.stderr.lower())
                    self.assertEqual(len(deploys), 1, deploys)
                    self.assertEqual(self.calls("aws"), [])
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(len(deploys), 3, deploys)


class LiveFailureTests(HelperTestCase):
    """Any upload or verification problem blocks the invalidation."""

    def fake_staged(self, postflight_body: str, preflight: str = "Deleted 0 of 0, uploaded 1000, skipped 0 (100% changed)") -> None:
        """Emit a valid preflight, then the supplied postflight output."""
        self.fake(
            "s3deploy",
            'count=0; [[ -f "$FAKE_CLI_COUNT" ]] && count=$(cat "$FAKE_CLI_COUNT")\n'
            'count=$((count + 1)); echo "$count" > "$FAKE_CLI_COUNT"\n'
            f'if (( count == 1 )); then echo "{preflight}"; exit 0; fi\n'
            'if [[ "$*" == *" -try"* ]]; then\n'
            f"  {postflight_body}\n"
            "else\n"
            '  echo "Deleted 0 of 0, uploaded 1000, skipped 0 (100% changed)"\n'
            "fi",
        )

    def test_upload_verification_and_invalidation_failures_fail_closed(self):
        """Malformed, partial, multiple, pending, and failed results stay visible and block."""
        cases = {
            "unreadable summary": ('echo "listing objects"', "summary"),
            "partial summary": ('echo "Deleted 0 of 0, uploaded 0, skipped"', "summary"),
            "multiple summaries": (
                'echo "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)"\n'
                '  echo "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)"',
                "exactly one",
            ),
            "padded numbers": ('echo "Deleted 00 of 00, uploaded 0, skipped 1000 (0% changed)"', "summary"),
            "output after summary": (
                'echo "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)"\n  echo "done"',
                "final",
            ),
            "pending upload": ('echo "Deleted 0 of 0, uploaded 2, skipped 998 (0% changed)"', "pending changes"),
            "pending delete": ('echo "Deleted 1 of 1, uploaded 0, skipped 1000 (0% changed)"', "pending changes"),
            "short skip count": ('echo "Deleted 0 of 0, uploaded 0, skipped 999 (0% changed)"', "1000"),
        }
        for label, (body, message) in cases.items():
            with self.subTest(label):
                self.log.write_text("")
                self.count.unlink(missing_ok=True)
                shutil.rmtree(self.root / "public", ignore_errors=True)
                self.tree()
                self.fake_staged(body)
                self.fake("aws", f'echo "{INVALIDATION_ID}"')
                result = self.run_helper("--mode", "live")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stderr.lower())
                self.assertNotIn(INVALIDATION_ID, result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.calls("aws"), [])

    def test_upload_and_invalidation_failures_fail_closed(self):
        """Failed uploads stop before invalidation and failed or empty invalidations are visible."""
        cases = {
            "upload fails": (
                'if [[ "$*" != *" -try"* ]]; then\n'
                '  echo "upload denied" >&2\n'
                "  exit 1\n"
                "fi\n"
                'echo "Deleted 0 of 0, uploaded 1000, skipped 0 (100% changed)"',
                "not invalidating",
                None,
            ),
            "invalidation fails": (
                None,
                "not invalidated",
                'echo "AccessDenied: not authorized" >&2\nexit 255',
            ),
            "empty invalidation id": (None, "no id", "exit 0"),
            "none invalidation id": (None, "no id", 'echo "None"'),
        }
        for label, (deploy_body, message, aws_body) in cases.items():
            with self.subTest(label):
                self.log.write_text("")
                self.count.unlink(missing_ok=True)
                shutil.rmtree(self.root / "public", ignore_errors=True)
                self.tree()
                (self.bin / "s3deploy").unlink(missing_ok=True)
                (self.bin / "aws").unlink(missing_ok=True)
                if deploy_body:
                    self.fake("s3deploy", deploy_body)
                else:
                    self.fake_staged('echo "Deleted 0 of 0, uploaded 0, skipped 1000 (0% changed)"')
                self.fake("aws", aws_body or f'echo "{INVALIDATION_ID}"')
                result = self.run_helper("--mode", "live")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stderr.lower())
                self.assertNotIn(INVALIDATION_ID, result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                if label == "upload fails":
                    self.assertEqual(self.calls("aws"), [])


class ConfigTests(unittest.TestCase):
    """Check upload safety settings and first-match cache rules."""

    def test_config_pins_upload_safety_and_route_caching(self):
        """The AWS config keeps gzip off, caps deletes, and classifies real paths."""
        config = yaml.safe_load(CONFIG_PATH.read_text())
        self.assertEqual(config["source"], "public/")
        self.assertEqual(config["region"], "us-east-1")
        self.assertEqual(config["acl"], "bucket-owner-full-control")
        self.assertEqual(config["max-delete"], MAX_DELETE)
        self.assertNotIn("gzip", config)
        routes = config["routes"]
        self.assertTrue(routes)
        for route in routes:
            self.assertFalse(route.get("gzip", False), route)
            self.assertIn("Cache-Control", route["headers"])

        # 🕶️ Hidden directories and files are excluded, but the source root
        # (".") and normal paths never match. Dir and file regexes are separate.
        dirs_re = config["skip-local-dirs"]
        files_re = config["skip-local-files"]
        self.assertIsNone(re.search(dirs_re, "."), dirs_re)
        for hidden_dir in ("/.git", "/.well-known", "/posts/.hidden", "/.git/config", "/..private"):
            with self.subTest(hidden_dir=hidden_dir):
                self.assertIsNotNone(re.search(dirs_re, hidden_dir), dirs_re)
        for visible_dir in ("/", "/css", "/posts/2026"):
            with self.subTest(visible_dir=visible_dir):
                self.assertIsNone(re.search(dirs_re, visible_dir), dirs_re)
        for hidden_file in ("/.env", "/extra/.env", "/extra/.hidden.html", "/.DS_Store", "/extra/..secret"):
            with self.subTest(hidden_file=hidden_file):
                self.assertIsNotNone(re.search(files_re, hidden_file), files_re)
        for visible_file in ("/index.html", "/css/site.css", "/extra/page-1.html"):
            with self.subTest(visible_file=visible_file):
                self.assertIsNone(re.search(files_re, visible_file), files_re)

        immutable = [route for route in routes if route["headers"]["Cache-Control"] == IMMUTABLE_CACHE]
        self.assertEqual(
            [route["route"] for route in immutable],
            [r"^css/bundle-all\.min\.[0-9a-f]{64}\.css$"],
        )

        def cache_for(path: str):
            """Return the cache rule of the first matching route, as s3deploy does."""
            return next(route["headers"]["Cache-Control"] for route in routes if re.search(route["route"], path))

        cases = {
            "index.html": CSS_CACHE,
            "404.html": CSS_CACHE,
            "posts/2026/example-slug/index.html": CSS_CACHE,
            "index.xml": SHORT_CACHE,
            "feed/index.xml": SHORT_CACHE,
            "sitemap.xml": SHORT_CACHE,
            "robots.txt": SHORT_CACHE,
            FINGERPRINT: IMMUTABLE_CACHE,
            "css/bundle-all.min." + "a" * 63 + ".css": DAY_CACHE,
            "css/bundle-all.min." + "a" * 65 + ".css": DAY_CACHE,
            "css/bundle-all.min." + "A" * 64 + ".css": DAY_CACHE,
            "css/bundle-all.min." + HEX64 + ".css.map": SHORT_CACHE,
            "css/other.min." + HEX64 + ".css": DAY_CACHE,
            "js/bundle-all.min." + HEX64 + ".css": DAY_CACHE,
            "css/bundle-all.min." + HEX64 + ".js": DAY_CACHE,
            "bundle.min.js": DAY_CACHE,
            "images/photo.jpg": DAY_CACHE,
            "fonts/example.woff2": DAY_CACHE,
            ".well-known/webfinger": SHORT_CACHE,
        }
        for path, expected in cases.items():
            with self.subTest(path):
                self.assertEqual(cache_for(path), expected)


class WorkflowTests(unittest.TestCase):
    """Check the manual, main-only, preview-only release contract."""

    def test_unprivileged_pr_checks(self):
        """PRs run Hugo and offline checks without AWS credentials or write scopes."""
        text = PR_WORKFLOW_PATH.read_text(encoding="utf-8")
        workflow = yaml.safe_load(text)
        self.assertEqual(workflow.get("on", workflow.get(True)), {"pull_request": {"branches": ["main"]}})
        self.assertNotIn("secrets.", text)
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        jobs = workflow["jobs"]
        for name, job in jobs.items():
            with self.subTest(job=name):
                self.assertEqual(job.get("permissions", workflow["permissions"]), {"contents": "read"})
                self.assertNotIn("environment", job)
                for step in job["steps"]:
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"^actions/(checkout|setup-go)@[0-9a-f]{40}$")

        commands = "\n".join(step.get("run", "") for step in jobs["build"]["steps"])
        self.assertIn("./hugo --gc --minify", commands)
        checks = jobs.get("infrastructure")
        self.assertIsNotNone(checks, "PRs must run infrastructure checks")
        self.assertNotIn("if", checks)
        self.assertNotIn("needs", checks)
        commands = "\n".join(step.get("run", "") for step in checks["steps"])
        self.assertIn("infrastructure/requirements-dev.txt", commands)
        self.assertIn("cfn-lint -r us-east-1 -t infrastructure/template.yaml", commands)
        self.assertIn("python -m unittest discover -s infrastructure/tests -v", commands)
        self.assertRegex(commands, r"go install github\.com/rhysd/actionlint/cmd/actionlint@v\d+\.\d+\.\d+")
        self.assertRegex(commands, r"(?m)^\s*actionlint\s*$")

    def test_workflow_validates_before_packaging_and_deploys_after_download(self):
        """Validate the original tree before packaging can dereference symlinks."""
        jobs = yaml.safe_load(WORKFLOW_PATH.read_text())["jobs"]
        build_steps = jobs["build"]["steps"]
        build_names = [step["name"] for step in build_steps]
        upload_index = build_names.index("Upload site artifact")
        self.assertEqual(build_steps[upload_index - 1].get("run"), "scripts/deploy-aws.sh --mode validate")
        self.assertLess(build_names.index("Fix RSS feed"), upload_index - 1)

        deploy_names = [step["name"] for step in jobs["deploy"]["steps"]]
        self.assertLess(deploy_names.index("Download site artifact"), deploy_names.index("Deploy site"))

    def test_workflow_triggers(self):
        """Publish on main pushes and the Pages schedule, and keep manual preview as default."""
        workflow = yaml.safe_load(WORKFLOW_PATH.read_text())
        triggers = workflow.get("on", workflow.get(True))
        self.assertEqual(set(triggers), {"push", "schedule", "workflow_dispatch"})
        self.assertEqual(triggers["push"], {"branches": ["main"]})
        pages = yaml.safe_load(WORKFLOW_PATH.with_name("github_pages.yml").read_text())
        self.assertEqual(triggers["schedule"], pages.get("on", pages.get(True))["schedule"])
        self.assertEqual(
            triggers["workflow_dispatch"],
            {"inputs": {"mode": {
                "description": "Deployment mode",
                "required": True,
                "type": "choice",
                "default": "preview",
                "options": ["preview", "live"],
            }}},
        )

    def test_workflow_is_main_only_and_uses_validated_mode(self):
        """Route credentials and deployment through the same validated mode."""
        text = WORKFLOW_PATH.read_text()
        workflow = yaml.safe_load(text)
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(workflow["concurrency"]["group"], "aws-production")
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        self.assertEqual(workflow["env"]["S3DEPLOY_VERSION"], "2.16.0")
        self.assertEqual(workflow["env"]["S3DEPLOY_SHA256"], S3DEPLOY_SHA256)

        # 🧱 Building runs without OIDC. Only the deploy job that consumes the
        # uploaded site as data can mint a short-lived token.
        jobs = workflow["jobs"]
        self.assertEqual(set(jobs), {"build", "deploy"})
        build = jobs["build"]
        deploy = jobs["deploy"]
        self.assertEqual(build["permissions"], {"contents": "read"})
        self.assertEqual(deploy["permissions"], {"contents": "read", "id-token": "write"})
        self.assertEqual(deploy["needs"], "build")
        for name, job in (("build", build), ("deploy", deploy)):
            with self.subTest(job=name):
                self.assertIn("github.repository == 'major/major.io'", job["if"])
                self.assertIn("refs/heads/main", job["if"])

        build_steps = {step["name"]: step for step in build["steps"]}
        deploy_steps = {step["name"]: step for step in deploy["steps"]}
        for name, step in {**build_steps, **deploy_steps}.items():
            uses = step.get("uses")
            if uses:
                with self.subTest(step=name):
                    self.assertRegex(uses, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")

        upload = build_steps["Upload site artifact"]
        self.assertEqual(upload["uses"], f"actions/upload-artifact@{UPLOAD_ARTIFACT}")
        self.assertEqual(upload["with"]["name"], "public")
        self.assertEqual(upload["with"]["path"], "public/")
        self.assertIs(upload["with"]["include-hidden-files"], False)
        download = deploy_steps["Download site artifact"]
        self.assertEqual(download["uses"], f"actions/download-artifact@{DOWNLOAD_ARTIFACT}")
        self.assertEqual(download["with"], {"name": "public", "path": "public"})

        # 🚫 No cached executable and no build tooling in the privileged job.
        self.assertFalse([name for name in deploy_steps if "cache" in name.lower()])
        self.assertFalse([step for step in deploy["steps"] if step.get("uses", "").startswith("actions/cache@")])
        self.assertFalse([name for name in deploy_steps if "hugo" in name.lower() or "build" in name.lower()])

        download_s3 = deploy_steps["Download s3deploy"]
        self.assertIn("sha256sum --check --strict", download_s3["run"])
        self.assertIn("$S3DEPLOY_SHA256", download_s3["run"])

        build_step = build_steps["Build with Hugo"]
        self.assertEqual(build_step["env"], {"HUGO_ENVIRONMENT": "production", "HUGO_ENV": "production"})
        self.assertIn("--cleanDestinationDir", build_step["run"])
        self.assertIn('--baseURL "https://major.io/"', build_step["run"])
        self.assertIn("public/feed/index.xml", build_steps["Fix RSS feed"]["run"])

        self.assertNotIn("${{ secrets.", text)
        validate = deploy_steps["Validate deployment mode"]
        self.assertEqual(validate["env"], {
            "DEPLOY_EVENT": "${{ github.event_name }}",
            "DEPLOY_MODE": "${{ inputs.mode }}",
        })
        mode_output = f"steps.{validate['id']}.outputs.mode"
        self.assertNotIn("${{", validate["run"])
        self.assertNotIn("continue-on-error", validate)
        credential_steps = [
            step for step in deploy["steps"]
            if step.get("uses", "").startswith("aws-actions/configure-aws-credentials@")
        ]
        self.assertEqual(len(credential_steps), 2)
        for mode, step in zip(("preview", "live"), credential_steps, strict=True):
            self.assertLess(deploy["steps"].index(validate), deploy["steps"].index(step))
            self.assertEqual(step["if"], f"{mode_output} == '{mode}'")
            credentials = step["with"]
            self.assertEqual(credentials["role-to-assume"], "${{ vars.AWS_DEPLOY_ROLE_ARN }}")
            self.assertEqual(credentials["aws-region"], "us-east-1")
            self.assertNotIn("aws-access-key-id", credentials)
            if mode == "live":
                self.assertNotIn("inline-session-policy", credentials)

        deployment = deploy_steps["Deploy site"]
        self.assertEqual(
            deployment["env"],
            {
                "DEPLOY_MODE": "${{ " + mode_output + " }}",
                "AWS_REGION": "${{ vars.AWS_REGION }}",
                "AWS_CONTENT_BUCKET": "${{ vars.AWS_CONTENT_BUCKET }}",
                "AWS_CLOUDFRONT_DISTRIBUTION_ID": "${{ vars.AWS_CLOUDFRONT_DISTRIBUTION_ID }}",
                "S3DEPLOY_BIN": "${{ runner.temp }}/s3deploy",
            },
        )
        self.assertNotIn("${{", deployment["run"])
        self.assertTrue(os.access(HELPER, os.X_OK))

    def test_workflow_resolves_deployment_mode(self):
        """Execute validation and check that only accepted events emit a mode."""
        steps = yaml.safe_load(WORKFLOW_PATH.read_text())["jobs"]["deploy"]["steps"]
        validate = next(step for step in steps if step["name"] == "Validate deployment mode")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "github-output"
            for event, mode, expected in (
                ("push", None, "live"),
                ("schedule", "", "live"),
                ("push", "preview", "live"),
                ("workflow_dispatch", "preview", "preview"),
                ("workflow_dispatch", "live", "live"),
                ("workflow_dispatch", "LIVE", None),
                ("workflow_dispatch", "wrong", None),
                ("workflow_dispatch", "", None),
                ("workflow_dispatch", None, None),
                ("pull_request", "live", None),
                (None, "live", None),
            ):
                with self.subTest(event=event, mode=mode):
                    output.write_text("")
                    env = {"GITHUB_OUTPUT": str(output)}
                    if event is not None:
                        env["DEPLOY_EVENT"] = event
                    if mode is not None:
                        env["DEPLOY_MODE"] = mode
                    result = subprocess.run(
                        ["bash", "-eo", "pipefail", "-c", validate["run"]],
                        env=env, capture_output=True, text=True, timeout=5,
                    )
                    self.assertEqual(result.returncode == 0, expected is not None, result.stderr)
                    self.assertEqual(output.read_text(), f"mode={expected}\n" if expected else "")

    def test_preview_session_is_read_only(self):
        """Preview can only locate and list the configured content bucket."""
        steps = yaml.safe_load(WORKFLOW_PATH.read_text())["jobs"]["deploy"]["steps"]
        preview = next((step for step in steps if step["name"] == "Configure preview AWS credentials"), None)
        self.assertIsNotNone(preview, "missing preview-specific credentials")
        policy = preview["with"]["inline-session-policy"]
        bucket_arn = "${{ toJSON(format('arn:aws:s3:::{0}', vars.AWS_CONTENT_BUCKET)) }}"
        self.assertIn(bucket_arn, policy)
        self.assertEqual(json.loads(policy.replace(bucket_arn, '"arn:aws:s3:::example-content"')), {
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Action": ["s3:GetBucketLocation", "s3:ListBucket"],
                "Resource": "arn:aws:s3:::example-content",
            }],
        })

    def test_live_deployment_requires_current_main(self):
        """Execute the workflow shell with local doubles; no request reaches GitHub or AWS."""
        steps = yaml.safe_load(WORKFLOW_PATH.read_text())["jobs"]["deploy"]["steps"]
        deploy = next((step for step in steps if step["name"] == "Deploy site"), None)
        self.assertIsNotNone(deploy, "missing mode-aware deployment step")
        sha = "a" * 40
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            helper = root / "scripts/deploy-aws.sh"
            helper.write_text('#!/bin/sh\nprintf "%s\\n" "$*"\n')
            helper.chmod(0o755)
            git = root / "git"
            git.write_text(
                '#!/bin/sh\n'
                '[ "$*" = "ls-remote --exit-code origin refs/heads/main" ] || exit 99\n'
                'printf "checked main\\n" >&2\n'
                'printf "%s" "$REMOTE_REF"\n'
                'exit "$GIT_STATUS"\n'
            )
            git.chmod(0o755)
            for mode, ref, status, expected in (
                ("live", f"{sha}\trefs/heads/main\n", "0", "--mode live\n"),
                ("live", f"{'b' * 40}\trefs/heads/main\n", "0", ""),
                ("live", "", "2", ""),
                ("live", "", "0", ""),
                ("live", f"{sha}\trefs/heads/main\n", "128", ""),
                ("preview", "", "99", "--mode preview\n"),
            ):
                with self.subTest(mode=mode, ref=ref, status=status):
                    result = subprocess.run(
                        ["bash", "-eo", "pipefail", "-c", deploy["run"]],
                        cwd=root, capture_output=True, text=True, timeout=5,
                        env={"PATH": f"{root}:/usr/bin:/bin", "DEPLOY_MODE": mode,
                             "GITHUB_SHA": sha, "REMOTE_REF": ref, "GIT_STATUS": status},
                    )
                    self.assertEqual(result.returncode == 0, bool(expected))
                    self.assertEqual(result.stdout, expected)
                    self.assertEqual("checked main\n" in result.stderr, mode == "live")


if __name__ == "__main__":
    unittest.main()
