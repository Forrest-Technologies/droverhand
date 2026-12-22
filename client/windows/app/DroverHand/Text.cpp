#include "pch.h"
#include "Text.h"

#include <algorithm>
#include <wincrypt.h>

namespace drover {

std::wstring Wide(std::string_view text) {
    if (text.empty()) return {};
    const int size = MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0);
    std::wstring out(size, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size);
    return out;
}

std::string Narrow(std::wstring_view text) {
    if (text.empty()) return {};
    const int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), nullptr, 0, nullptr, nullptr);
    std::string out(size, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), size, nullptr, nullptr);
    return out;
}

std::string Lower(std::string_view text) {
    std::string out(text);
    std::transform(out.begin(), out.end(), out.begin(), [](char c) { return c >= 'A' && c <= 'Z' ? char(c + 32) : c; });
    return out;
}

bool HasControl(std::string_view text) {
    return std::any_of(text.begin(), text.end(), [](char c) { return static_cast<uint8_t>(c) < 32 || c == 127; });
}

std::string ToBase64(const uint8_t *data, size_t size) {
    if (!size) return {};
    DWORD length = 0;
    constexpr DWORD format = CRYPT_STRING_BASE64 | CRYPT_STRING_NOCRLF;
    CryptBinaryToStringA(data, static_cast<DWORD>(size), format, nullptr, &length);
    std::string out(length, '\0');
    CryptBinaryToStringA(data, static_cast<DWORD>(size), format, out.data(), &length);
    out.resize(length);
    return out;
}

std::optional<Bytes> FromBase64(std::string_view text) {
    if (text.empty()) return Bytes{};
    if (text.size() % 4) return std::nullopt;
    DWORD length = 0;
    const DWORD size = static_cast<DWORD>(text.size());
    if (!CryptStringToBinaryA(text.data(), size, CRYPT_STRING_BASE64, nullptr, &length, nullptr, nullptr)) return std::nullopt;
    Bytes out(length);
    if (!CryptStringToBinaryA(text.data(), size, CRYPT_STRING_BASE64, out.data(), &length, nullptr, nullptr)) return std::nullopt;
    out.resize(length);
    if (ToBase64(out.data(), out.size()) != text) return std::nullopt;
    return out;
}

} // namespace drover
