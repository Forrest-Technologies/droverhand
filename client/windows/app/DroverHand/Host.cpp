#include "pch.h"
#include "Host.h"
#include "Storage.h"
#include "resource.h"

#include <algorithm>
#include <stdexcept>

#include <commctrl.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <shobjidl.h>
#include <wincodec.h>
#include <wtsapi32.h>
#include <winrt/base.h>

namespace drover {

namespace {

constexpr wchar_t kMutex[] = L"Local\\DroverHandWindowsApp";
constexpr wchar_t kMarker[] = L"DroverHandMainWindow";
constexpr wchar_t kSettings[] = L"Software\\Forrest Technologies\\DroverHand";
constexpr wchar_t kZoom[] = L"WorkspaceZoom";
constexpr wchar_t kStays[] = L"RunsInBackground";
constexpr wchar_t kPlace[] = L"WindowPlace";
constexpr wchar_t kStartup[] = L"Software\\Microsoft\\Windows\\CurrentVersion\\Run";
constexpr wchar_t kProduct[] = L"DroverHand";
// Starts the app without its window. The installer removes the entry that holds it.
constexpr wchar_t kBackground[] = L"--background";
constexpr char kLinkScheme[] = "com.forresttechnologies.drover.client://";
constexpr ULONG_PTR kArguments = 0x44485231;
constexpr UINT kNotice = WM_APP + 1;
constexpr UINT kFirstShow = WM_APP + 2;
constexpr UINT kNoticeId = 1;
constexpr UINT kMenuOpen = 1;
constexpr UINT kMenuQuit = 2;
constexpr UINT_PTR kRunTimer = 1;
constexpr UINT_PTR kSizeTimer = 2;
constexpr UINT_PTR kIconTimer = 3;
constexpr UINT kIconRetryMs = 5000;
constexpr UINT kSizeDelayMs = 50;
constexpr UINT kRunLifetimeMs = 120000;
constexpr size_t kMaxArguments = 64 * 1024;
constexpr size_t kMaxFiles = 20;
// Longer than the wait for desktop control when the app closes.
constexpr int kHandOverAttempts = 80;
constexpr int kTitleReach = 16;
constexpr int kMinZoom = -2;
constexpr int kMaxZoom = 5;

int Down(int key, int flag) { return GetKeyState(key) < 0 ? flag : 0; }

/** Whether a menu of Windows is open. It sends its keys to the window that had the focus before. */
bool InMenu() {
    GUITHREADINFO state{sizeof(state)};
    return GetGUIThreadInfo(GetCurrentThreadId(), &state) && (state.flags & (GUI_INMENUMODE | GUI_POPUPMENUMODE));
}

/** The key of a message with the keys held beside it, as HoldKeys names them. */
int KeyOf(const MSG &message) {
    return static_cast<int>(message.wParam) | Down(VK_SHIFT, kShift) | Down(VK_CONTROL, kControl) | Down(VK_MENU, kAlt);
}

bool WindowsKey() { return GetKeyState(VK_LWIN) < 0 || GetKeyState(VK_RWIN) < 0; }

std::vector<std::wstring> Arguments() {
    int count = 0;
    std::vector<std::wstring> out;
    if (const auto list = CommandLineToArgvW(GetCommandLineW(), &count)) {
        for (int index = 1; index < count; index++) out.emplace_back(list[index]);
        LocalFree(list);
    }
    return out;
}

bool InBackground(const std::vector<std::wstring> &arguments) {
    return std::find(arguments.begin(), arguments.end(), kBackground) != arguments.end();
}

/** A DWORD from the app's settings, or zero. */
DWORD ReadSetting(const wchar_t *name) {
    DWORD value = 0;
    DWORD size = sizeof(value);
    RegGetValueW(HKEY_CURRENT_USER, kSettings, name, RRF_RT_REG_DWORD, nullptr, &value, &size);
    return value;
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

std::wstring ClipboardText(HWND owner) {
    if (!IsClipboardFormatAvailable(CF_UNICODETEXT)) return {};
    // Another program can hold the clipboard for a moment.
    int attempts = 5;
    while (attempts && !OpenClipboard(owner)) {
        if (--attempts) Sleep(20);
    }
    if (!attempts) return {};
    std::wstring text;
    if (const HANDLE data = GetClipboardData(CF_UNICODETEXT)) {
        if (const auto words = static_cast<const wchar_t *>(GlobalLock(data))) {
            text = words;
            GlobalUnlock(data);
        }
    }
    CloseClipboard();
    return text;
}

/** A dialog is a window of its own, and a question in a dialog belongs to that dialog. */
void ShowDialogs(HWND main, BOOL show) {
    ShowOwnedPopups(main, show);
    std::vector<HWND> dialogs;
    EnumThreadWindows(GetCurrentThreadId(), [](HWND window, LPARAM found) -> BOOL {
        reinterpret_cast<std::vector<HWND> *>(found)->push_back(window);
        return TRUE;
    }, reinterpret_cast<LPARAM>(&dialogs));
    for (const HWND dialog : dialogs) {
        if (GetWindow(dialog, GW_OWNER) == main) ShowOwnedPopups(dialog, show);
    }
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
    buttonCreated_ = RegisterWindowMessageW(L"TaskbarButtonCreated");
    SetWindowSubclass(window, OnMessage, 1, reinterpret_cast<DWORD_PTR>(this));
    // Keys go to the content island, so the window procedure never sees them.
    SetWindowsHookExW(WH_GETMESSAGE, OnQueue, nullptr, GetCurrentThreadId());
    DragAcceptFiles(window, TRUE);
    zoom_ = std::clamp(static_cast<int>(ReadSetting(kZoom)), kMinZoom, kMaxZoom);
    stays_ = ReadSetting(kStays) != 0;
    hidden_ = stays_ && InBackground(Arguments());
    reported_ = State();
    WTSRegisterSessionNotification(window, NOTIFY_FOR_THIS_SESSION);
    RestorePlace();
    ClearNotice();
    // React Native shows the window when it starts, at its normal size.
    PostMessageW(window, kFirstShow, 0, 0);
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
    if (message == host->taskbarCreated_) {
        // Explorer started, or restarted and forgot the icon.
        host->notice_ = false;
        host->RetryIcon();
    }
    // A window that opens again has a new button, which knows nothing of a run.
    if (message == host->buttonCreated_ && host->run_ != TBPF_NOPROGRESS) host->PaintRun();
    switch (message) {
    case WM_ACTIVATE:
        // The person is here, so a waiting notice has done its job.
        // The menu of the icon also activates the window, even while it is closed.
        if (LOWORD(word) == WA_INACTIVE || host->hidden_) break;
        // Windows keeps old notifications until the icon goes, and a click does not say which one it was.
        if (!host->noticed_.empty()) host->RemoveIcon();
        host->ClearNotice();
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
        if (!InBackground(arguments)) host->Raise();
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
        if (LOWORD(data) == WM_CONTEXTMENU) host->ShowMenu();
        if (LOWORD(data) == NIN_BALLOONUSERCLICK) {
            const std::lock_guard lock(host->gate_);
            // A click does not say which notification it was, so with several chats the list opens.
            if (!host->noticed_.empty() && host->events_.notice) host->events_.notice(host->noticed_.size() == 1 ? *host->noticed_.begin() : "");
        }
        if (LOWORD(data) == NIN_BALLOONUSERCLICK || LOWORD(data) == NIN_SELECT || LOWORD(data) == NIN_KEYSELECT) host->Raise();
        return 0;
    case kFirstShow:
        if (!host->hidden_ && std::exchange(host->maximize_, false)) ShowWindow(window, SW_MAXIMIZE);
        return 0;
    case WM_WINDOWPOSCHANGING:
        if (host->hidden_) {
            const auto place = reinterpret_cast<WINDOWPOS *>(data);
            place->flags = (place->flags & ~SWP_SHOWWINDOW) | SWP_NOACTIVATE;
        }
        break;
    case WM_CLOSE:
        host->SavePlace();
        if (!host->stays_ || host->quitting_) break;
        host->Hide();
        return 0;
    case WM_ENDSESSION:
        // Signing out of Windows ends the app, so a close that follows is final.
        if (word) {
            host->SavePlace();
            host->quitting_ = true;
        }
        break;
    case WM_WTSSESSION_CHANGE:
        if (word != WTS_SESSION_LOCK && word != WTS_SESSION_UNLOCK) break;
        host->locked_ = word == WTS_SESSION_LOCK;
        host->ReportState();
        break;
    case WM_SETTINGCHANGE:
        if (word == SPI_SETCLIENTAREAANIMATION) {
            const std::lock_guard lock(host->gate_);
            if (host->events_.motion) host->events_.motion();
        }
        break;
    case WM_SIZE:
        host->minimized_ = word == SIZE_MINIMIZED;
        host->ReportState();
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
        if (word == kIconTimer) {
            host->RetryIcon();
            return 0;
        }
        if (word != kRunTimer) break;
        host->ShowRun(false, false);
        return 0;
    case WM_NCDESTROY:
        host->sharing_ = false;
        host->stays_ = false;
        host->ClearNotice();
        WTSUnRegisterSessionNotification(window);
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
    if (code == HC_ACTION && removed == PM_REMOVE && message->message >= WM_KEYFIRST && message->message <= WM_KEYLAST) {
        Shared().lastKey_ = message->time;
        if (InMenu()) {
            if (message->wParam == VK_MENU) Shared().altUsed_ = false;
            return CallNextHookEx(nullptr, code, removed, data);
        }
    }
    if (code == HC_ACTION && removed == PM_REMOVE && (Shared().OnHeldKey(*message) || Shared().OnShortcut(*message))) message->message = WM_NULL;
    if (code == HC_ACTION && removed == PM_REMOVE && message->message == WM_KEYDOWN &&
        (message->wParam == VK_ESCAPE || message->wParam == VK_TAB)) {
        // A question of Windows keeps its focus.
        wchar_t kind[16]{};
        GetClassNameW(GetAncestor(message->hwnd, GA_ROOT), kind, ARRAYSIZE(kind));
        std::function<bool()> refocus;
        {
            // Moving the focus can send this window messages, which take the lock too.
            const std::lock_guard lock(Shared().gate_);
            refocus = Shared().events_.refocus;
        }
        // Tab has then done its work.
        if (refocus && std::wstring_view(kind) != L"#32770" && refocus() && message->wParam == VK_TAB) message->message = WM_NULL;
    }
    if (code == HC_ACTION && removed == PM_REMOVE && message->message == WM_KEYDOWN && GetKeyState(VK_CONTROL) < 0 &&
        GetKeyState(VK_MENU) >= 0 && Shared().OnKey(message->wParam, GetAncestor(message->hwnd, GA_ROOT) == Shared().window_)) {
        message->message = WM_NULL;
    }
    return CallNextHookEx(nullptr, code, removed, data);
}

bool Host::ByKeyboard() const {
    LASTINPUTINFO last{sizeof(last)};
    constexpr DWORD kSame = 100;
    return GetLastInputInfo(&last) && last.dwTime - lastKey_ < kSame;
}

void Host::HoldKeys(std::set<int> keys) {
    held_ = std::move(keys);
    heldText_ = !held_.empty();
    typed_.clear();
    // A question or a menu of Windows can open meanwhile, and keeps its own keys.
    const HWND focus = GetFocus();
    // Another app can be in front. Then the window the next key arrives in is the one.
    heldIn_ = focus ? GetAncestor(focus, GA_ROOT) : nullptr;
}

void Host::ClaimKeys(std::set<int> keys) {
    HoldKeys(std::move(keys));
    heldText_ = false;
}

bool Host::OnHeldKey(const MSG &message) {
    // Windows opens the menu of a window for an Alt key that seems pressed alone.
    if ((message.message == WM_SYSKEYUP || message.message == WM_KEYUP) && message.wParam == VK_MENU && std::exchange(altUsed_, false)) {
        return true;
    }
    if (held_.empty() || message.message < WM_KEYFIRST || message.message > WM_KEYLAST) return false;
    const HWND window = GetAncestor(message.hwnd, GA_ROOT);
    if (!heldIn_) heldIn_ = window;
    if (window != heldIn_) return false;
    const auto send = [this](int key) {
        const std::lock_guard lock(gate_);
        if (events_.key) events_.key(key);
        if (key & kAlt) altUsed_ = true;
        return true;
    };
    const int key = KeyOf(message);
    if (!heldText_) {
        // An input method that is composing gets its keys as VK_PROCESSKEY, so they are never claimed.
        if (message.message != WM_KEYDOWN || !held_.contains(key) || WindowsKey()) return false;
        return send(key | (message.lParam & (1 << 30) ? kRepeat : 0));
    }
    if (message.message == WM_SYSCHAR) {
        if (message.wParam < L' ' || message.wParam == 0x7F || message.wParam > 0xFF) return false;
        return send(static_cast<int>(message.wParam) | kAlt | kCharacter);
    }
    if (message.message == WM_CHAR) {
        const auto character = static_cast<wchar_t>(message.wParam);
        // Ctrl+\ arrives as 0x1C, and the letters before 0x1B are held as keys.
        if ((!character || (character > 0x1A && character < L' ')) && GetKeyState(VK_CONTROL) < 0) {
            return send((character | 0x40) | kControl | kCharacter);
        }
        if (character < L' ' || character == 0x7F) return false;
        // An emoji arrives in two parts.
        typed_.push_back(character);
        if (IS_HIGH_SURROGATE(character)) return true;
        const std::string text = winrt::to_string(std::exchange(typed_, {}));
        const std::lock_guard lock(gate_);
        if (events_.text) events_.text(text);
        return true;
    }
    if (message.message != WM_KEYDOWN && message.message != WM_SYSKEYDOWN) return false;
    if (key == ('V' | kControl)) {
        const std::string text = winrt::to_string(ClipboardText(window_));
        const std::lock_guard lock(gate_);
        if (!text.empty() && events_.text) events_.text(text);
        return true;
    }
    return held_.contains(key) && send(key);
}

bool Host::OnShortcut(const MSG &message) {
    if (message.message != WM_KEYDOWN || !shortcuts_.contains(KeyOf(message)) || WindowsKey() || GetAncestor(message.hwnd, GA_ROOT) != window_) return false;
    const std::lock_guard lock(gate_);
    if (!events_.shortcut) return false;
    events_.shortcut(KeyOf(message));
    return true;
}

bool Host::OnKey(WPARAM key, bool main) {
    switch (key) {
    case VK_OEM_PLUS:
    case VK_ADD:
        SetZoom(zoom_ + 1);
        return true;
    case VK_OEM_MINUS:
        // Ctrl+_ is undo in many programs of a terminal.
        if (heldText_ && GetKeyState(VK_SHIFT) < 0) return false;
        [[fallthrough]];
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
    if (hidden_.exchange(false)) {
        ShowWindow(window_, std::exchange(maximize_, false) ? SW_MAXIMIZE : SW_SHOW);
        ShowDialogs(window_, TRUE);
    }
    if (IsIconic(window_)) ShowWindow(window_, SW_RESTORE);
    SetForegroundWindow(window_);
    ReportState();
}

void Host::Hide() {
    ShowDialogs(window_, FALSE);
    ShowWindow(window_, SW_HIDE);
    hidden_ = true;
    ReportState();
}

void Host::ShowMenu() {
    const HMENU menu = CreatePopupMenu();
    if (!menu) return;
    AppendMenuW(menu, MF_STRING, kMenuOpen, L"Open DroverHand");
    AppendMenuW(menu, MF_STRING, kMenuQuit, L"Quit DroverHand");
    SetMenuDefaultItem(menu, kMenuOpen, FALSE);
    POINT at{};
    GetCursorPos(&at);
    // Without this, the menu stays open when the person clicks elsewhere.
    SetForegroundWindow(window_);
    const UINT chosen = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, at.x, at.y, 0, window_, nullptr);
    DestroyMenu(menu);
    if (chosen == kMenuOpen) Raise();
    if (chosen == kMenuQuit) {
        quitting_ = true;
        PostMessageW(window_, WM_CLOSE, 0, 0);
    }
}

const char *Host::State() const { return hidden_ ? "background" : minimized_ || locked_ ? "inactive" : "active"; }

void Host::ReportState() {
    if (std::exchange(reported_, State()) == State()) return;
    const std::lock_guard lock(gate_);
    if (events_.state) events_.state();
}

void Host::RestorePlace() {
    WINDOWPLACEMENT place{};
    DWORD size = sizeof(place);
    if (RegGetValueW(HKEY_CURRENT_USER, kSettings, kPlace, RRF_RT_REG_BINARY, nullptr, &place, &size) != ERROR_SUCCESS ||
        size != sizeof(place) || place.length != sizeof(place)) {
        return;
    }
    maximize_ = place.showCmd == SW_SHOWMAXIMIZED || (place.showCmd == SW_SHOWMINIMIZED && place.flags & WPF_RESTORETOMAXIMIZED);
    place.showCmd = SW_HIDE;
    place.flags = 0;
    // The display it was on can be gone. The title bar has to be in reach.
    const RECT &saved = place.rcNormalPosition;
    if (!MonitorFromPoint({(saved.left + saved.right) / 2, saved.top + kTitleReach}, MONITOR_DEFAULTTONULL)) return;
    SetWindowPlacement(window_, &place);
}

void Host::SavePlace() const {
    WINDOWPLACEMENT place{sizeof(place)};
    if (hidden_ || !GetWindowPlacement(window_, &place)) return;
    RegSetKeyValueW(HKEY_CURRENT_USER, kSettings, kPlace, REG_BINARY, &place, sizeof(place));
}

bool Host::StartWithWindows(bool start) {
    if (!start) {
        const LSTATUS removed = RegDeleteKeyValueW(HKEY_CURRENT_USER, kStartup, kProduct);
        return removed == ERROR_SUCCESS || removed == ERROR_FILE_NOT_FOUND;
    }
    std::wstring program(32768, L'\0');
    program.resize(GetModuleFileNameW(nullptr, program.data(), static_cast<DWORD>(program.size())));
    const std::wstring command = L"\"" + program + L"\" " + kBackground;
    const auto size = static_cast<DWORD>((command.size() + 1) * sizeof(wchar_t));
    return RegSetKeyValueW(HKEY_CURRENT_USER, kStartup, kProduct, REG_SZ, command.c_str(), size) == ERROR_SUCCESS;
}

void Host::SetStays(bool stays) {
    const DWORD value = stays;
    const bool saved = StartWithWindows(stays) &&
        RegSetKeyValueW(HKEY_CURRENT_USER, kSettings, kStays, REG_DWORD, &value, sizeof(value)) == ERROR_SUCCESS;
    if (!saved) {
        StartWithWindows(stays_);
        throw std::runtime_error("Windows could not save this setting.");
    }
    stays_ = stays;
    ClearNotice();
    if (!stays) ShowRun(false, false);
}

void Host::SetLightTheme(bool light) {
    const BOOL dark = !light;
    DwmSetWindowAttribute(window_, DWMWA_USE_IMMERSIVE_DARK_MODE, &dark, sizeof(dark));
}

void Host::Notify(const std::wstring &title, const std::wstring &body, bool urgent, std::string chat, const std::string &portrait) {
    const HWND front = GetForegroundWindow();
    DWORD process = 0;
    GetWindowThreadProcessId(front, &process);
    // A closed window can still be the one in front.
    if (!hidden_ && (urgent ? front == window_ : process == GetCurrentProcessId())) return;
    if (!chat.empty()) noticed_.insert(std::move(chat));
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
        // A busy taskbar can add the icon and still report a failure. Then only a change succeeds.
        notice_ = Shell_NotifyIconW(NIM_ADD, &icon) || Shell_NotifyIconW(NIM_MODIFY, &icon);
        icon.uVersion = NOTIFYICON_VERSION_4;
        Shell_NotifyIconW(NIM_SETVERSION, &icon);
        // Right after signing in to Windows, the taskbar may not take icons yet.
        if (notice_) {
            unsent_.reset();
            KillTimer(window_, kIconTimer);
        } else {
            if (extra & NIF_INFO) unsent_.emplace(title, body);
            SetTimer(window_, kIconTimer, kIconRetryMs, nullptr);
        }
    } else {
        Shell_NotifyIconW(NIM_MODIFY, &icon);
    }
}

void Host::RetryIcon() {
    if (const auto waiting = unsent_) return ShowIcon(NIF_INFO, waiting->first, waiting->second);
    ClearNotice();
}

void Host::ClearNotice() {
    unsent_.reset();
    if ((sharing_ || stays_) && IsWindow(window_)) return ShowIcon(0, {}, {});
    RemoveIcon();
}

void Host::RemoveIcon() {
    noticed_.clear();
    KillTimer(window_, kIconTimer);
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
    run_ = !active ? TBPF_NOPROGRESS : waiting ? TBPF_PAUSED : TBPF_INDETERMINATE;
    PaintRun();
}

void Host::PaintRun() {
    winrt::com_ptr<ITaskbarList3> taskbar;
    if (FAILED(CoCreateInstance(CLSID_TaskbarList, nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(taskbar.put()))) || FAILED(taskbar->HrInit())) return;
    if (run_ == TBPF_PAUSED) taskbar->SetProgressValue(window_, 1, 1);
    taskbar->SetProgressState(window_, run_);
}

} // namespace drover
