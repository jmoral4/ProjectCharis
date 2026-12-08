"""Certificate subprocesses must not consume the owner's command pipe."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
OWNER_COMMAND = b'Charis synthetic owner command\n'


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required")
class CertificateStdinTests(unittest.TestCase):
    def digest_in_child(self, explicit_input=None):
        # Give the parent Core-like process a command on stdin. The OpenSSL
        # child must see only its explicitly supplied input, or EOF.
        program = (
            "from charis.certificates import openssl\n"
            "import sys\n"
            "sys.stdout.buffer.write(openssl('dgst', '-sha256', "
            f"input={explicit_input!r}))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", program], cwd=ROOT, input=OWNER_COMMAND,
            capture_output=True, check=True, timeout=15,
        )
        return result.stdout.decode("ascii").split()[-1]

    def test_no_input_does_not_inherit_owner_command(self):
        self.assertEqual(self.digest_in_child(), hashlib.sha256(b"").hexdigest())

    def test_explicit_input_is_preserved(self):
        supplied = b"synthetic certificate subprocess input\n"
        self.assertEqual(self.digest_in_child(supplied), hashlib.sha256(supplied).hexdigest())
