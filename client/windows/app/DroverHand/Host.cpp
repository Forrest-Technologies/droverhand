#include "pch.h"
#include "Host.h"
#include "Storage.h"
#include "resource.h"

#include <algorithm>

#include <commctrl.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <shobjidl.h>
#include <wincodec.h>
#include <winrt/base.h>

namespace drover {

namespace {

constexpr wchar_t kMutex[] = L"Local\\DroverHandWindowsApp";
constexpr wchar_t kMarker[] = L"DroverHandMainWindow";
constexpr wchar_t kSettings[] = L"Software\\Forrest Technologies\\DroverHand";
constexpr wchar_t kZoom[] = L"WorkspaceZoom";
constexpr char kLinkScheme[] = "com.forresttechnologies.drover.client://";
constexpr ULONG_PTR kArguments = 0x44485231;
constexpr UINT kNotice = WM_APP + 1;
constexpr UINT kNoticeId = 1;
constexpr UINT_PTR kRunTimer = 1;
constexpr UINT_PTR kSizeTimer = 2;
constexpr UINT kSizeDelayMs = 50;
constexpr UINT kRunLifetimeMs = 120000;
constexpr size_t kMaxArguments = 64 * 1024;
constexpr size_t kMaxFiles = 20;
// Longer than the wait for desktop control when the app closes.
constexpr int kHandOverAttempts = 80;
constexpr int kMinZoom = -2;
constexpr int kMaxZoom = 5;

std::vector<std::wstring> Arguments() {
    int count = 0;
    std::vector<std::wstring> out;
    if (const auto list = CommandLineToArgvW(GetCommandLineW(), &count)) {
        for (int index = 1; index < count; index++) out.emplace_back(list[index]);
        LocalFree(list);
    }
    return out;
}

BOOL CALLBACK FindOpen(HWND window, LPARAM found) {
    if (!GetPropW(window, kMarker)) return TRUE;
    *reinterpret_cast<HWND *>(found) = window;
    return FALSE;
}

std::vector<std::filesystem::path> DroppedFiles(HDROP drop) {
    std::vector<std::filesystem::path> files;
    const UINT count = DragQueryFileW(drop, 0xFFFFFFFF, nullptr, 0);
    for (UINT index = 0; index < count && files.size() <= kMaxFiles; index++) {
        std::wstring path(DragQueryFileW(drop, index, nullptr, 0) + 1, L'\0');
        path.resize(DragQueryFileW(drop, index, path.data(), static_cast<UINT>(path.size())));
        files.emplace_back(std::move(path));
    }
    return files;
}

/** Saves the clipboard picture as PNG. The clipboard must be open. */
std::filesystem::path SavePicture(HBITMAP bitmap) {
    const auto target = TemporaryFolder() / (L"Pasted picture " + std::to_wstring(GetTickCount64()) + L".png");
    winrt::com_ptr<IWICImagingFactory> factory;
    winrt::com_ptr<IWICBitmap> source;
    winrt::com_ptr<IWICStream> stream;
    winrt::com_ptr<IWICBitmapEncoder> encoder;
    winrt::com_ptr<IWICBitmapFrameEncode> frame;
    if (FAILED(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(factory.put()))) ||
        FAILED(factory->CreateBitmapFromHBITMAP(bitmap, nullptr, WICBitmapIgnoreAlpha, source.put())) ||
        FAILED(factory->CreateStream(stream.put())) || FAILED(stream->InitializeFromFilename(target.c_str(), GENERIC_WRITE)) ||
        FAILED(factory->CreateEncoder(GUID_ContainerFormatPng, nullptr, encoder.put())) ||
        FAILED(encoder->Initialize(stream.get(), WICBitmapEncoderNoCache)) || FAILED(encoder->CreateNewFrame(frame.put(), nullptr)) ||
        FAILED(frame->Initialize(nullptr)) || FAILED(frame->WriteSource(source.get(), nullptr)) || FAILED(frame->Commit()) ||
        FAILED(encoder->Commit())) {
        return {};
    }
    return target;
}

} // namespace

std::filesystem::path TemporaryFolder() {
    static const auto folder = [] {
        const auto path = DataFolder() / L"Temporary";
        std::error_code ignored;
        std::filesystem::remove_all(path, ignored);
        std::filesystem::create_directories(path, ignored);
        return path;
    }();
    return folder;
}

Host &Host::Shared() {
    static Host host;
    return host;
}

