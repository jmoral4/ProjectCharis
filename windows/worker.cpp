#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <userenv.h>
#include <werapi.h>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <string>
#include <vector>
#pragma comment(lib, "userenv")
#pragma comment(lib, "advapi32")

static_assert(sizeof(SIZE_T) == 8, "64-bit launcher required");
constexpr DWORD failure = 125;

// Exiting the launcher closes the only job handle, including on setup failures.
static void check(BOOL ok, const char* operation) {
    if (!ok) {
        fprintf(stderr, "%s failed\n", operation);
        ExitProcess(failure);
    }
}

static HANDLE std_pipe(DWORD id) {
    HANDLE h = GetStdHandle(id);
    check(h && h != INVALID_HANDLE_VALUE && GetFileType(h) == FILE_TYPE_PIPE, "stdio pipe");
    return h;
}

static bool read_exact(HANDLE input, BYTE* target, DWORD bytes) {
    while (bytes) {
        DWORD n = 0;
        if (!ReadFile(input, target, bytes, &n, nullptr) || !n) return false;
        target += n;
        bytes -= n;
    }
    return true;
}

static bool write_exact(HANDLE output, const BYTE* source, DWORD bytes) {
    while (bytes) {
        DWORD n = 0;
        if (!WriteFile(output, source, bytes, &n, nullptr) || !n) return false;
        source += n;
        bytes -= n;
    }
    return true;
}

static HANDLE create_job() {
    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    check(job != nullptr, "job");
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
        JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION |
        JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_JOB_TIME;
    limits.BasicLimitInformation.ActiveProcessLimit = 1;
    limits.JobMemoryLimit = 12ULL << 30; // Job-wide committed bytes, not mapped file size.
    limits.BasicLimitInformation.PerJobUserTimeLimit.QuadPart = 360LL * 10000000;
    check(SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits)),
          "job limits");
    JOBOBJECT_BASIC_UI_RESTRICTIONS ui{};
    ui.UIRestrictionsClass = JOB_OBJECT_UILIMIT_ALL;
    check(SetInformationJobObject(job, JobObjectBasicUIRestrictions, &ui, sizeof(ui)), "job UI");
    return job;
}

struct Watch {
    HANDLE control, process, job;
};

