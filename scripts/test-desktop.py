"""Exercise the compiled native client against a disposable real Core."""
import json
from pathlib import Path
import select
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.service_helpers import CoreProcess


def check_replacement(binary):
    """Switch stores at the same pathname between a ping and a draft submission."""
    with tempfile.TemporaryDirectory() as directory:
        state = Path(directory) / "state"
        with CoreProcess(state) as first, subprocess.Popen(
            [str(binary), "--state-dir", str(state), "--exercise-replacement"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=ROOT, text=True,
        ) as probe:
            try:
                if not select.select([probe.stdout], [], [], 5)[0] or probe.stdout.readline() != "ready\n":
                    raise RuntimeError("Native replacement probe did not start")
                first.stop()
                state.rename(state.with_name("old"))
                with CoreProcess(state):
                    out, err = probe.communicate("replaced\n", timeout=10)
                    if probe.returncode or out.strip() != "replacement denied":
                        raise RuntimeError("Native Core replacement check failed: " + err[:300])
            finally:
                if probe.poll() is None:
                    probe.kill()
                    probe.wait(timeout=5)


def main():
    binary = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if binary is None:
        directory = subprocess.check_output(["swift", "build", "--build-system", "native", "--package-path", "desktop", "--show-bin-path"], cwd=ROOT, text=True).strip()
        binary = Path(directory) / "CharisProbe"
    subprocess.run([str(binary.parent / "CharisChecks")], check=True, cwd=ROOT)
    check_replacement(binary)
    with tempfile.TemporaryDirectory() as directory, CoreProcess(Path(directory) / "state") as core:
        result = subprocess.run([str(binary), "--state-dir", str(core.state), "--exercise"],
                                cwd=ROOT, text=True, capture_output=True, timeout=20)
        if result.returncode:
            print(result.stderr, file=sys.stderr)
            return result.returncode
        report = json.loads(result.stdout)
        if any(value != "pass" for value in report.values()):
            raise RuntimeError("Native integration failed")
        report["workspace_replacement"] = "pass"
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
