from pathlib import Path
import runpy
import unittest


lifetime = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/check-windows-lifetime.py"))


class LifetimeTests(unittest.TestCase):
    def test_interruption_requires_rejection_exit_and_no_survivor_before_deadline(self):
        check = lifetime["verify_stop"]
        for mode, code in (("pipe_loss", 1223), ("cancel", 1), ("launcher_death", 1)):
            args = [mode, code, 4.999, True, [], True, False]
            self.assertEqual(check(*args)["accepted_answers"], 0)
            for i, bad in enumerate(("unknown", 0, 5, False, [123], False, True)):
                with self.subTest(mode=mode, field=i), self.assertRaises(RuntimeError):
                    check(*args[:i], bad, *args[i+1:])
