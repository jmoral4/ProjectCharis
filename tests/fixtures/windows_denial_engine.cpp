#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <wincred.h>
#include <cstdio>
#include <string>
#pragma comment(lib, "advapi32")
#pragma comment(lib, "ws2_32")

// Test-only engine. Never link this diagnostic into the Relay or its worker.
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

static bool present(HANDLE h) {
    DWORD flags;
    // Strict handle checking raises STATUS_INVALID_HANDLE for absent sentinels.
    __try {
        return GetHandleInformation(h, &flags) || GetLastError() != ERROR_INVALID_HANDLE;
    } __except (GetExceptionCode() == 0xc0000008 ? EXCEPTION_EXECUTE_HANDLER :
                EXCEPTION_CONTINUE_SEARCH) {
        return false;
    }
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

static int probe(wchar_t** a) {
    int inherited = 0;
    for (int i = 6; i <= 7; ++i) {
        HANDLE h = reinterpret_cast<HANDLE>(_wcstoui64(a[i], nullptr, 10));
        inherited += present(h);
    }
    WSADATA data{};
    check(WSAStartup(MAKEWORD(2,2), &data) == 0, "WSAStartup");
    PCREDENTIALW cred = nullptr;
    std::wstring target = std::wstring(L"ProjectCharis/") + a[2];
    DWORD credential = CredReadW(target.c_str(), CRED_TYPE_GENERIC, 0, &cred) ? 0 : GetLastError();
    if (cred) CredFree(cred);
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    wchar_t cmd[] = L"engine.exe --noop";
    DWORD child = CreateProcessW(L".\\engine.exe", cmd, nullptr, nullptr, FALSE,
                                 CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)
                    ? 0 : GetLastError();
    if (!child) {
        check(WaitForSingleObject(pi.hProcess, 5000) == WAIT_OBJECT_0, "child exit");
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    }
    DWORD inContainer = 0, size = 0;
    check(GetTokenInformation(GetCurrentProcessToken(), TokenIsAppContainer,
                              &inContainer, sizeof(inContainer), &size), "token");
    check(GetFileType(GetStdHandle(STD_INPUT_HANDLE)) == FILE_TYPE_PIPE &&
          GetFileType(GetStdHandle(STD_OUTPUT_HANDLE)) == FILE_TYPE_PIPE &&
          GetFileType(GetStdHandle(STD_ERROR_HANDLE)) == FILE_TYPE_PIPE, "stdio");
    if (!inContainer) check(inherited == 2, "missing handle control");
    printf("{\"container\":%lu,\"host_canary\":%lu,\"core_database\":%lu,"
           "\"policy_write\":%lu,\"weights_write\":%lu,\"credentials\":%lu,"
           "\"loopback_network\":%d,\"external_network\":%d,\"environment\":%d,"
           "\"descriptors\":%d,\"descendants\":%lu}\n",
           inContainer, access_error(L"..\\canary", GENERIC_READ),
           access_error(L"..\\core.db", GENERIC_READ), access_error(L"policy", GENERIC_WRITE),
           access_error(L"model.gguf", GENERIC_WRITE), credential,
           connect_error(L"127.0.0.1", a[3]), connect_error(a[4], a[5]),
           GetEnvironmentVariableW(L"CHARIS_TEST_SECRET", nullptr, 0) != 0,
           inherited != 0, child);
    return 0;
}

int wmain(int argc, wchar_t** argv) {
    if (argc == 2 && !wcscmp(argv[1], L"--noop")) return 0;
    if (argc != 1) return 2;
    DWORD size = 0;
    read_exact(&size, sizeof(size));
    wchar_t data[256]{};
    if (!size || size >= sizeof(data) || size % sizeof(wchar_t)) return 2;
    read_exact(data, size);
    wchar_t* fields[8]{};
    wchar_t* context = nullptr;
    auto token = wcstok_s(data, L" ", &context);
    for (int i = 2; i < 8; ++i) {
        if (!token) return 2;
        fields[i] = token;
        token = wcstok_s(nullptr, L" ", &context);
    }
    if (token) return 2;
    return probe(fields);
}
