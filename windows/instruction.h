#pragma once
#include <algorithm>
#include <string_view>
#include <vector>

// Only the two host-owned literals may produce control tokens, never request text.
template<class Token, class Tokenize, class Reserved>
static int instruction_tokens(std::string_view frame, std::vector<Token>& tokens,
                              Tokenize tokenize, Reserved reserved) {
#ifdef _WIN32
    constexpr std::string_view prefix = "[INST]", suffix = "[/INST]";
#else
    constexpr std::string_view prefix = "<|im_start|>user\n", suffix = "<|im_end|>\n<|im_start|>assistant\n";
#endif
    if (frame.size() <= prefix.size() + suffix.size() ||
        frame.substr(0, prefix.size()) != prefix ||
        frame.substr(frame.size() - suffix.size()) != suffix) return 0;
    frame.remove_prefix(prefix.size());
    frame.remove_suffix(suffix.size());
    int n = 0;
    auto append = [&](std::string_view segment, bool add_bos, bool special) {
        int remaining = static_cast<int>(tokens.size()) - n;
        if (!remaining) return false;
        auto dest = tokens.data() + n;
        int count = tokenize(segment, dest, remaining, add_bos, special);
        if (count <= 0 || count > remaining ||
            (!special && std::any_of(dest, dest + count, reserved))) return false;
        n += count;
        return true;
    };
    return append(prefix, true, true) && append(frame, false, false) && append(suffix, false, true) ? n : 0;
}
