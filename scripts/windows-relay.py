"""Check a Windows Relay installation or forward arguments to the packaged agent."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys


def openssl_env():
    env = os.environ.copy()
    if not shutil.which("openssl"):
        # Git for Windows keeps OpenSSL outside its normal command search path.
        for root in (Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                     Path(os.environ.get("LOCALAPPDATA", ".")) / "Programs"):
            directory = root / "Git" / "usr" / "bin"
            if directory.is_absolute() and (directory / "openssl.exe").is_file():
                env["PATH"] = str(directory) + os.pathsep + env["PATH"]
                break
    return env


def inventory(port, model):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", "/api/ps")
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Ollama inventory unavailable")
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("Inventory exceeds limit")
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("models"), list):
            for item in data["models"]:
                if isinstance(item, dict) and item.get("name") == model:
                    return {k: item.get(k) for k in ("name", "digest", "context_length", "size_vram")}
        raise ValueError("Exact model is not loaded on the selected loopback server")
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", type=Path,
                        default=Path(__file__).resolve().parents[1] / "relay/dist/charis-relay.pyz")
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("action", choices=("check", "join", "status", "serve", "disconnect"))
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if sys.version_info < (3, 11) or sqlite3.sqlite_version_info < (3, 37):
        parser.error("Python 3.11+ with SQLite 3.37+ required")
    env = openssl_env()
    command = [sys.executable, "-I", str(args.agent.resolve())]
    if args.state_dir:
        command.extend(["--state-dir", str(args.state_dir)])
    if args.action != "check":
        if not args.agent.is_file():
            parser.error("Build the agent with python scripts/build-relay.py first")
        return subprocess.call([*command, args.action, *args.args], env=env)
    check = argparse.ArgumentParser(prog=parser.prog + " check")
    check.add_argument("--port", type=int, default=11434)
    check.add_argument("--model", required=True)
    check.add_argument("--provider-only", action="store_true",
                       help="Check prerequisites without requiring a built Relay")
    options = check.parse_args(args.args)
    if not 1 <= options.port <= 65535:
        check.error("Invalid loopback port")
    try:
        executable = shutil.which("openssl", path=env["PATH"])
        if not executable:
            check.error("Install OpenSSL or Git for Windows")
        version = subprocess.check_output([executable, "version"], env=env, timeout=5, text=True)
        loaded = inventory(options.port, options.model)
        digest = None
        if not options.provider_only:
            digest = hashlib.sha256(args.agent.read_bytes()).hexdigest()
            subprocess.run([*command, "--help"], env=env, timeout=10, check=True,
                           stdout=subprocess.DEVNULL)
    except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError) as exc:
        check.error(str(exc))
    print(json.dumps({"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
                      "openssl": version.strip(), "agent_sha256": digest, "loaded": loaded,
                      "endpoint": f"http://127.0.0.1:{options.port}/v1"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
