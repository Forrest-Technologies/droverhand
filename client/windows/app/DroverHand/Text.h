#pragma once

#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace drover {

using Bytes = std::vector<uint8_t>;

std::wstring Wide(std::string_view text);
std::string Narrow(std::wstring_view text);
std::string Lower(std::string_view text);
bool HasControl(std::string_view text);

std::string ToBase64(const uint8_t *data, size_t size);
/** Refuses anything that is not canonical padded base64. */
std::optional<Bytes> FromBase64(std::string_view text);

} // namespace drover
