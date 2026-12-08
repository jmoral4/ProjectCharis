#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <werapi.h>
#else
#include <unistd.h>
#include <cerrno>
#include <sys/stat.h>
#endif
#include <algorithm>
#include <cstdint>
#include <string>
#include <vector>
#include "instruction.h"
#include "llama.h"

// Single-turn CPU process. No command line, model-selected paths or tool API.
#ifdef _WIN32
static void transfer(HANDLE h, void* data, DWORD size, bool write) {
    auto p = static_cast<char*>(data);
    while (size) {
        DWORD n = 0;
        if (!(write ? WriteFile(h, p, size, &n, nullptr) :
                      ReadFile(h, p, size, &n, nullptr)) || !n) ExitProcess(2);
        size -= n;
        p += n;
    }
}

template<typename F> static F symbol(HMODULE module, const char* name) {
    auto address = GetProcAddress(module, name);
    if (!address) ExitProcess(3);
    return reinterpret_cast<F>(address);
}

static HMODULE staged(const std::wstring& directory, const wchar_t* name) {
    auto module = LoadLibraryExW((directory + name).c_str(), nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!module) ExitProcess(3);
    return module;
}

#else
static void transfer(int fd, void* data, uint32_t size, bool writing) {
    auto p = static_cast<char*>(data);
    while (size) {
        ssize_t n = writing ? write(fd, p, size) : read(fd, p, size);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) _exit(2);
        size -= static_cast<uint32_t>(n);
        p += n;
    }
}
#endif

int main() {
#ifdef _WIN32
    if (WerSetFlags(WER_FAULT_REPORTING_NO_UI | WER_FAULT_REPORTING_FLAG_NOHEAP |
                    WER_FAULT_REPORTING_FLAG_NO_HEAP_ON_QUEUE) != S_OK) return 3;
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE);
    if (GetFileType(input) != FILE_TYPE_PIPE || GetFileType(output) != FILE_TYPE_PIPE) return 2;
#else
    constexpr int input = STDIN_FILENO, output = STDOUT_FILENO;
    struct stat in{}, out{};
    if (fstat(input, &in) || fstat(output, &out) ||
        !S_ISFIFO(in.st_mode) || !S_ISFIFO(out.st_mode)) return 2;
#endif
    uint32_t length;
    transfer(input, &length, sizeof(length), false);
    if (!length || length > 65536) return 2;
    std::vector<char> prompt(length);
    transfer(input, prompt.data(), length, false);

#ifdef _WIN32
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32)) return 3;
    wchar_t image[MAX_PATH];
    DWORD size = GetModuleFileNameW(nullptr, image, MAX_PATH);
    if (!size || size >= MAX_PATH) return 3;
    std::wstring directory(image, size);
    auto separator = directory.rfind(L'\\');
    if (separator == std::wstring::npos) return 3;
    directory.resize(separator + 1);
    // Load the bound dependency closure in order. Other imports resolve in System32,
    // not in the working or application directory. Never discover plugins by glob.
    staged(directory, L"libomp.dll");
    staged(directory, L"ggml-base.dll");
    auto ggml = staged(directory, L"ggml.dll");
    // The adapter pins and stages exactly one backend. Never discover or
    // substitute another DLL when the selected backend fails to load.
    const bool avx2 = IsProcessorFeaturePresent(PF_AVX2_INSTRUCTIONS_AVAILABLE);
    auto cpu = staged(directory, avx2 ? L"ggml-cpu-haswell.dll" : L"ggml-cpu-x64.dll");
    if (avx2 && symbol<int (*)()>(cpu, "ggml_backend_score")() <= 0) return 3;
    auto llama = staged(directory, L"llama.dll");
    auto reg = symbol<decltype(&ggml_backend_cpu_reg)>(cpu, "ggml_backend_cpu_reg")();
    if (!reg) return 3;
    symbol<decltype(&ggml_backend_register)>(ggml, "ggml_backend_register")(reg);
#define API(name) auto name = symbol<decltype(&::llama_##name)>(llama, "llama_" #name)
#else
    // Link the pinned CPU backend directly on POSIX.
    // Merely linking does not register a dynamic backend. Avoid directory
    // discovery (and accidentally loading GPU/RPC backends) under confinement.
    ggml_backend_register(ggml_backend_cpu_reg());
#define API(name) auto name = &::llama_##name
#endif
    API(backend_init);
    API(model_default_params);
    API(model_load_from_file);
    API(model_get_vocab);
    API(context_default_params);
    API(init_from_model);
    API(tokenize);
    API(sampler_init_greedy);
    API(decode);
    API(sampler_sample);
    API(vocab_is_eog);
    API(vocab_bos);
    API(vocab_get_attr);
    API(token_to_piece);
    backend_init();
    auto mp = model_default_params();
    ggml_backend_dev_t cpu_only[] = {nullptr};
    mp.devices = cpu_only;
    mp.n_gpu_layers = 0;
    auto model = model_load_from_file("model.gguf", mp);
    if (!model) return 4;
    auto vocab = model_get_vocab(model);
    constexpr int context = 8192, limit = 512;
    std::vector<llama_token> tokens(context - limit);
    auto bos = vocab_bos(vocab);
    int n = instruction_tokens(std::string_view(prompt.data(), length), tokens,
        [&](std::string_view segment, llama_token* dest, int remaining, bool add_bos, bool special) {
            return tokenize(vocab, segment.data(), static_cast<int>(segment.size()), dest, remaining, add_bos, special);
        }, [&](llama_token token) {
            return token == bos || vocab_is_eog(vocab, token) ||
                   (vocab_get_attr(vocab, token) & (LLAMA_TOKEN_ATTR_CONTROL | LLAMA_TOKEN_ATTR_USER_DEFINED));
        });
    if (!n) return 5;
    auto cp = context_default_params();
    cp.n_ctx = context;
    cp.n_batch = 512;
    cp.n_threads = cp.n_threads_batch = 4;
    cp.offload_kqv = false;
    cp.op_offload = false;
    auto ctx = init_from_model(model, cp);
    auto sampler = sampler_init_greedy();
    if (!ctx || !sampler) return 4;
    auto evaluate = [&](llama_token* p, int count) {
        llama_batch batch{};
        batch.n_tokens = count;
        batch.token = p;
        return decode(ctx, batch) == 0;
    };
    for (int offset = 0; offset < n; offset += 512)
        if (!evaluate(tokens.data() + offset, std::min(512, n - offset))) return 6;
    int total = 0;
    for (int i = 0; i < limit; ++i) {
        auto token = sampler_sample(sampler, ctx, -1);
        if (vocab_is_eog(vocab, token)) return total ? 0 : 6;
        char piece[4096];
        int size = token_to_piece(vocab, token, piece, sizeof(piece), 0, false);
        if (size < 0 || size > 65536 - total) return 7;
        total += size;
        transfer(output, piece, size, true);
        if (!evaluate(&token, 1)) return 6;
    }
    return 7; // Never commit a truncated completion.
}
