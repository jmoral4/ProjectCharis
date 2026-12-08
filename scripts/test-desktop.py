"""Exercise the compiled native client against a disposable real Core."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.service_helpers import CoreProcess


def main():
    binary = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if binary is None:
        directory = subprocess.check_output(["swift", "build", "--build-system", "native", "--package-path", "desktop", "--show-bin-path"], cwd=ROOT, text=True).strip()
        binary = Path(directory) / "CharisProbe"
    subprocess.run([str(binary.parent / "CharisChecks")], check=True, cwd=ROOT)
    with tempfile.TemporaryDirectory() as directory, CoreProcess(Path(directory) / "state") as core:
        result = subprocess.run([str(binary), "--state-dir", str(core.state), "--exercise"],
                                cwd=ROOT, text=True, capture_output=True, timeout=20)
        if result.returncode:
            print(result.stderr, file=sys.stderr)
            return result.returncode
        report = json.loads(result.stdout)
        if any(value != "pass" for value in report.values()):
            raise RuntimeError("Native integration failed")
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
