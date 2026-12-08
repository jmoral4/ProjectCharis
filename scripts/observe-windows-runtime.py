"""Sample real managed inference without injecting code into either native process."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "relay/dist"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def check_images(paths, runtime, expected, system):
    staged, windows = set(), set()
    for path in paths:
        if path.parent == runtime and path.name in expected:
            require(path.name not in staged, "Duplicate staged module")
            staged.add(path.name)
        elif path.parent == system and path.suffix.lower() == ".dll" and path.name.lower() not in expected:
            windows.add(path.name.lower())
        else:
            raise RuntimeError("Unexpected image outside the pinned set or System32")
    return staged == expected, sorted(windows)


def check_attempts(attempts):
    require(len(attempts) == 2, "Need two observations")
    for key in ("worker", "engine", "sid", "profile"):
        require(attempts[0][key] != attempts[1][key], "Repeated process or profile identity")
    require([item["answer"] for item in attempts] == ["7319", "42"], "Unexpected answer or marker residue")


class Entry(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t),
                ("module", W.DWORD), ("threads", W.DWORD), ("parent", W.DWORD),
                ("priority", W.LONG), ("flags", W.DWORD), ("name", W.WCHAR * 260)]


def children(kernel):
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    require(snapshot != W.HANDLE(-1).value, "Process snapshot failed")
    try:
        entry = Entry(size=C.sizeof(Entry))
        ok = kernel.Process32FirstW(snapshot, C.byref(entry))
        found = {}
        for _ in range(32768):
            if not ok:
                require(C.get_last_error() == 18, "Incomplete process snapshot")
                return found
            if entry.name.lower() in ("worker.exe", "engine.exe"):
                found.setdefault((entry.parent, entry.name.lower()), []).append(entry.pid)
            ok = kernel.Process32NextW(snapshot, C.byref(entry))
        raise RuntimeError("Process snapshot exceeds limit")
    finally:
        kernel.CloseHandle(snapshot)


def images(kernel, process):
    modules = (W.HMODULE * 512)()
    size = W.DWORD()
    require(kernel.K32EnumProcessModules(process, modules, C.sizeof(modules), C.byref(size))
            and 0 < size.value <= C.sizeof(modules), "Invalid process module list")
    paths = []
    buf = C.create_unicode_buffer(32768)
    for module in modules[:size.value // C.sizeof(W.HMODULE)]:
        require(0 < kernel.K32GetModuleFileNameExW(process, module, buf, len(buf)) < len(buf),
                "Unknown module path")
        paths.append(Path(buf.value))
    return paths


def profile_name(sid):
    import winreg
    key = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key + "\\" + sid) as handle:
        return winreg.QueryValueEx(handle, "Moniker")[0]


def token_info(kernel, api, security, process, stack):
    token = W.HANDLE()
    require(api.OpenProcessToken(process, 8, C.byref(token)), "Cannot inspect engine token")
    stack.callback(kernel.CloseHandle, token)
    def field(kind):
        data = C.create_string_buffer(8192)
        length = W.DWORD()
        require(api.GetTokenInformation(token, kind, data, len(data), C.byref(length)), "Missing token field")
        return data
    require(W.DWORD.from_buffer(field(29)).value == 1 and W.DWORD.from_buffer(field(30)).value == 0,
            "Expected capability-free AppContainer")
    data = field(31)
    sid = security.sid_string(C.c_void_p.from_buffer(data), api, kernel)
    profile = profile_name(sid)
    require(re.fullmatch(r"Charis\.Test\.[0-9a-f]{32}", profile, re.I), "Unexpected AppContainer")
    return sid, profile


def observe(cpu, adapter, pool, value):
    from charis import windows_security as security
    api, kernel = security.api()
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    for func in (kernel.Process32FirstW, kernel.Process32NextW):
        func.argtypes = [W.HANDLE, C.POINTER(Entry)]
    kernel.OpenProcess.restype = W.HANDLE
    kernel.K32EnumProcessModules.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    kernel.K32GetModuleFileNameExW.argtypes = [W.HANDLE, W.HMODULE, W.LPWSTR, W.DWORD]
    kernel.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, C.POINTER(W.BOOL)]
    kernel.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    api.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
    api.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    buf = C.create_unicode_buffer(32768)
    require(0 < kernel.GetSystemDirectoryW(buf, len(buf)) < len(buf), "Unknown system directory")
    system = Path(buf.value)
    rid = uuid.uuid4().hex
    payload = cpu.encode_request(dict(v=1, request_id=rid, objective=f"Answer only with the number {value}.",
                                      input="", checkpoint=None))
    cancel = threading.Event()
    pin = adapter.runtime_digest()
    adapter.verify_binding(pin, cancel, request_id=rid)
    future = pool.submit(adapter.complete_bound, payload, expected=pin, cancel=cancel,
                         model=cpu.MODEL, on_chunk=None)
    try:
        deadline = time.monotonic() + 85
        with ExitStack() as stack:
            while not future.done() and time.monotonic() < deadline:
                time.sleep(.15)
                tree = children(kernel)
                parents = tree.get((os.getpid(), "worker.exe"), [])
                if not parents:
                    continue
                worker, = parents
                engines = tree.get((worker, "engine.exe"), [])
                if engines:
                    engine, = engines
                    break
            else:
                if future.done():
                    future.result()
                raise RuntimeError("Missed engine startup")
            handles = []
            for pid in (worker, engine):
                handle = kernel.OpenProcess(0x100000 | 0x400 | 0x10, False, pid)
                require(handle, "Cannot inspect native process")
                stack.callback(kernel.CloseHandle, handle)
                handles.append(handle)
            job = W.BOOL()
            require(kernel.IsProcessInJob(handles[1], None, C.byref(job)) and job.value, "Missing job")
            sid, profile = token_info(kernel, api, security, handles[1], stack)
            while not future.done() and time.monotonic() < deadline:
                ready, libraries = check_images(images(kernel, handles[1]), adapter.runtime,
                                                {"engine.exe", *cpu.LIBRARIES}, system)
                if ready:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("Missing staged engine libraries")
            ready, launcher = check_images(images(kernel, handles[0]), adapter.runtime, {"worker.exe"}, system)
            require(ready, "Unexpected launcher")
            reply = json.loads(future.result(timeout=max(1, deadline - time.monotonic())))
            require(reply["request_id"] == rid and reply["op"] == "answer", "Wrong attempt")
            require(all(kernel.WaitForSingleObject(h, 1000) == 0 for h in handles), "Process remained")
        try:
            profile_name(sid)
        except FileNotFoundError:
            pass
        else:
            raise RuntimeError("Profile mapping remained")
        require(not (Path(os.environ["LOCALAPPDATA"]) / "Packages" / profile).exists(), "Profile remained")
        return dict(worker=worker, engine=engine, sid=sid, profile=profile, answer=reply["text"].strip(),
                    system_engine=libraries, system_worker=launcher)
    finally:
        cancel.set()


def run():
    from charis import windows_contained as cpu
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    require(not args.report.exists(), "Choose a fresh report")
    report = ROOT / "docs/evidence/2026-12-08-containment/windows-bound.json"
    raw = report.read_bytes()
    pin = json.loads(raw)["binding"]["launch_sha256"]
    with cpu.managed(DIST / "containment", args.model, cpu.PREFIX + pin) as adapter:
        with ThreadPoolExecutor(max_workers=1) as pool:
            attempts = [observe(cpu, adapter, pool, value) for value in ("7319", "42")]
        check_attempts(attempts)
    require(not adapter.runtime.exists(), "Staging remained")
    result = dict(v=1, private_eligible=False, launch_sha256=pin, report_sha256=hashlib.sha256(raw).hexdigest(),
                  observer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  completed_at=datetime.now(timezone.utc).isoformat(), attempts=2, distinct_processes=True,
                  distinct_profiles=True, capability_count=0, job_membership=True, profile_cleanup=True,
                  staged_cleanup=True, expected_answers=True, staged_images=["worker.exe", "engine.exe", *cpu.LIBRARIES],
                  system_modules=[{k: v for k, v in a.items() if k.startswith("system_")} for a in attempts])
    with args.report.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, sort_keys=True)
        out.write("\n")
    print("Two isolated production observations completed")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    builder = runpy.run_path(str(ROOT / "scripts/build-relay.py"))
    archive = DIST / "charis-relay.pyz"
    with builder["verified_archive"](archive):
        raise SystemExit(subprocess.call([builder["interpreter"](), "-I", "-S", "-c",
            "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); sys.argv.pop(0); "
            "runpy.run_path(sys.argv[0],run_name='__observe__')",
            str(archive), str(Path(__file__).resolve()), *sys.argv[1:]]))
elif __name__ == "__observe__":
    run()
