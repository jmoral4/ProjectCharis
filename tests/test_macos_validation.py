"""Synthetic validator controls must fail closed even when a probe is malformed."""
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

from charis.macos_containment import policy


class MacValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(sys, "path", sys.path.copy()):
            cls.validator = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                              "scripts/validate-macos-containment.py"))

    @unittest.skipIf(sys.platform == "win32", "POSIX symlink chain")
    def test_dyld_aliases_only_grant_metadata_for_the_selected_cpu_library(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            engine = root / "engine"
            engine.touch()
            for stem in ("libggml", "libggml-base", "libggml-cpu"):
                (root / (stem + ".dylib")).touch()
            target = root / "libllama.1.1.1.dylib"
            alias = root / "libllama.1.dylib"
            linker = root / "libllama.dylib"
            target.touch()
            alias.symlink_to(target.name)
            linker.symlink_to(alias.name)
            extra = root / "libllama.2.dylib"
            extra.touch()
            select = self.validator["runtime_files"]
            files = select(root)
            profile = policy(files, [engine])
            metadata, reads = profile.split("(allow file-read*")
            self.assertIn(f'(literal "{alias}")', metadata)
            self.assertNotIn(f'(literal "{alias}")', reads)
            self.assertIn(f'(literal "{target}")', reads)
            self.assertNotIn(str(extra), profile)
            # A matching final name cannot legitimize an unrelated intermediate link.
            alias.unlink()
            unrelated = root / "libggml-rpc.dylib"
            unrelated.symlink_to(target.name)
            alias.symlink_to(unrelated.name)
            with self.assertRaises(ValueError):
                select(root)

    def test_non_integer_observations_cannot_prove_denial_or_weight_access(self):
        evaluate = self.validator["observation_results"]
        control = {"credentials": 1, "weights": 1}
        for zero, one in ((False, True), (0.0, 1.0), (None, None)):
            rows = evaluate(control, {"credentials": zero, "weights": one}, control)
            self.assertNotEqual(rows["credentials"]["status"], "pass")
            self.assertNotEqual(rows["weights"]["status"], "pass")
