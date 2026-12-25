#include "pch.h"
#include "Files.h"
#include "Storage.h"

#include <algorithm>
#include <array>
#include <fstream>
#include <stdexcept>

#include <shlwapi.h>
#include <shobjidl.h>
#include <wincodec.h>
#include <winrt/base.h>

namespace drover {

namespace {

constexpr int64_t kChunk = 64 * 1024;
constexpr int kMaxFolderEntries = 1'000'000;
constexpr int64_t kMaxPage = 16 * 1024 * 1024;
constexpr uintmax_t kMaxPages = 256 * 1024 * 1024;
constexpr char kUnreadable[] = "The file could not be read.";
constexpr char kUnsaved[] = "The file could not be saved.";
// Identifies DroverHand to Windows attachment scanning.
constexpr GUID kAttachmentClient{0x5d4c5e0b, 0x2a7e, 0x4b57, {0x9c, 0x1d, 0x7e, 0x40, 0x5a, 0x9b, 0x12, 0xe3}};

std::string ContentType(const std::filesystem::path &path) {
    std::array<wchar_t, 128> type{};
    DWORD size = static_cast<DWORD>(type.size());
    const auto extension = path.extension();
    if (extension.empty() || FAILED(AssocQueryStringW(ASSOCF_NONE, ASSOCSTR_CONTENTTYPE, extension.c_str(), nullptr, type.data(), &size))) return {};
    return Narrow(type.data());
}

std::pair<int, int> PictureSize(const std::filesystem::path &path) {
    winrt::com_ptr<IWICImagingFactory> factory;
    winrt::com_ptr<IWICBitmapDecoder> decoder;
    winrt::com_ptr<IWICBitmapFrameDecode> frame;
    UINT width = 0;
    UINT height = 0;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(factory.put()))) ||
        FAILED(factory->CreateDecoderFromFilename(path.c_str(), nullptr, GENERIC_READ, WICDecodeMetadataCacheOnDemand, decoder.put())) ||
        FAILED(decoder->GetFrame(0, frame.put())) || FAILED(frame->GetSize(&width, &height))) {
        return {};
    }
    return {static_cast<int>(width), static_cast<int>(height)};
}

template <class Dialog> std::optional<std::filesystem::path> Show(Dialog const &dialog, HWND owner, const char *problem) {
    const HRESULT shown = dialog->Show(owner);
    if (shown == HRESULT_FROM_WIN32(ERROR_CANCELLED)) return std::nullopt;
    winrt::com_ptr<IShellItem> item;
    PWSTR path = nullptr;
    if (FAILED(shown) || FAILED(dialog->GetResult(item.put())) || FAILED(item->GetDisplayName(SIGDN_FILESYSPATH, &path))) {
        throw std::runtime_error(problem);
    }
    const std::filesystem::path chosen(path);
    CoTaskMemFree(path);
    return chosen;
}

winrt::com_ptr<IFileOpenDialog> OpenDialog(FILEOPENDIALOGOPTIONS extra) {
    winrt::com_ptr<IFileOpenDialog> dialog;
    winrt::check_hresult(CoCreateInstance(CLSID_FileOpenDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(dialog.put())));
    FILEOPENDIALOGOPTIONS options = 0;
    dialog->GetOptions(&options);
    dialog->SetOptions(options | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR | FOS_DONTADDTORECENT | extra);
    return dialog;
}

} // namespace

PickedFile HeldFiles::Hold(const std::filesystem::path &path) {
    const HANDLE opened = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (opened == INVALID_HANDLE_VALUE) throw std::runtime_error(kUnreadable);
    std::unique_ptr<void, Closer> file(opened);
    LARGE_INTEGER size{};
    if (GetFileType(opened) != FILE_TYPE_DISK || !GetFileSizeEx(opened, &size)) throw std::runtime_error(kUnreadable);
    GUID id{};
    winrt::check_hresult(CoCreateGuid(&id));
    std::array<wchar_t, 40> text{};
    StringFromGUID2(id, text.data(), static_cast<int>(text.size()));
    PickedFile picked{Narrow(std::wstring_view(text.data() + 1, 36)), Narrow(path.filename().wstring()), size.QuadPart, ContentType(path)};
    if (picked.contentType.starts_with("image/")) std::tie(picked.width, picked.height) = PictureSize(path);
    const std::lock_guard lock(gate_);
    files_[picked.id] = std::move(file);
    return picked;
}

Bytes HeldFiles::Read(const std::string &id, int64_t offset, int64_t length) {
    const std::lock_guard lock(gate_);
    const auto found = files_.find(id);
    if (found == files_.end()) throw std::runtime_error("The file is no longer available.");
    if (offset < 0 || length <= 0 || length > kChunk) throw std::runtime_error(kUnreadable);
    LARGE_INTEGER start{};
    start.QuadPart = offset;
    Bytes data(static_cast<size_t>(length));
    DWORD read = 0;
    if (!SetFilePointerEx(found->second.get(), start, nullptr, FILE_BEGIN) ||
        !ReadFile(found->second.get(), data.data(), static_cast<DWORD>(length), &read, nullptr)) {
        throw std::runtime_error(kUnreadable);
    }
    data.resize(read);
    return data;
}

void HeldFiles::Release(const std::string &id) {
    const std::lock_guard lock(gate_);
    files_.erase(id);
}

std::optional<std::filesystem::path> ChooseFile(HWND owner) { return Show(OpenDialog(FOS_FILEMUSTEXIST), owner, kUnreadable); }

