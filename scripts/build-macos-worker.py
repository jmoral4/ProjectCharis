"""Build the CPU-only native worker using owner-supplied matching llama headers.

No downloads, model loads or service changes. Re-run containment probes whenever
the engine, runtime, model, policy or host changes. A build is not authorization.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--headers", type=Path, required=True, help="Exact matching llama.h and ggml headers")
    parser.add_argument("--output", type=Path, default=ROOT / "relay/dist/containment-macos/engine")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Requires macOS with Xcode command line tools")
    runtime = args.runtime.resolve(strict=True)
    headers = args.headers.resolve(strict=True)
    source = ROOT / "windows/engine.cpp"
    output = args.output.absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    command = ["/usr/bin/clang++", "-std=c++17", "-O2", "-Wno-deprecated-declarations",
               "-I" + str(headers), str(source), "-L" + str(runtime), "-lllama", "-lggml", "-lggml-cpu",
               "-Xlinker", "-rpath", "-Xlinker", str(runtime), "-o", str(output)]
    subprocess.run(command, check=True)
    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    metadata = {"v": 1, "command": command, "source_sha256": digest(source),
                "instruction_header_sha256": digest(source.with_name("instruction.h")),
                "executable_sha256": digest(output),
                "headers": {p.name: digest(p) for p in sorted(headers.glob("*.h"))}}
    output.with_suffix(".build.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(json.dumps({"executable": str(output), "sha256": metadata["executable_sha256"]}))


if __name__ == "__main__":
    main()
