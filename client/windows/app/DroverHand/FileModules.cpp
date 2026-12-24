#include "pch.h"
#include "Files.h"
#include "Host.h"
#include "Storage.h"
#include "Work.h"

#include <atomic>
#include <fstream>

#include <shobjidl_core.h>
#include <winrt/Windows.ApplicationModel.DataTransfer.h>
#include <winrt/Windows.Foundation.Collections.h>
#include <winrt/Windows.Storage.h>

namespace drover {

REACT_STRUCT(FileInfo)
struct FileInfo {
    REACT_FIELD(localId)
    std::string localId;
    REACT_FIELD(name)
    std::string name;
    REACT_FIELD(size)
    double size = 0;
    REACT_FIELD(contentType)
    std::optional<std::string> contentType;
    REACT_FIELD(width)
    std::optional<int> width;
    REACT_FIELD(height)
    std::optional<int> height;
};

REACT_STRUCT(ChosenPages)
struct ChosenPages {
    REACT_FIELD(paths)
    std::vector<std::string> paths;
    REACT_FIELD(others)
    int others = 0;
    REACT_FIELD(closed)
    int closed = 0;
};

REACT_STRUCT(ShareInfo)
struct ShareInfo {
    REACT_FIELD(text)
    std::string text;
    REACT_FIELD(files)
    std::vector<FileInfo> files;
};

namespace {

constexpr char kFiles[] = "files";
constexpr char kSharing[] = "sharing";
constexpr char kUnreadable[] = "The file could not be read.";
constexpr char kUnsaved[] = "The file could not be saved.";
constexpr char kBadShare[] = "Couldn’t read this share. Share it again.";
constexpr char kUnprepared[] = "Couldn’t prepare this file.";
constexpr char kNoShare[] = "Couldn’t open the share window.";
constexpr size_t kMaxShareFiles = 10;
constexpr int64_t kMaxShareFile = 10 * 1024 * 1024;
constexpr int64_t kMaxShareTotal = 32 * 1024 * 1024;

HeldFiles &Held() {
    static HeldFiles files;
    return files;
}

FileInfo Describe(const PickedFile &file) {
    FileInfo info{file.id, file.name, static_cast<double>(file.size)};
    if (!file.contentType.empty()) info.contentType = file.contentType;
    if (file.width > 0 && file.height > 0) {
        info.width = file.width;
        info.height = file.height;
    }
    return info;
}

std::string ReadHeld(const std::string &id, double offset, double length) {
    const auto data = Held().Read(id, static_cast<int64_t>(offset), static_cast<int64_t>(length));
    return ToBase64(data.data(), data.size());
}

} // namespace

REACT_MODULE(FilesModule, L"DroverFiles")
struct FilesModule {
    /** Takes a dropped or pasted file by its ticket, or asks the person to choose one. */
    REACT_METHOD(Pick, L"pick")
    void Pick(int ticket, rn::ReactPromise<std::optional<FileInfo>> promise) noexcept {
        if (ticket) {
            return Answer(promise, kFiles, kUnreadable, [ticket]() -> std::optional<FileInfo> {
                const auto path = Host::Shared().TakeTransfer(ticket);
                if (!path) throw std::runtime_error("The file is no longer available.");
                return Describe(Held().Hold(*path));
            });
        }
        if (choosing_->exchange(true)) return promise.Reject(rn::ReactError{kFiles, "A file choice is already open."});
        Dialog([promise, choosing = choosing_] {
            Settle(promise, kFiles, kUnreadable, []() -> std::optional<FileInfo> {
                const auto path = ChooseFile(Host::Shared().Window());
                if (!path) return std::nullopt;
                return Describe(Held().Hold(*path));
            });
            *choosing = false;
        });
    }

    REACT_METHOD(Read, L"read")
    void Read(std::string id, double offset, double length, rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, kFiles, kUnreadable, [id, offset, length] { return ReadHeld(id, offset, length); });
    }

    REACT_METHOD(Release, L"release")
    void Release(std::string id, rn::ReactPromise<void> promise) noexcept {
        Held().Release(id);
        promise.Resolve();
    }

