from pathlib import Path, PureWindowsPath
import os
import runpy
import unittest
from unittest.mock import patch

observer = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/observe-windows-runtime.py"))


class ObserverTests(unittest.TestCase):
    def test_file_controls_must_reach_targets_and_only_expected_opens_succeed(self):
        check = observer["check_access"]
        controls = [0] * 6
        observed = [5] * 6 + [0, 0]
        check(controls, observed)
        for group in (controls, observed):
            for i, original in enumerate(group):
                for error in (0, 2, 5, 32):
                    if error != original:
                        group[i] = error
                        with self.assertRaises(RuntimeError):
                            check(controls, observed)
                        group[i] = original

    @patch.dict(os.environ, {"CHARIS_OBSERVER_CANARY": "sensitive"})
    def test_environment_report_redacts_unknown_entries_and_marks_leak(self):
        raw = "A=normal\0UNKNOWN_ENTRY=hidden\0CHARIS_OBSERVER_CANARY=sensitive\0\0"
        summary = observer["environment_summary"](raw, {"A": "normal"})
        self.assertTrue(summary["marker_present"])
        self.assertEqual(summary["entries"], 3)
        self.assertTrue(observer["environment_summary"]("OTHER=sensitive\0\0", {})["marker_present"])
        for secret in ("hidden", "UNKNOWN_ENTRY", "normal", "sensitive"):
            self.assertNotIn(secret, str(summary))

    def test_exact_environment_rejects_leaks_and_truncation(self):
        expected = {"A": "1", "B": "2"}
        check = observer["check_environment"]
        check("B=2\0A=1\0\0", expected)
        for block in ("A=1\0B=2\0", "A=1\0A=1\0\0", "A=1\0B=3\0\0",
                      "A=1\0B=2\0CHARIS_OBSERVER_CANARY=unexpected\0\0", "A=1\0\0"):
            with self.subTest(block=block), self.assertRaises(RuntimeError):
                check(block, expected)

    def test_each_job_limit_is_required(self):
        args = [0x260c, 1, 12884901888, 3600000000, 1023]
        check = observer["check_limits"]
        self.assertEqual(check(*args)["active_processes"], 1)
        for i in range(len(args)):
            with self.subTest(index=i), self.assertRaises(RuntimeError):
                check(*args[:i], args[i] ^ 1, *args[i+1:])

    def test_image_origins_and_completeness(self):
        root = PureWindowsPath("C:/runtime")
        system = PureWindowsPath("C:/Windows/System32")
        expected = {"engine.exe", "llama.dll"}
        def check(*paths):
            return observer["check_images"](paths, root, expected, system)
        images = [root / "engine.exe", root / "llama.dll", system / "KERNEL32.DLL"]
        self.assertEqual(check(*images), (True, ["kernel32.dll"]))
        self.assertFalse(check(images[0])[0])
        for path in (system / "llama.dll", root / "extra.dll", root / "llama.dll",
                     system / "alternate" / "extra.dll", root.parent / "engine.exe"):
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                check(*images, path)

    def test_repeated_identity_and_marker_residue_are_rejected(self):
        first = dict(worker=10, engine=11, sid="sid1", profile="profile1", answer="7319")
        second = dict(worker=20, engine=21, sid="sid2", profile="profile2", answer="42")
        observer["check_attempts"]([first, second])
        for field in first:
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                observer["check_attempts"]([first, {**second, field: first[field]}])
        with self.assertRaises(RuntimeError):
            observer["check_attempts"]([first])
