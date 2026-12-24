#pragma once

#include "Text.h"

#include <filesystem>
#include <map>
#include <memory>
#include <mutex>

namespace drover {

struct PickedFile {
    std::string id;
    std::string name;
    int64_t size = 0;
    std::string contentType;
    int width = 0;
    int height = 0;
};

/** Files a person chose. Each stays open until released, so it cannot be swapped for another. */
class HeldFiles {
public:
    PickedFile Hold(const std::filesystem::path &path);
    Bytes Read(const std::string &id, int64_t offset, int64_t length);
    void Release(const std::string &id);

private:
    struct Closer {
        void operator()(void *file) const noexcept { CloseHandle(file); }
    };
    std::mutex gate_;
    std::map<std::string, std::unique_ptr<void, Closer>> files_;
};

/** These show a system dialog and wait for it, so call them on their own apartment thread. */
std::optional<std::filesystem::path> ChooseFile(HWND owner);
std::optional<std::filesystem::path> ChooseSave(HWND owner, const std::string &name);
std::optional<std::filesystem::path> ChooseFolder(HWND owner);

/** The same path in the form that may be longer than 260 characters. */
std::filesystem::path LongPath(const std::filesystem::path &path);

struct PageFolder {
    std::vector<std::filesystem::path> pages;
    /** Files that are no pages. What is in a folder whose name starts with a dot is not counted. */
    int others = 0;
    /** Folders that Windows did not open. */
    int closed = 0;
};

/** The Markdown files below the folder. Links are left out, so the list names nothing outside it. */
PageFolder PagesIn(const std::filesystem::path &folder);
Bytes ReadPage(const std::filesystem::path &path);

void SaveFile(const std::filesystem::path &target, const Bytes &data);
/** A plain file name. Folders, control characters and reserved device names are removed. */
std::wstring SafeName(const std::string &name);

} // namespace drover