bool Host::HandOver() {
    // The first app owns the mutex until it exits, including after a crash.
    static const HANDLE lock = CreateMutexW(nullptr, FALSE, kMutex);
    if (!lock) return false;
    std::wstring text;
    for (const auto &argument : Arguments()) text += argument + L'\0';
    COPYDATASTRUCT data{kArguments, static_cast<DWORD>(text.size() * sizeof(wchar_t)), text.data()};
    for (int attempt = 0; attempt < kHandOverAttempts; attempt++) {
        // An app that is closing has no window. This launch then takes its place.
        const DWORD held = WaitForSingleObject(lock, 100);
        if (held == WAIT_OBJECT_0 || held == WAIT_ABANDONED) return false;
        HWND open = nullptr;
        EnumWindows(FindOpen, reinterpret_cast<LPARAM>(&open));
        if (!open) continue;
        DWORD process = 0;
        DWORD_PTR taken = 0;
        GetWindowThreadProcessId(open, &process);
        AllowSetForegroundWindow(process);
        if (SendMessageTimeoutW(open, WM_COPYDATA, 0, reinterpret_cast<LPARAM>(&data), SMTO_ABORTIFHUNG, 5000, &taken) && taken) return true;
        if (GetLastError() == ERROR_TIMEOUT) return true;
    }
    return true;
}

void Host::Attach(HWND window) {
    window_ = window;
    SetPropW(window, kMarker, window);
    taskbarCreated_ = RegisterWindowMessageW(L"TaskbarCreated");
    SetWindowSubclass(window, OnMessage, 1, reinterpret_cast<DWORD_PTR>(this));
    // Keys go to the content island, so the window procedure never sees them.
    SetWindowsHookExW(WH_GETMESSAGE, OnQueue, nullptr, GetCurrentThreadId());
    DragAcceptFiles(window, TRUE);
    DWORD step = 0;
    DWORD size = sizeof(step);
    if (RegGetValueW(HKEY_CURRENT_USER, kSettings, kZoom, RRF_RT_REG_DWORD, nullptr, &step, &size) == ERROR_SUCCESS) {
        zoom_ = std::clamp(static_cast<int>(step), kMinZoom, kMaxZoom);
    }
    Receive(Arguments());
}

void Host::Listen(const void *owner, HostEvents events) {
    const std::lock_guard lock(gate_);
    owner_ = owner;
    events_ = std::move(events);
}

void Host::Forget(const void *owner) {
    const std::lock_guard lock(gate_);
    if (owner_ == owner) events_ = {};
}

LRESULT CALLBACK Host::OnMessage(HWND window, UINT message, WPARAM word, LPARAM data, UINT_PTR, DWORD_PTR context) {
    const auto host = reinterpret_cast<Host *>(context);
    if (message == host->taskbarCreated_ && host->notice_) {
        // Explorer restarted and forgot the icon.
        host->notice_ = false;
        host->ClearNotice();
    }
    switch (message) {
    case WM_ACTIVATE:
        // The person is here, so a waiting notice has done its job.
        if (LOWORD(word) != WA_INACTIVE) host->ClearNotice();
        break;
    case WM_COPYDATA: {
        const auto copied = reinterpret_cast<const COPYDATASTRUCT *>(data);
        if (copied->dwData != kArguments || copied->cbData > kMaxArguments || copied->cbData % sizeof(wchar_t)) break;
        std::vector<std::wstring> arguments;
        std::wstring_view rest(static_cast<const wchar_t *>(copied->lpData), copied->cbData / sizeof(wchar_t));
        while (!rest.empty()) {
            const auto end = rest.find(L'\0');
            arguments.emplace_back(rest.substr(0, end));
            rest = end == std::wstring_view::npos ? std::wstring_view{} : rest.substr(end + 1);
        }
        host->Receive(arguments);
        host->Raise();
        return TRUE;
    }
    case WM_DROPFILES: {
        const auto drop = reinterpret_cast<HDROP>(word);
        const auto files = DroppedFiles(drop);
        DragFinish(drop);
        host->Transfer(files);
        host->Raise();
        return 0;
    }
    case kNotice:
        if (LOWORD(data) == NIN_BALLOONUSERCLICK && host->ticket_) {
            const std::lock_guard lock(host->gate_);
            if (host->events_.notice) host->events_.notice(std::exchange(host->ticket_, 0));
        }
        if (LOWORD(data) == NIN_BALLOONUSERCLICK || LOWORD(data) == NIN_SELECT || LOWORD(data) == NIN_KEYSELECT) host->Raise();
        return 0;
    case WM_SIZE:
        // React Native never hears of a new size. Dragging an edge reports many, so they are gathered.
        if (word != SIZE_MINIMIZED && !std::exchange(host->measuring_, true)) SetTimer(window, kSizeTimer, kSizeDelayMs, nullptr);
        break;
    case WM_TIMER:
        if (word == kSizeTimer) {
            KillTimer(window, kSizeTimer);
            host->measuring_ = false;
            const std::lock_guard lock(host->gate_);
            if (host->events_.resize) host->events_.resize();
            return 0;
        }
        if (word != kRunTimer) break;
        host->ShowRun(false, false);
        return 0;
    case WM_NCDESTROY:
        host->sharing_ = false;
        host->ClearNotice();
        RemovePropW(window, kMarker);
        RemoveWindowSubclass(window, OnMessage, 1);
        break;
    default:
        break;
    }
    return DefSubclassProc(window, message, word, data);
}