std::optional<std::filesystem::path> ChooseFolder(HWND owner) {
    return Show(OpenDialog(FOS_PICKFOLDERS | FOS_PATHMUSTEXIST), owner, "The folder could not be opened.");
}

std::optional<std::filesystem::path> ChooseSave(HWND owner, const std::string &name) {
    winrt::com_ptr<IFileSaveDialog> dialog;
    winrt::check_hresult(CoCreateInstance(CLSID_FileSaveDialog, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(dialog.put())));
    FILEOPENDIALOGOPTIONS options = 0;
    dialog->GetOptions(&options);
    dialog->SetOptions(options | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR | FOS_OVERWRITEPROMPT | FOS_DONTADDTORECENT);
    const auto safe = SafeName(name);
    dialog->SetFileName(safe.c_str());
    if (const auto extension = std::filesystem::path(safe).extension().wstring(); extension.size() > 1) dialog->SetDefaultExtension(extension.c_str() + 1);
    return Show(dialog, owner, kUnsaved);
}

std::filesystem::path LongPath(const std::filesystem::path &path) {
    const auto &text = path.native();
    if (text.starts_with(LR"(\\?\)")) return path;
    if (text.starts_with(LR"(\\)")) return LR"(\\?\UNC\)" + text.substr(2);
    return LR"(\\?\)" + text;
}

PageFolder PagesIn(const std::filesystem::path &folder) {
    PageFolder found;
    int entries = 0;
    uintmax_t size = 0;
    std::vector<std::filesystem::path> folders{folder};
    for (bool first = true; !folders.empty(); first = false) {
        const auto here = std::move(folders.back());
        folders.pop_back();
        std::error_code failed;
        for (std::filesystem::directory_iterator at(here, failed), end; !failed && at != end; at.increment(failed)) {
            if (++entries > kMaxFolderEntries) throw std::runtime_error("This folder holds too many files. Choose a smaller one.");
            std::error_code unknown;
            const auto type = at->symlink_status(unknown).type();
            const auto &path = at->path();
            const bool hidden = path.filename().native().starts_with(L'.');
            if (type == std::filesystem::file_type::directory) {
                if (!hidden) folders.push_back(path);
            } else if (type != std::filesystem::file_type::regular) {
                continue;
            } else if (hidden || _wcsicmp(path.extension().c_str(), L".md") != 0) {
                ++found.others;
            } else {
                const auto length = at->file_size(unknown);
                if (!unknown) size += length;
                if (size > kMaxPages) throw std::runtime_error("The pages in this folder are too large to import at once.");
                found.pages.push_back(path);
            }
        }
        if (failed && first) throw std::runtime_error("The folder could not be opened.");
        if (failed) ++found.closed;
    }
    return found;
}

Bytes ReadPage(const std::filesystem::path &path) {
    const auto name = Narrow(path.filename().native());
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    const auto size = file ? static_cast<int64_t>(file.tellg()) : -1;
    if (size < 0) throw std::runtime_error(name + " could not be read.");
    if (size > kMaxPage) throw std::runtime_error(name + " is too large for a page.");
    Bytes data(static_cast<size_t>(size));
    file.seekg(0);
    if (!file.read(reinterpret_cast<char *>(data.data()), static_cast<std::streamsize>(size))) throw std::runtime_error(name + " could not be read.");
    return data;
}

void SaveFile(const std::filesystem::path &target, const Bytes &data) {
    if (!WriteWhole(target, data.data(), data.size())) throw std::runtime_error(kUnsaved);
    // Windows scans the file and marks that it came from another computer. It deletes a file it blocks.
    winrt::com_ptr<IAttachmentExecute> attachment;
    if (FAILED(CoCreateInstance(CLSID_AttachmentServices, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(attachment.put())))) {
        std::ofstream(target.wstring() + L":Zone.Identifier", std::ios::binary) << "[ZoneTransfer]\r\nZoneId=3\r\n";
        return;
    }
    attachment->SetClientGuid(kAttachmentClient);
    attachment->SetLocalPath(target.c_str());
    attachment->SetSource(L"about:internet");
    if (FAILED(attachment->Save())) throw std::runtime_error("Windows blocked this file.");
}

std::wstring SafeName(const std::string &name) {
    std::wstring out = Wide(name);
    if (const auto split = out.find_last_of(L"/\\"); split != std::wstring::npos) out.erase(0, split + 1);
    std::replace_if(out.begin(), out.end(), [](wchar_t c) { return c < 32 || std::wstring_view(L"<>:\"|?*").find(c) != std::wstring_view::npos; }, L'_');
    while (!out.empty() && (out.back() == L'.' || out.back() == L' ')) out.pop_back();
    if (out.size() > 180) out.erase(0, out.size() - 180);
    std::wstring stem = out.substr(0, out.find(L'.'));
    std::transform(stem.begin(), stem.end(), stem.begin(), [](wchar_t c) { return c >= L'a' && c <= L'z' ? wchar_t(c - 32) : c; });
    const bool numbered = stem.size() == 4 && (stem.starts_with(L"COM") || stem.starts_with(L"LPT")) && stem[3] >= L'1' && stem[3] <= L'9';
    if (numbered || stem == L"CON" || stem == L"PRN" || stem == L"AUX" || stem == L"NUL") out.insert(0, L"_");
    return out.empty() ? L"download" : out;
}

} // namespace drover