    /** Resolves to false when the person closes the dialog. */
    REACT_METHOD(Save, L"save")
    void Save(std::string name, std::string encoded, rn::ReactPromise<bool> promise) noexcept {
        if (choosing_->exchange(true)) return promise.Reject(rn::ReactError{kFiles, "A file choice is already open."});
        Dialog([promise, choosing = choosing_, name = std::move(name), encoded = std::move(encoded)] {
            Settle(promise, kFiles, kUnsaved, [&] {
                const auto data = FromBase64(encoded);
                if (!data) throw std::runtime_error(kUnsaved);
                const auto target = ChooseSave(Host::Shared().Window(), name);
                if (!target) return false;
                SaveFile(*target, *data);
                return true;
            });
            *choosing = false;
        });
    }

    REACT_METHOD(PickFolder, L"pickFolder")
    void PickFolder(rn::ReactPromise<std::optional<std::string>> promise) noexcept {
        if (choosing_->exchange(true)) return promise.Reject(rn::ReactError{kFiles, "A file choice is already open."});
        Dialog([promise, choosing = choosing_] {
            Settle(promise, kFiles, "The folder could not be opened.", []() -> std::optional<std::string> {
                const auto path = ChooseFolder(Host::Shared().Window());
                if (!path) return std::nullopt;
                return Narrow(path->wstring());
            });
            *choosing = false;
        });
    }

    /** The pages of a folder the person chooses, each named from that folder on. ReadPage takes a place in this list. */
    REACT_METHOD(PickPages, L"pickPages")
    void PickPages(rn::ReactPromise<std::optional<ChosenPages>> promise) noexcept {
        if (choosing_->exchange(true)) return promise.Reject(rn::ReactError{kFiles, "A file choice is already open."});
        Dialog([promise, choosing = choosing_, pages = pages_] {
            Settle(promise, kFiles, "The folder could not be opened.", [&]() -> std::optional<ChosenPages> {
                const auto folder = ChooseFolder(Host::Shared().Window());
                if (!folder) return std::nullopt;
                const auto whole = LongPath(*folder);
                auto found = PagesIn(whole);
                ChosenPages chosen;
                chosen.others = found.others;
                chosen.closed = found.closed;
                chosen.paths.reserve(found.pages.size());
                for (const auto &page : found.pages) {
                    chosen.paths.push_back(Narrow(folder->filename().wstring() + L"/" + page.lexically_relative(whole).generic_wstring()));
                }
                const std::lock_guard lock(pages->gate);
                pages->files = std::move(found.pages);
                return chosen;
            });
            *choosing = false;
        });
    }

    REACT_METHOD(ReadPage, L"readPage")
    void ReadPage(int place, rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, kFiles, kUnreadable, [pages = pages_, place] {
            std::filesystem::path file;
            {
                const std::lock_guard lock(pages->gate);
                if (place < 0 || static_cast<size_t>(place) >= pages->files.size()) throw std::runtime_error(kUnreadable);
                file = pages->files[static_cast<size_t>(place)];
            }
            const auto data = drover::ReadPage(file);
            return ToBase64(data.data(), data.size());
        });
    }

private:
    struct Pages {
        std::mutex gate;
        std::vector<std::filesystem::path> files;
    };

    std::shared_ptr<Pages> pages_ = std::make_shared<Pages>();
    std::shared_ptr<std::atomic<bool>> choosing_ = std::make_shared<std::atomic<bool>>(false);
};

namespace dt = winrt::Windows::ApplicationModel::DataTransfer;

REACT_MODULE(SharingModule, L"DroverSharing")
struct SharingModule {
    REACT_INIT(Initialize)
    void Initialize(rn::ReactContext const &context) noexcept { context_ = context; }

    REACT_METHOD(TakeShare, L"takeShare")
    void TakeShare(bool accept, rn::ReactPromise<std::optional<ShareInfo>> promise) noexcept {
        const auto paths = Host::Shared().TakeShared();
        if (paths.empty() || !accept) return promise.Resolve(paths.empty() ? std::nullopt : std::optional(ShareInfo{}));
        Answer(promise, kSharing, kBadShare, [paths, serial = serial_, mine = ++*serial_]() -> std::optional<ShareInfo> {
            ShareInfo share;
            int64_t total = 0;
            try {
                if (paths.size() > kMaxShareFiles) throw std::runtime_error(kBadShare);
                for (const auto &path : paths) {
                    share.files.push_back(Describe(Held().Hold(path)));
                    const auto size = static_cast<int64_t>(share.files.back().size);
                    if (size > kMaxShareFile || (total += size) > kMaxShareTotal) throw std::runtime_error(kBadShare);
                }
            } catch (...) {
                Drop(share);
                throw;
            }
            if (*serial == mine) return share;
            Drop(share);
            return std::nullopt;
        });
    }

