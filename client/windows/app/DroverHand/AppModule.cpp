#include "pch.h"
#include "Files.h"
#include "Host.h"
#include "Storage.h"
#include "Version.h"
#include "Work.h"

#include <algorithm>
#include <array>
#include <fstream>
#include <map>
#include <set>

#include <commctrl.h>

namespace drover {

namespace comp = winrt::Microsoft::ReactNative::Composition;
using keys = winrt::Windows::System::VirtualKeyModifiers;

REACT_STRUCT(AppBuild)
struct AppBuild {
    REACT_FIELD(version)
    std::string version;
    REACT_FIELD(build)
    std::string build;
};

REACT_STRUCT(SecureStatus)
struct SecureStatus {
    REACT_FIELD(available)
    bool available = false;
    REACT_FIELD(sessionOnly)
    bool sessionOnly = false;
};

REACT_STRUCT(WindowMetrics)
struct WindowMetrics {
    REACT_FIELD(width)
    double width = 0;
    REACT_FIELD(height)
    double height = 0;
    REACT_FIELD(scale)
    double scale = 1;
    REACT_FIELD(fontScale)
    double fontScale = 1;
    REACT_FIELD(densityDpi)
    double densityDpi = USER_DEFAULT_SCREEN_DPI;
};

REACT_STRUCT(WheelEvent)
struct WheelEvent {
    REACT_FIELD(view)
    int view = 0;
    REACT_FIELD(turn)
    int turn = 0;
    REACT_FIELD(sideways)
    bool sideways = false;
    /** The mouse, counted from the corner of the view. */
    REACT_FIELD(x)
    double x = 0;
    REACT_FIELD(y)
    double y = 0;
};

/** A view whose wheel turns are reported. */
struct WatchedView {
    winrt::Microsoft::ReactNative::ComponentView view{nullptr};
    winrt::event_token token;
};

REACT_STRUCT(TransferEvent)
struct TransferEvent {
    REACT_FIELD(ticket)
    std::optional<int> ticket;
    REACT_FIELD(problem)
    std::optional<std::string> problem;
};

/** The open dialogs, the last one in front. Only the UI thread uses it. */
struct OpenDialog {
    int view;
    comp::ComponentView content;
    comp::RootComponentView root;
    /** The content of the window that opened it. */
    comp::RootComponentView opener;
};

namespace {

/** The content of a view's window, or null once the view is taken out of it. View::Root() would crash then. */
comp::RootComponentView RootOf(rn::ComponentView view) noexcept {
    while (view) {
        if (const auto root = view.try_as<comp::RootComponentView>()) return root;
        view = view.Parent();
    }
    return nullptr;
}

/** Gives a window's content the keyboard. React Native only remembers which control had it. */
void TakeKeyboard(const comp::RootComponentView &root) noexcept {
    try {
        // A closed window's content has no island any more.
        const auto host = root ? root.ReactNativeIsland() : nullptr;
        if (const auto island = host ? host.Island() : nullptr) {
            winrt::Microsoft::UI::Input::InputFocusController::GetForIsland(island).TrySetFocus();
        }
    } catch (const winrt::hresult_error &) {
        // Its window is closing.
    }
}

/** Whether a control of this window has the focus. React Native can leave it with one that is gone. */
bool HasFocus(const comp::RootComponentView &root) noexcept {
    auto view = root.GetFocusedComponent();
    while (view && view != root.as<rn::ComponentView>()) view = view.Parent();
    return view != nullptr;
}

/** A dialog without a focus hears no key. It starts so, and is so again when its content changes. */
void FocusContent(const comp::ComponentView &content) noexcept {
    const auto root = RootOf(content);
    if (!root) return;
    if (HasFocus(root)) TakeKeyboard(root);
    else content.TryFocus(Host::Shared().ByKeyboard() ? rn::FocusState::Keyboard : rn::FocusState::Pointer);
}

constexpr char kSecure[] = "secure";
constexpr char kSecureFailed[] = "Secure storage is unavailable.";
constexpr char kClipboard[] = "Clipboard unavailable.";

bool CopyText(HWND owner, const std::wstring &text) {
    // Another program can hold the clipboard for a moment.
    int attempts = text.empty() ? 0 : 5;
    while (attempts && !OpenClipboard(owner)) {
        if (--attempts) Sleep(20);
    }
    if (!attempts) return false;
    const size_t size = (text.size() + 1) * sizeof(wchar_t);
    const HGLOBAL memory = GlobalAlloc(GMEM_MOVEABLE, size);
    bool copied = false;
    if (memory) {
        memcpy(GlobalLock(memory), text.c_str(), size);
        GlobalUnlock(memory);
        EmptyClipboard();
        copied = SetClipboardData(CF_UNICODETEXT, memory);
        // Copied chat text stays on this computer.
        const DWORD no = 0;
        for (const wchar_t *name : {L"CanUploadToCloudClipboard", L"CanIncludeInClipboardHistory"}) {
            const HGLOBAL flag = GlobalAlloc(GMEM_MOVEABLE, sizeof(no));
            if (!flag) continue;
            memcpy(GlobalLock(flag), &no, sizeof(no));
            GlobalUnlock(flag);
            if (!SetClipboardData(RegisterClipboardFormatW(name), flag)) GlobalFree(flag);
        }
        if (!copied) GlobalFree(memory);
    }
    CloseClipboard();
    return copied;
}

/** The size of the app's content in pixels, with the scale React Native divides it by. */
WindowMetrics Measure() {
    const HWND window = Host::Shared().Window();
    RECT content{};
    GetClientRect(window, &content);
    WindowMetrics metrics;
    metrics.width = content.right;
    metrics.height = content.bottom;
    metrics.densityDpi = GetDpiForWindow(window);
    metrics.scale = metrics.densityDpi / USER_DEFAULT_SCREEN_DPI;
    metrics.fontScale = winrt::Windows::UI::ViewManagement::UISettings().TextScaleFactor();
    return metrics;
}

/** Asks before an action. Enter and Esc both choose the button that changes nothing. */
bool Confirm(const std::wstring &title, const std::wstring &detail, const std::wstring &keep, const std::wstring &action) {
    const std::array<TASKDIALOG_BUTTON, 2> buttons{{{IDOK, action.c_str()}, {IDCANCEL, keep.c_str()}}};
    // The question can come from a dialog, which has a window of its own.
    HWND owner = GetForegroundWindow();
    DWORD process = 0;
    GetWindowThreadProcessId(owner, &process);
    TASKDIALOGCONFIG config{};
    config.cbSize = sizeof(config);
    config.hwndParent = process == GetCurrentProcessId() ? owner : Host::Shared().Window();
    config.dwFlags = TDF_ALLOW_DIALOG_CANCELLATION | TDF_POSITION_RELATIVE_TO_WINDOW;
    config.pszWindowTitle = L"DroverHand";
    config.pszMainInstruction = title.c_str();
    config.pszContent = detail.c_str();
    config.cButtons = static_cast<UINT>(buttons.size());
    config.pButtons = buttons.data();
    config.nDefaultButton = IDCANCEL;
    int chosen = IDCANCEL;
    winrt::check_hresult(TaskDialogIndirect(&config, &chosen, nullptr, nullptr));
    return chosen == IDOK;
}

std::string Notices() {
    std::ifstream file(ProgramFolder() / L"THIRD-PARTY-NOTICES.txt", std::ios::binary);
    std::string text((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    if (text.empty()) throw std::runtime_error("Couldn’t read the bundled notices.");
    return text;
}

} // namespace

REACT_MODULE(AppModule, L"Drover")
struct AppModule {
    REACT_INIT(Initialize)
    void Initialize(rn::ReactContext const &context) noexcept {
        context_ = context;
        // After a reload nothing watches the keys of the app before.
        context_.UIDispatcher().Post([] { Host::Shared().WatchKeys({}); });
        Host::Shared().Listen(this, {
            .zoom = [this](int step) { zoomed(step); },
            .resize = [this] { resized(Measure()); },
            .transfer =
                [this](int ticket, std::string problem) {
                    TransferEvent event;
                    if (problem.empty()) event.ticket = ticket;
                    else event.problem = std::move(problem);
                    transferred(event);
                },
            .link = [this] { linked(true); },
            .share = [this] { shared(true); },
            .state = [this] { stateChanged(Host::Shared().State()); },
            .motion = [this] { motionChanged(!winrt::Windows::UI::ViewManagement::UISettings().AnimationsEnabled()); },
            .key = [this](int key) { keyed(key); },
            .text = [this](std::string text) { typed(std::move(text)); },
            .shortcut = [this](int key) { shortcut(key); },
            .refocus = [dialogs = dialogs_] {
                if (dialogs->empty()) return false;
                const auto root = RootOf(dialogs->back().content);
                if (!root || HasFocus(root)) return false;
                FocusContent(dialogs->back().content);
                return true;
            },
            .notice = [this](std::string chat) { noticeOpened(std::move(chat)); },
        });
    }

    ~AppModule() { Host::Shared().Forget(this); }

    REACT_METHOD(CopyText_, L"copyText")
    void CopyText_(std::string text, rn::ReactPromise<void> promise) noexcept {
        context_.UIDispatcher().Post([text = std::move(text), promise] {
            Settle(promise, "clipboard", kClipboard, [&] {
                if (!CopyText(Host::Shared().Window(), Wide(text))) throw std::runtime_error(kClipboard);
            });
        });
    }

    REACT_METHOD(SetLightTheme, L"setLightTheme")
    void SetLightTheme(bool light) noexcept {
        context_.UIDispatcher().Post([light] { Host::Shared().SetLightTheme(light); });
    }

    REACT_METHOD(Build, L"appBuild")
    void Build(rn::ReactPromise<AppBuild> promise) noexcept { promise.Resolve({DROVER_VERSION, DROVER_ARCHITECTURE}); }

    REACT_METHOD(ThirdPartyNotices, L"thirdPartyNotices")
    void ThirdPartyNotices(rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, "notices", "Couldn’t read the bundled notices.", Notices);
    }

    REACT_SYNC_METHOD(ZoomStep, L"zoomStep")
    int ZoomStep() noexcept { return Host::Shared().Zoom(); }

    REACT_SYNC_METHOD(WindowSize, L"windowSize")
    WindowMetrics WindowSize() noexcept { return Measure(); }

    REACT_SYNC_METHOD(Architecture, L"architecture")
    std::string Architecture() noexcept { return DROVER_ARCHITECTURE; }

    REACT_SYNC_METHOD(TakeLink, L"takeLink")
    std::string TakeLink() noexcept { return Host::Shared().TakeLink(); }

    REACT_METHOD(Notify, L"notify")
    void Notify(std::string title, std::string body, bool urgent, std::string chat, std::string portrait) noexcept {
        context_.UIDispatcher().Post([title = Wide(title), body = Wide(body), urgent, chat = std::move(chat), portrait = std::move(portrait)] {
            Host::Shared().Notify(title, body, urgent, std::move(chat), portrait);
        });
    }

    REACT_SYNC_METHOD(State, L"windowState")
    std::string State() noexcept { return Host::Shared().State(); }

    REACT_SYNC_METHOD(Stays, L"runsInBackground")
    bool Stays() noexcept { return Host::Shared().Stays(); }

    REACT_METHOD(SetStays, L"runInBackground")
    void SetStays(bool stays, rn::ReactPromise<void> promise) noexcept {
        context_.UIDispatcher().Post([stays, promise] {
            Settle(promise, "notifications", "Windows could not save this setting.", [&] { Host::Shared().SetStays(stays); });
        });
    }

    REACT_METHOD(HoldKeys, L"holdKeys")
    void HoldKeys(std::vector<int> keys) noexcept {
        context_.UIDispatcher().Post([held = std::set<int>(keys.begin(), keys.end())] { Host::Shared().HoldKeys(held); });
    }

    REACT_METHOD(ClaimKeys, L"claimKeys")
    void ClaimKeys(std::vector<int> keys) noexcept {
        context_.UIDispatcher().Post([claimed = std::set<int>(keys.begin(), keys.end())] { Host::Shared().ClaimKeys(claimed); });
    }

    REACT_METHOD(WatchKeys, L"watchKeys")
    void WatchKeys(std::vector<int> keys) noexcept {
        context_.UIDispatcher().Post([watched = std::set<int>(keys.begin(), keys.end())] { Host::Shared().WatchKeys(watched); });
    }

    /** Gives a dialog the keyboard, and its first control the focus unless one has it. The place is a view of its opener. */
    // React Native shows its views in the same queue, so every view sent before is in place by then.
    REACT_METHOD(ViewsMounted, L"viewsMounted")
    void ViewsMounted(rn::ReactPromise<void> promise) noexcept {
        context_.UIDispatcher().Post([promise] { promise.Resolve(); });
    }

    REACT_METHOD(DialogOpened, L"dialogOpened")
    void DialogOpened(int view, int place) noexcept {
        context_.UIDispatcher().Post([dialogs = dialogs_, context = context_.Handle(), view, place] {
            const auto content = comp::CompositionUIService::ComponentFromReactTag(context, view).try_as<comp::ComponentView>();
            if (!content) return;
            const auto opener = comp::CompositionUIService::ComponentFromReactTag(context, place);
            dialogs->push_back({view, content, RootOf(content), RootOf(opener)});
            FocusContent(content);
        });
    }

    /** Gives the keyboard back to the window that opened the dialog. */
    REACT_METHOD(DialogClosed, L"dialogClosed")
    void DialogClosed(int view) noexcept {
        context_.UIDispatcher().Post([dialogs = dialogs_, view] {
            const auto dialog = std::ranges::find(*dialogs, view, &OpenDialog::view);
            if (dialog == dialogs->end()) return;
            const auto [root, opener] = std::pair(dialog->root, dialog->opener);
            // React closes a dialog before the ones it opened.
            for (auto &other : *dialogs) {
                if (root && other.opener == root) other.opener = opener;
            }
            const bool front = std::next(dialog) == dialogs->end();
            dialogs->erase(dialog);
            DWORD process = 0;
            GetWindowThreadProcessId(GetForegroundWindow(), &process);
            if (front && process == GetCurrentProcessId()) TakeKeyboard(opener);
        });
    }

    /** Reports wheel turns over a view, in any window of the app, until it is called with false. */
    REACT_METHOD(WatchWheel, L"watchWheel")
    void WatchWheel(int view, bool on) noexcept {
        context_.UIDispatcher().Post([watched = watched_, context = context_.Handle(), report = wheeled, view, on] {
            if (const auto old = watched->find(view); old != watched->end()) {
                old->second.view.PointerWheelChanged(old->second.token);
                watched->erase(old);
            }
            const auto found = on ? comp::CompositionUIService::ComponentFromReactTag(context, view) : nullptr;
            if (!found) return;
            const auto token = found.PointerWheelChanged([report, view](const auto &, const comp::Input::PointerRoutedEventArgs &args) {
                const auto point = args.GetCurrentPoint(view);
                const auto turned = point.Properties();
                const auto place = point.Position();
                const bool sideways = turned.IsHorizontalMouseWheel();
                // Shift turns the wheel sideways, and down becomes right, as in other Windows apps.
                const bool shifted = !sideways && (args.KeyModifiers() & keys::Shift) == keys::Shift;
                report({view, shifted ? -turned.MouseWheelDelta() : turned.MouseWheelDelta(), sideways || shifted, place.X, place.Y});
                args.Handled(true);
            });
            watched->emplace(view, WatchedView{found, token});
        });
    }

    REACT_METHOD(Ask, L"confirm")
    void Ask(std::string title, std::string detail, std::string keep, std::string action, rn::ReactPromise<bool> promise) noexcept {
        Dialog([title = Wide(title), detail = Wide(detail), keep = Wide(keep), action = Wide(action), promise] {
            Settle(promise, "confirm", "Windows could not ask this question.", [&] { return Confirm(title, detail, keep, action); });
        });
    }

    REACT_METHOD(Status, L"secureStatus")
    void Status(rn::ReactPromise<SecureStatus> promise) noexcept {
        Answer(promise, kSecure, kSecureFailed, [files = secrets_] { return SecureStatus{files->Works(), false}; });
    }

    REACT_METHOD(Get, L"secureGet")
    void Get(std::string key, rn::ReactPromise<std::optional<std::string>> promise) noexcept {
        Answer(promise, kSecure, kSecureFailed, [files = secrets_, key] { return files->Get(key); });
    }

    REACT_METHOD(Set, L"secureSet")
    void Set(std::string key, std::string value, rn::ReactPromise<void> promise) noexcept {
        Answer(promise, kSecure, kSecureFailed, [files = secrets_, key, value] { files->Set(key, value); });
    }

    REACT_METHOD(Remove, L"secureRemove")
    void Remove(std::string key, rn::ReactPromise<void> promise) noexcept {
        Answer(promise, kSecure, kSecureFailed, [files = secrets_, key] { files->Remove(key); });
    }

    REACT_METHOD(ClearPrefix, L"secureClearPrefix")
    void ClearPrefix(std::string prefix, rn::ReactPromise<void> promise) noexcept {
        Answer(promise, kSecure, kSecureFailed, [files = secrets_, prefix] { files->ClearPrefix(prefix); });
    }

    REACT_EVENT(zoomed, L"droverZoom")
    std::function<void(int)> zoomed;
    REACT_EVENT(resized, L"droverWindow")
    std::function<void(WindowMetrics)> resized;
    REACT_EVENT(transferred, L"droverTransfer")
    std::function<void(TransferEvent)> transferred;
    REACT_EVENT(linked, L"droverLink")
    std::function<void(bool)> linked;
    REACT_EVENT(shared, L"droverShare")
    std::function<void(bool)> shared;
    REACT_EVENT(stateChanged, L"droverState")
    std::function<void(std::string)> stateChanged;
    REACT_EVENT(motionChanged, L"droverMotion")
    std::function<void(bool)> motionChanged;
    REACT_EVENT(wheeled, L"droverWheel")
    std::function<void(WheelEvent)> wheeled;
    REACT_EVENT(keyed, L"droverKey")
    std::function<void(int)> keyed;
    REACT_EVENT(typed, L"droverText")
    std::function<void(std::string)> typed;
    REACT_EVENT(shortcut, L"droverShortcut")
    std::function<void(int)> shortcut;
    REACT_EVENT(noticeOpened, L"droverNotice")
    std::function<void(std::string)> noticeOpened;

private:
    rn::ReactContext context_;
    std::shared_ptr<std::vector<OpenDialog>> dialogs_ = std::make_shared<std::vector<OpenDialog>>();
    std::shared_ptr<std::map<int, WatchedView>> watched_ = std::make_shared<std::map<int, WatchedView>>();
    std::shared_ptr<SecretFiles> secrets_ = std::make_shared<SecretFiles>(DataFolder() / L"Secrets");
};

REACT_MODULE(RunStatusModule, L"DroverRunStatus")
struct RunStatusModule {
    REACT_INIT(Initialize)
    void Initialize(rn::ReactContext const &context) noexcept { context_ = context; }

    REACT_METHOD(Show, L"show")
    void Show(std::string run, std::string state, rn::ReactPromise<void> promise) noexcept {
        Post(promise, [this, run = std::move(run), waiting = state == "waiting"] {
            run_ = run;
            Host::Shared().ShowRun(true, waiting);
        });
    }

    REACT_METHOD(End, L"end")
    void End(std::string run, rn::ReactPromise<void> promise) noexcept {
        Post(promise, [this, run = std::move(run)] {
            if (run_ == run) Host::Shared().ShowRun(false, false);
        });
    }

    REACT_METHOD(Clear, L"clear")
    void Clear(rn::ReactPromise<void> promise) noexcept {
        Post(promise, [] { Host::Shared().ShowRun(false, false); });
    }

private:
    template <class Task> void Post(const rn::ReactPromise<void> &promise, Task task) {
        context_.UIDispatcher().Post([promise, task = std::move(task)] {
            task();
            promise.Resolve();
        });
    }

    rn::ReactContext context_;
    std::string run_;
};

} // namespace drover
