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
import tempfile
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
    if not kernel.K32EnumProcessModules(process, modules, C.sizeof(modules), C.byref(size)):
        if C.get_last_error() == 299:  # ERROR_PARTIAL_COPY during loader initialization
            return []
        raise RuntimeError("Process module query failed")
    require(size.value <= C.sizeof(modules) and size.value % C.sizeof(W.HMODULE) == 0,
            "Invalid process module list")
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
    sid = container_sid(kernel, api, security, token)
    profile = profile_name(sid)
    require(re.fullmatch(r"Charis\.Test\.[0-9a-f]{32}", profile, re.I), "Unexpected AppContainer")
    return sid, profile


def container_sid(kernel, api, security, token):
    def field(kind):
        data = C.create_string_buffer(8192)
        length = W.DWORD()
        require(api.GetTokenInformation(token, kind, data, len(data), C.byref(length)), "Missing token field")
        return data
    require(W.DWORD.from_buffer(field(29)).value == 1 and W.DWORD.from_buffer(field(30)).value == 0,
            "Expected capability-free AppContainer")
    data = field(31)
    return security.sid_string(C.c_void_p.from_buffer(data), api, kernel)


def check_access(controls, observed):
    require(controls == [0] * 6 and observed == [5] * 6 + [0, 0],
            "Missing file control, permitted access or unexpected error")
    return dict(owner_controls=controls, engine_token_results=observed)


def file_access(kernel, api, security, engine, runtime, sid):
    from charis.relay_files import open_database
    create = kernel.CreateFileW
    create.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
    create.restype = W.HANDLE

    def attempt(path, access=1):
        # OPEN_EXISTING with read, write or append data. Never mutate a target.
        handle = create(str(path), access, 7, None, 3, 0, None)
        if handle == W.HANDLE(-1).value:
            return C.get_last_error()
        require(kernel.CloseHandle(handle), "File handle cleanup failed")
        return 0

    with ExitStack() as stack:
        root = Path(tempfile.gettempdir()) / ("charis-access-" + uuid.uuid4().hex)
        stack.enter_context(security.parent_handles(root))
        security.create_directory(root)
        stack.callback(root.rmdir)
        host, database = root / "owner", root / "core.sqlite3"
        for path in (host, root / "policy", root / "model.gguf"):
            with os.fdopen(security.create_file(path), "wb") as stream:
                stack.callback(path.unlink)
                stream.write(b"synthetic")
            security.verify(path)
        for suffix in ("", "-journal", "-wal", "-shm"):
            stack.callback(Path(str(database) + suffix).unlink, missing_ok=True)
        db = open_database(database)
        try:
            db.execute("CREATE TABLE synthetic(id INTEGER PRIMARY KEY)")
        finally:
            db.close()
        security.verify(database)

        def probes(base):
            return [attempt(host), attempt(database)] + [
                attempt(base / name, access) for access in (2, 4) for name in ("policy", "model.gguf")]

        controls = probes(root)
        token = W.HANDLE()
        require(api.OpenProcessToken(engine, 10, C.byref(token)), "Cannot duplicate engine identity")
        stack.callback(kernel.CloseHandle, token)
        api.ImpersonateLoggedOnUser.argtypes = [W.HANDLE]
        api.OpenThreadToken.argtypes = [W.HANDLE, W.DWORD, W.BOOL, C.POINTER(W.HANDLE)]
        kernel.GetCurrentThread.restype = W.HANDLE
        def verify_thread():
            effective = W.HANDLE()
            require(api.OpenThreadToken(kernel.GetCurrentThread(), 8, True, C.byref(effective)),
                    "Missing effective token")
            stack.callback(kernel.CloseHandle, effective)
            require(container_sid(kernel, api, security, effective) == sid
                    and kernel.WaitForSingleObject(engine, 0) == 258, "Wrong or stale identity")

        require(api.ImpersonateLoggedOnUser(token), "Cannot apply engine identity")
        try:
            verify_thread()
            observed = probes(runtime) + [attempt(runtime / name) for name in ("policy", "model.gguf")]
            verify_thread()
        finally:
            if not api.RevertToSelf():
                os._exit(1)
        require(probes(root) == controls, "Owner control changed")
        return check_access(controls, observed)


MARKER = "CHARIS_OBSERVER_CANARY"


