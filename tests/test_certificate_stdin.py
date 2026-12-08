"""Certificate subprocesses must not consume the owner's command pipe."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from charis.errors import StoreError
from charis import openssl_tool


ROOT = Path(__file__).resolve().parents[1]
OWNER_COMMAND = b'Charis synthetic owner command\n'


class CertificateStdinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            openssl_tool.openssl_executable()
        except StoreError as error:
            raise unittest.SkipTest(str(error)) from None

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


@unittest.skipUnless(sys.platform == "darwin", "macOS system certificate tool")
class MacCertificateToolTests(unittest.TestCase):
    def test_path_substitute_never_receives_certificate_input(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "openssl"
            marker = Path(directory) / "launched"
            fake.write_text('#!/bin/sh\n: > "${0%/*}/launched"\n')
            fake.chmod(0o700)
            subprocess.run([str(fake)], check=True, timeout=5)
            self.assertTrue(marker.is_file())
            marker.unlink()
            with patch.dict(os.environ, {"PATH": directory, "CHARIS_OPENSSL": str(fake)}):
                self.assertEqual(openssl_tool.openssl_executable(), "/usr/bin/openssl")
                digest = openssl_tool.openssl("dgst", "-sha256", input=OWNER_COMMAND)
                self.assertFalse(marker.exists())
                self.assertEqual(digest.decode().split()[-1], hashlib.sha256(OWNER_COMMAND).hexdigest())


@unittest.skipUnless(os.name == "nt", "Windows executable resolution")
class WindowsCertificateToolTests(unittest.TestCase):
    def test_bad_owner_choice_never_searches_or_launches(self):
        with patch.object(openssl_tool, "_windows_defaults") as defaults, \
                patch.object(openssl_tool.shutil, "which") as search, \
                patch.object(openssl_tool.subprocess, "run") as launch:
            for value in ("", "openssl.exe", r"C:openssl.exe", r"\bin\openssl.exe",
                          r"\\server\share\openssl.exe", r"\\?\C:\tools\openssl.exe",
                          r"C:\tools\..\bin\openssl.exe", r"C:\tools\openssl.cmd"):
                with self.subTest(value=value), patch.object(os, "environ", {"CHARIS_OPENSSL": value}), \
                        self.assertRaisesRegex(StoreError, "CHARIS_OPENSSL"):
                    openssl_tool.openssl("version")
            defaults.assert_not_called()
            search.assert_not_called()
            launch.assert_not_called()

    def test_default_must_have_one_verified_install_and_is_used_directly(self):
        paths = (Path(r"C:\Program Files\Git\usr\bin\openssl.exe"),
                 Path(r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe"))
        # Restoring os.environ via clear/update can silently unset empty
        # values in the Windows process environment inherited by later tests.
        with patch.object(os, "environ", {"PATH": "."}), patch.object(openssl_tool.shutil, "which") as search, \
                patch.object(openssl_tool, "_windows_executable", side_effect=lambda path: path), \
                patch.object(openssl_tool, "_windows_defaults") as defaults, \
                patch.object(openssl_tool.subprocess, "run") as launch:
            for choices in ((), paths):
                defaults.return_value = choices
                with self.assertRaisesRegex(StoreError, "No unique"):
                    openssl_tool.openssl("version")
            launch.assert_not_called()
            defaults.return_value = paths[:1]
            openssl_tool.openssl("version")
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0], [str(paths[0]), "version"])
            self.assertEqual(launch.call_args.kwargs["cwd"], str(paths[0].parent))
            self.assertEqual(launch.call_args.kwargs["env"]["PATH"], str(paths[0].parent))
            search.assert_not_called()
