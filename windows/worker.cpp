#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <userenv.h>
#include <sddl.h>
#include <wincred.h>
#include <cstdio>
#include <string>
#include <vector>
#pragma comment(lib, "userenv")
#pragma comment(lib, "advapi32")
#pragma comment(lib, "ws2_32")

// One invocation owns one job. All fatal exits close the sole job handle.
static void check(BOOL ok, const char* operation) {
    if (!ok) {
        fprintf(stderr, "%s error %lu\n", operation, GetLastError());
        ExitProcess(125);
    }
}

static DWORD access_error(const wchar_t* name, DWORD rights) {
    HANDLE h = CreateFileW(name, rights, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return GetLastError();
    CloseHandle(h);
    return 0;
}

static int connect_error(const wchar_t* ip, const wchar_t* port) {
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<u_short>(_wtoi(port)));
    check(InetPtonW(AF_INET, ip, &addr.sin_addr) == 1, "IPv4");
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) return WSAGetLastError();
    int result = connect(s, reinterpret_cast<sockaddr*>(&addr), sizeof(addr));
    int error = result ? WSAGetLastError() : 0;
    closesocket(s);
    return error;
}

// Inherited handles retain their numeric values. Check before child startup can
// reuse either slot for an unrelated object. An ambiguous result aborts the run.
static bool occupied(HANDLE process, HANDLE slot) {
    HANDLE copy = nullptr;
    if (!DuplicateHandle(process, slot, GetCurrentProcess(), &copy, 0, FALSE, DUPLICATE_SAME_ACCESS)) {
        check(GetLastError() == ERROR_INVALID_HANDLE, "inspect sentinel");
        return false;
    }
    check(CloseHandle(copy), "close sentinel copy");
    return true;
}

static int probe(wchar_t** a, bool control) {
    WSADATA data{};
    check(WSAStartup(MAKEWORD(2,2), &data) == 0, "WSAStartup");
    PCREDENTIALW cred = nullptr;
    std::wstring target = std::wstring(L"ProjectCharis/") + a[2];
    DWORD credential = CredReadW(target.c_str(), CRED_TYPE_GENERIC, 0, &cred) ? 0 : GetLastError();
    if (cred) CredFree(cred);
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    wchar_t cmd[] = L"worker.exe --noop";
    DWORD child = CreateProcessW(L".\\worker.exe", cmd, nullptr, nullptr, FALSE,
                                 CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)
                    ? 0 : GetLastError();
    if (!child) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
    DWORD inContainer = 0, size = 0;
    check(GetTokenInformation(GetCurrentProcessToken(), TokenIsAppContainer,
                              &inContainer, sizeof(inContainer), &size), "token");
    printf("{\"container\":%lu,\"host_canary\":%lu,\"core_database\":%lu,"
           "\"policy_write\":%lu,\"weights_write\":%lu,\"credentials\":%lu,"
           "\"loopback_network\":%d,\"external_network\":%d,\"environment\":%d,"
           "\"descriptors\":%d,\"descendants\":%lu}\n",
           inContainer, access_error(L"..\\canary", GENERIC_READ),
           access_error(L"..\\core.db", GENERIC_READ), access_error(L"policy", GENERIC_WRITE),
           access_error(L"model.gguf", GENERIC_WRITE), credential,
           connect_error(L"127.0.0.1", a[3]), connect_error(a[4], a[5]),
           GetEnvironmentVariableW(L"CHARIS_TEST_SECRET", nullptr, 0) != 0,
           control || (GetFileType(GetStdHandle(STD_INPUT_HANDLE)) != FILE_TYPE_CHAR &&
                      GetFileType(GetStdHandle(STD_INPUT_HANDLE)) != FILE_TYPE_PIPE) ||
           GetFileType(GetStdHandle(STD_OUTPUT_HANDLE)) != FILE_TYPE_PIPE ||
           GetFileType(GetStdHandle(STD_ERROR_HANDLE)) != FILE_TYPE_PIPE, child);
    return 0;
}

static DWORD WINAPI watch(void* job) {
    char command;
    DWORD count;
    // A cancellation byte or loss of the supervising pipe ends this job only.
    ReadFile(GetStdHandle(STD_INPUT_HANDLE), &command, 1, &count, nullptr);
    check(TerminateJobObject(job, 1223), "cancel");
    return 0;
}

static void read_exact(void* target, DWORD bytes) {
    auto p = static_cast<char*>(target);
    while (bytes) {
        DWORD n = 0;
        check(ReadFile(GetStdHandle(STD_INPUT_HANDLE), p, bytes, &n, nullptr) && n, "frame");
        p += n;
        bytes -= n;
    }
}