LRESULT CALLBACK Host::OnQueue(int code, WPARAM removed, LPARAM data) {
    const auto message = reinterpret_cast<MSG *>(data);
    if (code == HC_ACTION && removed == PM_REMOVE && message->message == WM_KEYDOWN && GetKeyState(VK_CONTROL) < 0 &&
        GetKeyState(VK_MENU) >= 0 && Shared().OnKey(message->wParam, GetAncestor(message->hwnd, GA_ROOT) == Shared().window_)) {
        message->message = WM_NULL;
    }
    return CallNextHookEx(nullptr, code, removed, data);
}

bool Host::OnKey(WPARAM key, bool main) {
    switch (key) {
    case VK_OEM_PLUS:
    case VK_ADD:
        SetZoom(zoom_ + 1);
        return true;
    case VK_OEM_MINUS:
    case VK_SUBTRACT:
        SetZoom(zoom_ - 1);
        return true;
    case '0':
    case VK_NUMPAD0:
        SetZoom(0);
        return true;
    case 'V':
        // A dialog has its own window, and its files would land in the chat behind it.
        return main && PasteFiles();
    default:
        return false;
    }
}

void Host::SetZoom(int step) {
    zoom_ = std::clamp(step, kMinZoom, kMaxZoom);
    const DWORD value = static_cast<DWORD>(zoom_);
    RegSetKeyValueW(HKEY_CURRENT_USER, kSettings, kZoom, REG_DWORD, &value, sizeof(value));
    const std::lock_guard lock(gate_);
    if (events_.zoom) events_.zoom(zoom_);
}

/** Takes files or a picture from the clipboard. Text stays with the focused field. */
bool Host::PasteFiles() {
    if (IsClipboardFormatAvailable(CF_UNICODETEXT)) return false;
    const bool files = IsClipboardFormatAvailable(CF_HDROP);
    if ((!files && !IsClipboardFormatAvailable(CF_BITMAP)) || !OpenClipboard(window_)) return false;
    std::vector<std::filesystem::path> found;
    if (files) {
        if (const auto drop = static_cast<HDROP>(GetClipboardData(CF_HDROP))) found = DroppedFiles(drop);
    } else if (const auto bitmap = static_cast<HBITMAP>(GetClipboardData(CF_BITMAP))) {
        if (auto saved = SavePicture(bitmap); !saved.empty()) found.push_back(std::move(saved));
    }
    CloseClipboard();
    Transfer(found);
    return true;
}

void Host::Transfer(const std::vector<std::filesystem::path> &files) {
    std::error_code ignored;
    const bool folder = std::any_of(files.begin(), files.end(), [&](const auto &file) { return std::filesystem::is_directory(file, ignored); });
    const std::lock_guard lock(gate_);
    if (!events_.transfer) return;
    transfers_.clear();
    if (files.empty()) return events_.transfer(0, "The file could not be read.");
    if (folder) return events_.transfer(0, "Folders can’t be attached. Choose files instead.");
    if (files.size() > 1) return events_.transfer(0, "Add one file at a time.");
    transfers_[++nextTicket_] = files.front();
    events_.transfer(nextTicket_, {});
}

std::optional<std::filesystem::path> Host::TakeTransfer(int ticket) {
    const std::lock_guard lock(gate_);
    auto found = transfers_.extract(ticket);
    if (!found) return std::nullopt;
    return std::move(found.mapped());
}