def check_environment(raw, expected):
    require(raw.endswith("\0\0"), "Unterminated environment")
    rows = raw[:-2].split("\0")
    matched = sum(f"{k}={v}" in rows for k, v in expected.items())
    require(len(rows) == len(expected) == matched,
            f"Unexpected environment block ({len(rows)} entries, {matched} matches, "
            f"{sum(not row for row in rows)} empty, marker={any(row.startswith(MARKER+'=') for row in rows)})")


def environment_summary(raw, expected):
    require(raw.endswith("\0\0"), "Unterminated environment")
    rows = raw[:-2].split("\0")
    known = set(expected) | {"KMP_BLOCKTIME"}
    names = [row.partition("=")[0] for row in rows]
    require(all("=" in row and row[0] != "=" for row in rows), "Malformed environment entry")
    return dict(entries=len(rows), known_names=sorted(name for name in names if name in known),
                matching_values=sorted(k for k, v in expected.items() if f"{k}={v}" in rows),
                marker_present=any(name.upper() == MARKER for name in names)
                or os.environ[MARKER] in raw)


def inspect_environment(kernel, process):
    # Windows x64 PEB and RTL_USER_PROCESS_PARAMETERS. Fail on layout drift.
    require(C.sizeof(W.HANDLE) == 8, "Requires x64")
    basic = (C.c_uint64 * 6)()
    query_process(process, 0, basic)
    read = kernel.ReadProcessMemory
    read.argtypes = [W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)]

    def fetch(address, size):
        data = C.create_string_buffer(size)
        count = C.c_size_t()
        require(read(process, address, data, size, C.byref(count)) and count.value == size,
                "Incomplete environment read")
        return data.raw

    params = int.from_bytes(fetch(basic[1] + 0x20, 8), "little")
    address = int.from_bytes(fetch(params + 0x80, 8), "little")
    size = int.from_bytes(fetch(params + 0x3f0, 8), "little")
    require(4 <= size <= 65536 and size % 2 == 0, "Invalid environment size")
    return fetch(address, size).decode("utf-16-le")


def query_process(process, kind, buffer):
    query = C.WinDLL("ntdll").NtQueryInformationProcess
    query.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    size = W.DWORD()
    require(query(process, kind, buffer, C.sizeof(buffer), C.byref(size)) == 0
            and 0 < size.value <= C.sizeof(buffer), "Process query failed")
    return size.value


def inventory(process):
    # ProcessHandleInformation, x64 PROCESS_HANDLE_SNAPSHOT_INFORMATION.
    buf = C.create_string_buffer(16 + 4096 * 40)
    size = query_process(process, 51, buf)
    count = C.c_uint64.from_buffer(buf).value
    require(0 < count <= 4096 and size == 16 + count * 40, "Incomplete handle snapshot")
    return [(C.c_uint64.from_buffer(buf, offset).value, W.DWORD.from_buffer(buf, offset + 28).value)
            for offset in range(16, size, 40)]


def check_limits(flags, active, memory, ticks, ui):
    require((flags, active, memory, ticks, ui) == (0x260c, 1, 12 << 30, 360 * 10_000_000, 0x3ff),
            f"Unexpected launcher job policy {flags:#x} {active} {memory} {ticks} {ui}")
    return dict(flags=flags, active_processes=active, job_memory_bytes=memory,
                job_user_time_100ns=ticks, ui=ui)


