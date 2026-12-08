from pathlib import Path, PureWindowsPath
import runpy
import unittest

observer = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/observe-windows-runtime.py"))


class ObserverTests(unittest.TestCase):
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
