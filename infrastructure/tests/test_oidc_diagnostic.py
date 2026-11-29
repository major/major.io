"""Exercise the diagnostic workflow without requesting tokens or calling AWS."""

import base64
import contextlib
import io
import json
import subprocess
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch


WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/verify-aws-trust.yml"


class OidcDiagnosticTests(unittest.TestCase):
    """Check denial outcomes and safe diagnostics."""

    def run_diagnostic(self, reason, event="workflow_dispatch", code="InvalidIdentityToken"):
        """Run the actual workflow script against a synthetic token and CLI result."""
        subject, audience = {
            "workflow_dispatch": ("ref:refs/heads/main", "aws-trust-diagnostic.invalid"),
            "push": ("ref:refs/heads/aws/verify-oidc-denials", "sts.amazonaws.com"),
            "pull_request": ("pull_request", "sts.amazonaws.com"),
        }[event]
        payload = base64.urlsafe_b64encode(json.dumps({
            "sub": f"repo:major/major.io:{subject}", "aud": audience,
        }).encode()).decode()
        stderr = (
            f"aws: [ERROR]: An error occurred ({code}) when calling the "
            f"AssumeRoleWithWebIdentity operation: {reason}"
        ).encode()
        script = WORKFLOW.read_text().split("python3 - <<'PY'\n", 1)[1].rsplit("\n          PY", 1)[0]
        output = io.StringIO()
        with (
            patch.dict("os.environ", {
                "GITHUB_EVENT_NAME": event,
                "AWS_DEPLOY_ROLE_ARN": "synthetic-role",
                "ACTIONS_ID_TOKEN_REQUEST_URL": "https://example.invalid/?request=1",
                "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "synthetic-request-token",
            }, clear=True),
            patch("urllib.request.urlopen", return_value=io.StringIO(
                json.dumps({"value": f"header.{payload}.signature"})
            )),
            patch("tempfile.NamedTemporaryFile") as token_file,
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 254, stderr=stderr)),
            contextlib.redirect_stdout(output),
        ):
            private_file = io.StringIO()
            private_file.name = "/synthetic-token-file"
            token_file.return_value.__enter__.return_value = private_file
            try:
                exec(compile(textwrap.dedent(script), str(WORKFLOW), "exec"), {})
            except SystemExit as exc:
                return False, output.getvalue() + str(exc)
        return True, output.getvalue()

    def test_audience_specific_denial(self):
        """Accept only known audience mismatch messages on dispatch, preserving AccessDenied."""
        for reason in ("Incorrect token audience", "  INVALID   TOKEN AUDIENCE.  ",
                       "Unacceptable token audience!", "Wrong client ID"):
            with self.subTest(reason=reason):
                passed, output = self.run_diagnostic(reason)
                self.assertTrue(passed, output)
        for event in ("push", "pull_request", "workflow_dispatch"):
            with self.subTest(event=event):
                passed, output = self.run_diagnostic("opaque", event, "AccessDenied")
                self.assertTrue(passed, output)
                if event != "workflow_dispatch":
                    passed, output = self.run_diagnostic("Incorrect token audience", event)
                    self.assertFalse(passed, output)

    def test_other_invalid_token_rejected(self):
        """Fail closed and distinguish known non-audience errors from unknown reasons."""
        for reason, category in (
            ("Token is expired", "expired token"),
            ("Invalid JWT", "malformed JWT"),
            ("No OpenIDConnect provider found in your account for https://example.invalid", "missing provider"),
            ("Couldn't retrieve verification key from your identity provider", "key retrieval"),
            ("Token has an audience but validation failed", "unknown"),
            ("Incorrect token audience is not the problem", "unknown"),
        ):
            with self.subTest(reason=reason):
                passed, output = self.run_diagnostic(reason)
                self.assertFalse(passed, output)
                self.assertIn(f"reason: {category}", output)

    def test_diagnostic_never_echoes_sensitive_values(self):
        """Return bounded vocabulary without URLs, identifiers, tokens, or labeled values."""
        sensitive = (
            "https://audience.invalid/path?token=secret",
            "arn:aws:iam::123456789012:role/provider",
            "invalid.token.audience",
            "value=signature",
            "client_id: expired",
        )
        passed, output = self.run_diagnostic(" ".join((*sensitive, "validation " * 30)))
        self.assertFalse(passed, output)
        self.assertIn("reason: unknown", output)
        words = output.split("vocabulary: ", 1)[1].rstrip(")").split()
        self.assertTrue(words)
        self.assertLessEqual(len(words), 20)
        self.assertEqual(set(words), {"validation"})
        for value in sensitive:
            self.assertNotIn(value, output)
