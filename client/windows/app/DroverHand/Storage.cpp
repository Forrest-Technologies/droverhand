#include "pch.h"
#include "Storage.h"
#include "Text.h"

#include <array>
#include <memory>
#include <stdexcept>

#include <bcrypt.h>
#include <dpapi.h>
#include <shlobj.h>

namespace drover {

namespace {

constexpr size_t kMaxFile = 8 * 1024 * 1024;
constexpr char kNotRemoved[] = "Secure storage could not remove this value.";
constexpr char kFailed[] = "Secure storage could not save this value.";

struct FileCloser {
    void operator()(void *file) const noexcept { CloseHandle(file); }
};
using File = std::unique_ptr<void, FileCloser>;

File OpenFile(const std::filesystem::path &path, DWORD access, DWORD disposition) {
    const HANDLE file = CreateFileW(path.c_str(), access, FILE_SHARE_READ, nullptr, disposition, FILE_ATTRIBUTE_NORMAL, nullptr);
    return File(file == INVALID_HANDLE_VALUE ? nullptr : file);
}

struct Blob : DATA_BLOB {
    Blob() : DATA_BLOB{0, nullptr} {}
    ~Blob() {
        if (!pbData) return;
        SecureZeroMemory(pbData, cbData);
        LocalFree(pbData);
    }
};

std::wstring Digest(const std::string &key) {
    std::array<uint8_t, 32> hash{};
    BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0, reinterpret_cast<PUCHAR>(const_cast<char *>(key.data())),
               static_cast<ULONG>(key.size()), hash.data(), static_cast<ULONG>(hash.size()));
    std::wstring out;
    for (const uint8_t byte : hash) {
        out += L"0123456789abcdef"[byte >> 4];
        out += L"0123456789abcdef"[byte & 15];
    }
    return out;
}

} // namespace

std::filesystem::path ProgramFolder() {
    std::wstring path(32768, L'\0');
    path.resize(GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size())));
    return std::filesystem::path(path).parent_path();
}

std::filesystem::path DataFolder() {
    PWSTR found = nullptr;
    const HRESULT result = SHGetKnownFolderPath(FOLDERID_LocalAppData, KF_FLAG_DEFAULT, nullptr, &found);
    const std::filesystem::path root = SUCCEEDED(result) ? found : L"";
    CoTaskMemFree(found);
    if (root.empty()) throw std::runtime_error("Windows did not provide a data folder.");
    // `Drover` still holds the retired client's sign-in, and `DroverHand\Companion` the old companion's.
    return root / L"DroverHand" / L"App";
}

bool WriteWhole(const std::filesystem::path &target, const void *data, size_t size) {
    std::error_code ignored;
    std::filesystem::create_directories(target.parent_path(), ignored);
    auto staged = target;
    // A name of its own, so a person's file beside the target is never replaced.
    staged += L"." + std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64()) + L".new";
    bool whole = true;
    {
        const auto file = OpenFile(staged, GENERIC_WRITE, CREATE_NEW);
        DWORD written = 0;
        if (!file || !WriteFile(file.get(), data, static_cast<DWORD>(size), &written, nullptr) || written != size ||
            !FlushFileBuffers(file.get())) {
            whole = false;
        }
    }
    if (whole && MoveFileExW(staged.c_str(), target.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) return true;
    DeleteFileW(staged.c_str());
    return false;
}

std::filesystem::path SecretFiles::PathOf(const std::string &key) const { return folder_ / (Digest(key) + L".bin"); }

std::optional<std::pair<std::string, std::string>> SecretFiles::Load(const std::filesystem::path &path) const {
    const auto file = OpenFile(path, GENERIC_READ, OPEN_EXISTING);
    LARGE_INTEGER size{};
    if (!file || !GetFileSizeEx(file.get(), &size) || size.QuadPart <= 0 || size.QuadPart > static_cast<LONGLONG>(kMaxFile)) return std::nullopt;
    Bytes sealed(static_cast<size_t>(size.QuadPart));
    DWORD read = 0;
    if (!ReadFile(file.get(), sealed.data(), static_cast<DWORD>(sealed.size()), &read, nullptr) || read != sealed.size()) return std::nullopt;
    DATA_BLOB input{read, sealed.data()};
    Blob plain;
    if (!CryptUnprotectData(&input, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &plain)) return std::nullopt;
    const std::string_view text(reinterpret_cast<const char *>(plain.pbData), plain.cbData);
    const auto split = text.find('\0');
    if (split == std::string_view::npos) return std::nullopt;
    return std::pair{std::string(text.substr(0, split)), std::string(text.substr(split + 1))};
}

std::optional<std::string> SecretFiles::Get(const std::string &key) {
    const std::lock_guard lock(gate_);
    const auto held = Load(PathOf(key));
    if (!held || held->first != key) return std::nullopt;
    return held->second;
}

void SecretFiles::Set(const std::string &key, const std::string &value) {
    if (key.empty() || key.find('\0') != std::string::npos) throw std::runtime_error(kFailed);
    // The key is sealed with its value, so ClearPrefix can find it and file names reveal nothing.
    std::string text = key + '\0' + value;
    DATA_BLOB input{static_cast<DWORD>(text.size()), reinterpret_cast<BYTE *>(text.data())};
    Blob sealed;
    const bool protectedText = CryptProtectData(&input, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &sealed);
    SecureZeroMemory(text.data(), text.size());
    const std::lock_guard lock(gate_);
    if (!protectedText || sealed.cbData > kMaxFile || !WriteWhole(PathOf(key), sealed.pbData, sealed.cbData)) throw std::runtime_error(kFailed);
}

void SecretFiles::Remove(const std::string &key) {
    const std::lock_guard lock(gate_);
    if (!DeleteFileW(PathOf(key).c_str()) && GetLastError() != ERROR_FILE_NOT_FOUND && GetLastError() != ERROR_PATH_NOT_FOUND) {
        throw std::runtime_error(kNotRemoved);
    }
}

void SecretFiles::ClearPrefix(const std::string &prefix) {
    const std::lock_guard lock(gate_);
    std::error_code missing;
    bool failed = false;
    for (const auto &entry : std::filesystem::directory_iterator(folder_, missing)) {
        const auto held = Load(entry.path());
        // A file that opens but cannot be read lost its Windows key, so it holds no usable secret.
        if (!held) failed = failed || !OpenFile(entry.path(), GENERIC_READ, OPEN_EXISTING);
        else if (held->first.starts_with(prefix)) failed = !DeleteFileW(entry.path().c_str()) || failed;
    }
    if (failed) throw std::runtime_error(kNotRemoved);
}

bool SecretFiles::Works() {
    try {
        const std::string key = "drover.probe";
        Set(key, "ok");
        const bool kept = Get(key) == "ok";
        Remove(key);
        return kept;
    } catch (const std::exception &) {
        return false;
    }
}

} // namespace drover
