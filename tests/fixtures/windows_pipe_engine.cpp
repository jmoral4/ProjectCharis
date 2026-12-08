#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstdio>
#include <vector>

// Benign stand-in for the engine: no model, files, credentials or network.
int main() {
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    auto read = [&](void* dest, DWORD size) {
        auto p = static_cast<BYTE*>(dest);
        while (size) {
            DWORD count = 0;
            if (!ReadFile(input, p, size, &count, nullptr) || !count) return false;
            p += count;
            size -= count;
        }
        return true;
    };
    DWORD size = 0;
    if (!read(&size, sizeof(size)) || !size || size > 65536) return 4;
    std::vector<char> frame(size);
    if (!read(frame.data(), size)) return 5;
    DWORD container = 0, bytes = 0;
    if (!GetTokenInformation(GetCurrentProcessToken(), TokenIsAppContainer, &container,
                             sizeof(container), &bytes) || !container) return 1;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    JOBOBJECT_BASIC_UI_RESTRICTIONS ui{};
    if (!QueryInformationJobObject(nullptr, JobObjectExtendedLimitInformation, &limits, sizeof(limits), nullptr) ||
        !QueryInformationJobObject(nullptr, JobObjectBasicUIRestrictions, &ui, sizeof(ui), nullptr)) return 2;
    constexpr DWORD required = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS |
        JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION | JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_JOB_TIME;
    if ((limits.BasicLimitInformation.LimitFlags & required) != required ||
        limits.BasicLimitInformation.ActiveProcessLimit != 1 || limits.JobMemoryLimit != (12ULL << 30) ||
        limits.BasicLimitInformation.PerJobUserTimeLimit.QuadPart != 360LL * 10000000 ||
        ui.UIRestrictionsClass != JOB_OBJECT_UILIMIT_ALL || !(GetErrorMode() & SEM_NOGPFAULTERRORBOX)) {
        std::fprintf(stderr, "flags=%lx processes=%lu bytes=%llu cpu=%lld ui=%lx mode=%x\n",
                     limits.BasicLimitInformation.LimitFlags, limits.BasicLimitInformation.ActiveProcessLimit,
                     static_cast<unsigned long long>(limits.JobMemoryLimit),
                     limits.BasicLimitInformation.PerJobUserTimeLimit.QuadPart, ui.UIRestrictionsClass, GetErrorMode());
        return 3;
    }
    if (size == 65536) {
        for (char c : frame) if (c != 'x') return 6;
        return std::printf("42") == 2 ? 0 : 7;
    }
    if (std::printf("1") != 1 || std::fflush(stdout)) return 7;
    Sleep(15000); // The lifecycle test cancels this job after receiving its marker.
    return 8;
}
