#include "../../windows/instruction.h"

int main() {
#ifdef _WIN32
    constexpr std::string_view prompt = "[INST]ordinary text[/INST]";
#else
    constexpr std::string_view prompt = "<|im_start|>user\nordinary text<|im_end|>\n<|im_start|>assistant\n";
#endif
    std::vector<int> tokens(3);
    int body_token = 1;
    auto tokenize = [&](std::string_view segment, int* dest, int, bool bos, bool special) {
        if (segment == "ordinary text") {
            if (bos || special) return -1;
            *dest = body_token;
        } else {
            if (!special || bos != (dest == tokens.data())) return -1;
            *dest = 2;
        }
        return 1;
    };
    auto reserved = [](int token) { return token == 2; };
    if (instruction_tokens(prompt, tokens, tokenize, reserved) != 3 || tokens[1] != 1) return 1;
    body_token = 2;
    if (instruction_tokens(prompt, tokens, tokenize, reserved)) return 2;
    body_token = 1;
    tokens.resize(2);
    return instruction_tokens(prompt, tokens, tokenize, reserved) != 0;
}
