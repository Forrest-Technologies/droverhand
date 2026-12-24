#pragma once

#include <filesystem>
#include <mutex>
#include <optional>
#include <string>

namespace drover {

/** The folder that holds DroverHand.exe and the files installed with it. */
std::filesystem::path ProgramFolder();

/** The private folder for this Windows account's DroverHand data. */
std::filesystem::path DataFolder();

/** Replaces a file in one step, so a crash leaves the old contents or the new ones. */
bool WriteWhole(const std::filesystem::path &target, const void *data, size_t size);

/** One file per value, encrypted by Windows for the current account. */
class SecretFiles {
public:
    explicit SecretFiles(std::filesystem::path folder) : folder_(std::move(folder)) {}

    /** Writes, reads and removes a probe. A store that fails must never look like a saved session. */
    bool Works();
    std::optional<std::string> Get(const std::string &key);
    void Set(const std::string &key, const std::string &value);
    void Remove(const std::string &key);
    void ClearPrefix(const std::string &prefix);

private:
    std::filesystem::path PathOf(const std::string &key) const;
    std::optional<std::pair<std::string, std::string>> Load(const std::filesystem::path &file) const;

    std::filesystem::path folder_;
    std::mutex gate_;
};

} // namespace drover