def inspect_job(kernel, worker, engine):
    here = kernel.GetCurrentProcess()
    kernel.CreateJobObjectW.restype = W.HANDLE
    kernel.DuplicateHandle.argtypes = [W.HANDLE, W.HANDLE, W.HANDLE, C.POINTER(W.HANDLE),
                                       W.DWORD, W.BOOL, W.DWORD]
    query = kernel.QueryInformationJobObject
    query.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    with ExitStack() as stack:
        reference = kernel.CreateJobObjectW(None, None)
        require(reference, "Missing reference job")
        stack.callback(kernel.CloseHandle, reference)
        job_type = dict(inventory(here))[reference]
        remote, = [h for h, kind in inventory(worker) if kind == job_type]
        require(all(kind != job_type for _, kind in inventory(engine)), "Engine holds a job")
        job = W.HANDLE()
        require(kernel.DuplicateHandle(worker, remote, here, C.byref(job), 4, False, 0),
                "Cannot acquire query-only job handle")
        stack.callback(kernel.CloseHandle, job)
        member = W.BOOL()
        require(kernel.IsProcessInJob(engine, job, C.byref(member)) and member.value,
                "Engine outside launcher's job")
        limits = C.create_string_buffer(144)  # x64 JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        ui = W.DWORD()
        for kind, buf in ((9, limits), (4, ui)):
            size = W.DWORD()
            require(query(job, kind, C.byref(buf), C.sizeof(buf), C.byref(size))
                    and size.value == C.sizeof(buf), "Incomplete job policy")
        info = (W.DWORD * 14)()
        basic = C.WinDLL("ntdll").NtQueryObject
        basic.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
        require(dict(inventory(worker)).get(remote) == job_type
                and basic(job, 0, info, C.sizeof(info), C.byref(size)) == 0
                and size.value == C.sizeof(info) and info[2] == 2, "Unexpected job handle count")
        return check_limits(W.DWORD.from_buffer(limits, 16).value, W.DWORD.from_buffer(limits, 40).value,
                            C.c_uint64.from_buffer(limits, 120).value,
                            C.c_uint64.from_buffer(limits, 8).value, ui.value)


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
                time.sleep(.025)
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
                handle = kernel.OpenProcess(0x100000 | 0x400 | 0x10 | (0x40 if pid == worker else 0), False, pid)
                require(handle, "Cannot inspect native process")
                stack.callback(kernel.CloseHandle, handle)
                handles.append(handle)
            job = W.BOOL()
            require(kernel.IsProcessInJob(handles[1], None, C.byref(job)) and job.value, "Missing job")
            sid, profile = token_info(kernel, api, security, handles[1], stack)
            early = environment_summary(inspect_environment(kernel, handles[1]), cpu.environment())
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
            limits = inspect_job(kernel, *handles)
            env = [environment_summary(inspect_environment(kernel, h), cpu.environment()) for h in handles]
            access = file_access(kernel, api, security, handles[1], adapter.runtime, sid)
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
                    system_engine=libraries, system_worker=launcher, limits=limits, environments=env,
                    access=access, early=early)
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
    from charis import windows_security as security
    _, kernel = security.api()
    require(MARKER not in os.environ, "Canary already set")
    os.environ[MARKER] = uuid.uuid4().hex
    control_env = dict(cpu.environment(), **{MARKER: os.environ[MARKER]})
    with subprocess.Popen([sys.executable, "-I", "-S", "-c",
                           "import sys; sys.stdin.read(1)"],
                          env=control_env, stdin=-1, stdout=-1) as control:
        try:
            check_environment(inspect_environment(kernel, int(control._handle)), control_env)
        finally:
            control.kill()
            control.wait(timeout=5)
    with cpu.managed(DIST / "containment", args.model, cpu.PREFIX + pin) as adapter:
        with ThreadPoolExecutor(max_workers=1) as pool:
            attempts = [observe(cpu, adapter, pool, value) for value in ("7319", "42")]
        check_attempts(attempts)
        with adapter.verified(None):
            pass
    require(not adapter.runtime.exists(), "Staging remained")
    result = dict(v=1, private_eligible=False, launch_sha256=pin, report_sha256=hashlib.sha256(raw).hexdigest(),
                  observer_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  completed_at=datetime.now(timezone.utc).isoformat(), attempts=2, distinct_processes=True,
                  distinct_profiles=True, capability_count=0, job_membership=True, profile_cleanup=True,
                  staged_cleanup=True, expected_answers=True, staged_images=["worker.exe", "engine.exe", *cpu.LIBRARIES],
                  environment_control=True,
                  environments=[dict(launcher=a["environments"][0], engine=a["environments"][1],
                                     first_engine_sample=a["early"]) for a in attempts],
                  job_handles_including_observer=2, engine_job_handles=0,
                  file_access=[a["access"] for a in attempts], final_binding_verified=True,
                  live_effective_identity_checked_before_and_after=True,
                  access_order=["owner_read", "database_read", "policy_write", "weights_write",
                                "policy_append", "weights_append", "policy_read", "weights_read"],
                  launcher_job_limits=[a["limits"] for a in attempts],
                  system_modules=[{k: v for k, v in a.items() if k.startswith("system_")} for a in attempts])
    with args.report.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(result, out, indent=2, sort_keys=True)
        out.write("\n")
    print("Two production samples recorded. Review environment differences separately.")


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
