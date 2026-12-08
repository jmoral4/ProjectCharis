import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("CHARIS_GITLEAKS"), "run by the pinned Gitleaks job")
class GitleaksTests(unittest.TestCase):
    def test_scanner_detects_charis_and_stock_rules_without_flagging_fingerprints(self):
        config = Path(__file__).resolve().parents[1] / ".gitleaks.toml"
        digest = hashlib.sha256(b"synthetic scanner test").hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            samples = root / "samples"
            samples.mkdir()
            (samples / "invite.json").write_text(json.dumps({"token": digest}))
            (samples / "providers.json").write_text(json.dumps({"api_key": "x"}))
            (samples / "public.json").write_text(json.dumps({"fingerprint": digest, "api_key": "x"}))
            (samples / "stock.txt").write_text("ghp_" + digest[:36])
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            subprocess.run(["git", "init", "--quiet", "--template=", str(samples)], env=env, check=True)
            subprocess.run(["git", "-C", str(samples), "add", "."], env=env, check=True)
            report = root / "report.json"
            result = subprocess.run([os.environ["CHARIS_GITLEAKS"], "git", "--staged", "--config", str(config),
                "--redact", "--no-banner", "--report-path", str(report), "--exit-code", "23", str(samples)],
                capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual(result.returncode, 23, result.stderr)
            hits = {(row["RuleID"], Path(row["File"]).name) for row in json.loads(report.read_bytes())}
            self.assertIn(("charis-invitation-token", "invite.json"), hits)
            self.assertIn(("charis-provider-api-key", "providers.json"), hits)
            self.assertIn(("github-pat", "stock.txt"), hits)
            self.assertFalse(any(name == "public.json" for _, name in hits))