    REACT_METHOD(CancelRead, L"cancelShareRead")
    void CancelRead() noexcept { ++*serial_; }

    REACT_METHOD(Reset, L"resetShares")
    void Reset() noexcept {
        ++*serial_;
        Host::Shared().TakeShared();
        CancelShare();
    }

    REACT_METHOD(Read, L"read")
    void Read(std::string id, double offset, double length, rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, kSharing, kUnreadable, [id, offset, length] { return ReadHeld(id, offset, length); });
    }

    REACT_METHOD(Release, L"release")
    void Release(std::string id, rn::ReactPromise<void> promise) noexcept {
        Held().Release(id);
        promise.Resolve();
    }

    /** The first piece carries the file's name. JavaScript waits for each piece before it sends the next. */
    REACT_METHOD(WriteShare, L"writeShare")
    void WriteShare(std::optional<std::string> name, std::string chunk, rn::ReactPromise<void> promise) noexcept {
        Settle(promise, kSharing, kUnprepared, [&] {
            if (name) {
                CancelShare();
                const auto folder = TemporaryFolder() / (L"Share " + std::to_wstring(GetTickCount64()));
                std::filesystem::create_directories(folder);
                outgoing_ = folder / SafeName(*name);
            }
            const auto data = FromBase64(chunk);
            std::ofstream file(outgoing_, std::ios::binary | std::ios::app);
            if (outgoing_.empty() || !data || !file.write(reinterpret_cast<const char *>(data->data()), static_cast<std::streamsize>(data->size()))) {
                throw std::runtime_error(kUnprepared);
            }
        });
    }

    REACT_METHOD(ShowShare, L"showShare")
    void ShowShare(std::string, rn::ReactPromise<void> promise) noexcept {
        context_.UIDispatcher().Post([this, promise, path = outgoing_] {
            Settle(promise, kSharing, kNoShare, [&] {
                if (path.empty()) throw std::runtime_error(kNoShare);
                const auto interop = winrt::get_activation_factory<dt::DataTransferManager, IDataTransferManagerInterop>();
                const HWND window = Host::Shared().Window();
                dt::DataTransferManager manager{nullptr};
                winrt::check_hresult(interop->GetForWindow(window, winrt::guid_of<dt::DataTransferManager>(), winrt::put_abi(manager)));
                manager.DataRequested(request_);
                request_ = manager.DataRequested([path](auto const &, dt::DataRequestedEventArgs const &args) -> winrt::fire_and_forget {
                    const auto request = args.Request();
                    const auto deferral = request.GetDeferral();
                    request.Data().Properties().Title(path.filename().wstring());
                    try {
                        const auto file = co_await winrt::Windows::Storage::StorageFile::GetFileFromPathAsync(path.wstring());
                        request.Data().SetStorageItems(winrt::single_threaded_vector<winrt::Windows::Storage::IStorageItem>({file}));
                    } catch (const winrt::hresult_error &) {
                        request.FailWithDisplayText(L"This file is no longer available.");
                    }
                    deferral.Complete();
                });
                winrt::check_hresult(interop->ShowShareUIForWindow(window));
            });
        });
    }

    REACT_METHOD(CancelShare, L"cancelShare")
    void CancelShare() noexcept {
        std::error_code ignored;
        if (!outgoing_.empty()) std::filesystem::remove_all(outgoing_.parent_path(), ignored);
        outgoing_.clear();
    }

private:
    static void Drop(const ShareInfo &share) {
        for (const auto &file : share.files) Held().Release(file.localId);
    }

    rn::ReactContext context_;
    winrt::event_token request_{};
    std::shared_ptr<std::atomic<int>> serial_ = std::make_shared<std::atomic<int>>(0);
    std::filesystem::path outgoing_;
};

} // namespace drover