static DWORD WINAPI watch_control(void* context) {
    const auto& w = *static_cast<const Watch*>(context);
    DWORD state = WAIT_TIMEOUT;
    for (;;) {
        DWORD available = 0, status = 0;
        if (!PeekNamedPipe(w.control, nullptr, 0, nullptr, &available, nullptr)) {
            DWORD error = GetLastError();
            status = (error == ERROR_BROKEN_PIPE || error == ERROR_PIPE_NOT_CONNECTED ||
                      error == ERROR_NO_DATA || error == ERROR_HANDLE_EOF) ? ERROR_CANCELLED : failure;
        } else if (available) {
            status = ERROR_CANCELLED;
        }
        if (status) {
            check(TerminateJobObject(w.job, status), "stop job");
            return status;
        }
        if (state == WAIT_OBJECT_0) return 0;
        // A bounded wait notices supervisor EOF even if forwarding is blocked,
        // and lets this thread exit/join normally when the engine finishes.
        state = WaitForSingleObject(w.process, 50);
        check(state == WAIT_TIMEOUT || state == WAIT_OBJECT_0, "watch wait");
    }
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 3 || wcscmp(argv[1], L"--pipe") || !argv[2][0]) return 2;
    check(SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32), "DLL policy");
    constexpr UINT mode = SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX;
    SetErrorMode(GetErrorMode() | mode); // Inherited by the engine (no CREATE_DEFAULT_ERROR_MODE).
    check((GetErrorMode() & mode) == mode, "error mode");
    // Per-process WER settings, not a guarantee against OS/admin-configured dumps.
    check(WerSetFlags(WER_FAULT_REPORTING_NO_UI | WER_FAULT_REPORTING_FLAG_NOHEAP |
                      WER_FAULT_REPORTING_FLAG_NO_HEAP_ON_QUEUE) == S_OK, "WER");

    HANDLE control = std_pipe(STD_INPUT_HANDLE);
    HANDLE handles[] = {nullptr, std_pipe(STD_OUTPUT_HANDLE), std_pipe(STD_ERROR_HANDLE)};
    DWORD size = 0;
    if (!read_exact(control, reinterpret_cast<BYTE*>(&size), sizeof(size)) || !size || size > 65536)
        return 2;
    std::vector<BYTE> frame(sizeof(size) + size);
    memcpy(frame.data(), &size, sizeof(size));
    if (!read_exact(control, frame.data() + sizeof(size), size)) return 2;

    SECURITY_CAPABILITIES caps{}; // No capability SIDs.
    check(DeriveAppContainerSidFromAppContainerName(argv[2], &caps.AppContainerSid) == S_OK &&
          caps.AppContainerSid != nullptr, "container SID");
    HANDLE job = create_job();
    HANDLE sink;
    check(CreatePipe(&handles[0], &sink, nullptr, 0), "engine input pipe");
    for (HANDLE h : handles)
        check(SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT), "inherit pipe");

    STARTUPINFOEXW si{};
    si.StartupInfo.cb = sizeof(si);
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdInput = handles[0];
    si.StartupInfo.hStdOutput = handles[1];
    si.StartupInfo.hStdError = handles[2];
    SIZE_T bytes = 0;
    check(!InitializeProcThreadAttributeList(nullptr, 3, 0, &bytes) &&
          GetLastError() == ERROR_INSUFFICIENT_BUFFER && bytes, "attribute list size");
    std::vector<BYTE> buffer(bytes);
    si.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(buffer.data());
    check(InitializeProcThreadAttributeList(si.lpAttributeList, 3, 0, &bytes), "attribute list");
    auto add = [&](DWORD_PTR key, void* value, SIZE_T length) {
        check(UpdateProcThreadAttribute(si.lpAttributeList, 0, key, value, length,
                                        nullptr, nullptr), "launch attribute");
    };
    add(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, &caps, sizeof(caps));
    add(PROC_THREAD_ATTRIBUTE_JOB_LIST, &job, sizeof(job));
    add(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, sizeof(handles));

    std::wstring env;
    for (auto key : {L"APPDATA", L"LOCALAPPDATA", L"SystemRoot", L"TEMP", L"TMP", L"USERPROFILE"}) {
        wchar_t value[MAX_PATH];
        DWORD count = GetEnvironmentVariableW(key, value, MAX_PATH);
        check(count && count < MAX_PATH, "environment");
        env.append(key).append(L"=").append(value, count).push_back(L'\0');
    }
    env.push_back(L'\0');
    std::wstring dir(32768, L'\0');
    DWORD length = GetModuleFileNameW(nullptr, dir.data(), static_cast<DWORD>(dir.size()));
    check(length && length < dir.size(), "launcher path");
    dir.resize(length);
    auto slash = dir.rfind(L'\\');
    check(slash != std::wstring::npos, "launcher directory");
    dir.resize(slash + 1);
    std::wstring path = dir + L"engine.exe";
    wchar_t cmd[] = L"engine.exe";
    PROCESS_INFORMATION pi{};
    check(CreateProcessW(path.c_str(), cmd, nullptr, nullptr, TRUE, EXTENDED_STARTUPINFO_PRESENT |
                         CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT, env.data(), dir.c_str(),
                         &si.StartupInfo, &pi), "engine launch");
    DeleteProcThreadAttributeList(si.lpAttributeList);
    check(FreeSid(caps.AppContainerSid) == nullptr, "release SID");
    check(CloseHandle(pi.hThread), "release engine thread");
    // Our copy must not keep writes alive after the engine closes its input.
    check(CloseHandle(handles[0]), "release engine reader");

    Watch watch{control, pi.hProcess, job};
    HANDLE watcher = CreateThread(nullptr, 0, watch_control, &watch, 0, nullptr);
    check(watcher != nullptr, "control watcher");
    check(fprintf(stderr, "worker=%lu\n", pi.dwProcessId) > 0 && fflush(stderr) == 0, "engine PID");
    bool forwarded = write_exact(sink, frame.data(), static_cast<DWORD>(frame.size()));
    SecureZeroMemory(frame.data(), frame.size());
    check(CloseHandle(sink), "close engine input");
    if (!forwarded) check(TerminateJobObject(job, failure), "forward failed");
    check(WaitForSingleObject(pi.hProcess, INFINITE) == WAIT_OBJECT_0 &&
          WaitForSingleObject(watcher, INFINITE) == WAIT_OBJECT_0, "join");
    DWORD code = failure, control_code = failure;
    check(GetExitCodeProcess(pi.hProcess, &code) && GetExitCodeThread(watcher, &control_code), "exit");
    check(CloseHandle(watcher) && CloseHandle(pi.hProcess) && CloseHandle(job), "release handles");
    return static_cast<int>(control_code ? control_code : (forwarded ? code : failure));
}