/** A launch carries either one sign-in link or the files a person sent here. */
void Host::Receive(const std::vector<std::wstring> &arguments) {
    std::vector<std::filesystem::path> files;
    std::string link;
    std::error_code ignored;
    for (const auto &argument : arguments) {
        if (auto text = Narrow(argument); text.starts_with(kLinkScheme)) link = std::move(text);
    }
    for (const auto &argument : arguments) {
        // A web page can start a link, so nothing beside one is opened.
        if (link.empty() && std::filesystem::path(argument).is_absolute() && std::filesystem::is_regular_file(argument, ignored)) files.emplace_back(argument);
    }
    const std::lock_guard lock(gate_);
    if (!link.empty()) {
        link_ = std::move(link);
        if (events_.link) events_.link();
    }
    if (!files.empty()) {
        shared_ = std::move(files);
        if (events_.share) events_.share();
    }
}

std::string Host::TakeLink() {
    const std::lock_guard lock(gate_);
    return std::exchange(link_, {});
}

std::vector<std::filesystem::path> Host::TakeShared() {
    const std::lock_guard lock(gate_);
    return std::exchange(shared_, {});
}

void Host::Raise() {
    if (IsIconic(window_)) ShowWindow(window_, SW_RESTORE);
    SetForegroundWindow(window_);
}

void Host::SetLightTheme(bool light) {
    const BOOL dark = !light;
    DwmSetWindowAttribute(window_, DWMWA_USE_IMMERSIVE_DARK_MODE, &dark, sizeof(dark));
}

void Host::Notify(const std::wstring &title, const std::wstring &body, bool urgent, int ticket, const std::string &portrait) {
    const HWND front = GetForegroundWindow();
    DWORD process = 0;
    GetWindowThreadProcessId(front, &process);
    if (urgent ? front == window_ : process == GetCurrentProcessId()) return;
    ticket_ = urgent ? 0 : ticket;
    HICON head = nullptr;
    if (!portrait.empty()) {
        if (auto png = FromBase64(portrait); png && !png->empty()) {
            head = CreateIconFromResourceEx(png->data(), static_cast<DWORD>(png->size()), TRUE, 0x00030000,
                                            GetSystemMetrics(SM_CXICON), GetSystemMetrics(SM_CYICON), LR_DEFAULTCOLOR);
        }
    }
    ShowIcon(NIF_INFO, title, body, head);
    if (head) DestroyIcon(head);
}

void Host::ShowIcon(UINT extra, const std::wstring &title, const std::wstring &body, HICON portrait) {
    NOTIFYICONDATAW icon{};
    icon.cbSize = sizeof(icon);
    icon.hWnd = window_;
    icon.uID = kNoticeId;
    icon.uCallbackMessage = kNotice;
    icon.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP | NIF_SHOWTIP | extra;
    icon.hIcon = LoadIconW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(IDI_APP));
    icon.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON | NIIF_RESPECT_QUIET_TIME;
    icon.hBalloonIcon = portrait ? portrait : icon.hIcon;
    wcsncpy_s(icon.szTip, sharing_ ? L"DroverHand: bots can use this computer" : L"DroverHand", _TRUNCATE);
    wcsncpy_s(icon.szInfoTitle, title.c_str(), _TRUNCATE);
    wcsncpy_s(icon.szInfo, body.c_str(), _TRUNCATE);
    if (!notice_) {
        notice_ = Shell_NotifyIconW(NIM_ADD, &icon);
        icon.uVersion = NOTIFYICON_VERSION_4;
        Shell_NotifyIconW(NIM_SETVERSION, &icon);
    } else {
        Shell_NotifyIconW(NIM_MODIFY, &icon);
    }
}

void Host::ClearNotice() {
    ticket_ = 0;
    if (sharing_ && IsWindow(window_)) return ShowIcon(0, {}, {});
    if (!std::exchange(notice_, false)) return;
    NOTIFYICONDATAW icon{};
    icon.cbSize = sizeof(icon);
    icon.hWnd = window_;
    icon.uID = kNoticeId;
    Shell_NotifyIconW(NIM_DELETE, &icon);
}

void Host::ShowSharing(bool sharing) {
    if (std::exchange(sharing_, sharing) != sharing) ClearNotice();
}

void Host::ShowRun(bool active, bool waiting) {
    if (active) SetTimer(window_, kRunTimer, kRunLifetimeMs, nullptr);
    else KillTimer(window_, kRunTimer);
    winrt::com_ptr<ITaskbarList3> taskbar;
    if (FAILED(CoCreateInstance(CLSID_TaskbarList, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(taskbar.put()))) || FAILED(taskbar->HrInit())) return;
    if (waiting) taskbar->SetProgressValue(window_, 1, 1);
    taskbar->SetProgressState(window_, !active ? TBPF_NOPROGRESS : waiting ? TBPF_PAUSED : TBPF_INDETERMINATE);
}

} // namespace drover