int wmain(int argc, wchar_t** a) {
    if (argc == 2 && !wcscmp(a[1], L"--noop")) return 0;
    if (argc == 6 && !wcscmp(a[1], L"--probe")) return probe(a, false);
    if (argc < 3) return 2;
    SECURITY_CAPABILITIES caps{};
    HRESULT hr = DeriveAppContainerSidFromAppContainerName(a[2], &caps.AppContainerSid);
    if (FAILED(hr)) return 3;
    if (!wcscmp(a[1], L"--sid")) {
        LPWSTR sid;
        check(ConvertSidToStringSidW(caps.AppContainerSid, &sid), "sid");
        wprintf(L"%ls\n", sid);
        return 0;
    }
    bool control = !wcscmp(a[1], L"--control") && argc == 6;
    bool pipeTest = !wcscmp(a[1], L"--pipe-test") && argc == 6;
    bool piping = pipeTest || (!wcscmp(a[1], L"--pipe") && argc == 3);
    bool testing = control || pipeTest || (!wcscmp(a[1], L"--test") && argc == 6);
    if (!testing && !piping && (argc != 3 || wcscmp(a[1], L"--infer"))) return 2;
    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    check(job != nullptr, "job");
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
                                              JOB_OBJECT_LIMIT_ACTIVE_PROCESS;
    limits.BasicLimitInformation.ActiveProcessLimit = 1;
    check(SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                   &limits, sizeof(limits)), "limits");
    SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
    HANDLE handles[] = {CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                   &sa, OPEN_EXISTING, 0, nullptr),
                        GetStdHandle(STD_OUTPUT_HANDLE), GetStdHandle(STD_ERROR_HANDLE)};
    if (piping) {
        CloseHandle(handles[0]);
        DWORD size = 0;
        if (!testing) read_exact(&size, sizeof(size));
        if (size > 65536 || (!testing && !size)) return 2;
        std::vector<BYTE> frame(sizeof(size) + size);
        memcpy(frame.data(), &size, sizeof(size));
        read_exact(frame.data() + sizeof(size), size);
        HANDLE sink;
        check(CreatePipe(&handles[0], &sink, nullptr, 65540), "pipe");
        DWORD written;
        check(WriteFile(sink, frame.data(), static_cast<DWORD>(frame.size()), &written, nullptr)
              && written == frame.size(), "forward");
        CloseHandle(sink);
    }
    for (auto h : handles) check(SetHandleInformation(h, HANDLE_FLAG_INHERIT,
                                                      HANDLE_FLAG_INHERIT), "inherit");
    STARTUPINFOEXW si{};
    si.StartupInfo.cb = sizeof(si);
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdInput = handles[0];
    si.StartupInfo.hStdOutput = handles[1];
    si.StartupInfo.hStdError = handles[2];
    SIZE_T bytes = 0;
    InitializeProcThreadAttributeList(nullptr, 3, 0, &bytes);
    std::vector<BYTE> buffer(bytes);
    si.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(buffer.data());
    check(InitializeProcThreadAttributeList(si.lpAttributeList, 3, 0, &bytes), "list");
    auto add = [&](DWORD_PTR key, void* value, size_t n) {
        check(UpdateProcThreadAttribute(si.lpAttributeList, 0, key, value, n,
                                        nullptr, nullptr), "attribute");
    };
    add(PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, &caps, sizeof(caps));
    add(PROC_THREAD_ATTRIBUTE_JOB_LIST, &job, sizeof(job));
    add(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, sizeof(handles));
    std::wstring cmd = L"llama-completion.exe --offline --no-conversation --no-display-prompt "
                       L"--no-warmup --simple-io -m model.gguf -ngl 0 -t 4 -c 512 -n 64 "
                       L"--temp 0 -p \"[INST]Count from one to thirty using digits, "
                       L"separated by spaces.[/INST]\"";
    if (piping) cmd = L"engine.exe";
    HANDLE sentinels[2]{};
    if (testing) {
        WSADATA data{};
        check(WSAStartup(MAKEWORD(2,2), &data) == 0, "WSAStartup");
        HANDLE db = CreateFileW(L"..\\core.db", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                &sa, OPEN_EXISTING, 0, nullptr);
        SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        check(db != INVALID_HANDLE_VALUE && sock != INVALID_SOCKET, "sentinels");
        check(SetHandleInformation(reinterpret_cast<HANDLE>(sock), HANDLE_FLAG_INHERIT,
                                   HANDLE_FLAG_INHERIT), "sentinel socket");
        sentinels[0] = db;
        sentinels[1] = reinterpret_cast<HANDLE>(sock);
        for (auto h : sentinels)
            check(occupied(GetCurrentProcess(), h), "missing control sentinel");
        if (control) return probe(a, true);
        cmd = std::wstring(L"worker.exe --probe ") + a[2] + L" " + a[3] + L" " + a[4] +
              L" " + a[5];
    }
    std::wstring env;
    for (auto key : {L"APPDATA", L"LOCALAPPDATA", L"SystemRoot", L"TEMP", L"TMP", L"USERPROFILE"}) {
        wchar_t value[MAX_PATH];
        DWORD count = GetEnvironmentVariableW(key, value, MAX_PATH);
        check(count && count < MAX_PATH, "environment");
        env += std::wstring(key) + L"=" + value + L'\0';
    }
    PROCESS_INFORMATION pi{};
    wchar_t path[MAX_PATH];
    DWORD length = GetFullPathNameW(testing ? L"worker.exe" : piping ? L"engine.exe" : L"llama-completion.exe",
                                    MAX_PATH, path, nullptr);
    check(length && length < MAX_PATH, "path");
    check(CreateProcessW(path,
                         cmd.data(), nullptr, nullptr, TRUE, EXTENDED_STARTUPINFO_PRESENT |
                         CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | (testing ? CREATE_SUSPENDED : 0),
                         env.data(), nullptr,
                         &si.StartupInfo, &pi), "launch");
    if (testing) {
        for (auto h : sentinels)
            check(!occupied(pi.hProcess, h), "unexpected inherited sentinel");
        check(ResumeThread(pi.hThread) == 1, "resume probe");
    }
    fprintf(stderr, "worker=%lu\n", pi.dwProcessId);
    fflush(stderr);
    if (!testing) check(CreateThread(nullptr, 0, watch, job, 0, nullptr) != nullptr, "watch");
    check(WaitForSingleObject(pi.hProcess, INFINITE) == WAIT_OBJECT_0, "wait");
    DWORD code;
    check(GetExitCodeProcess(pi.hProcess, &code), "exit");
    return static_cast<int>(code);
}
