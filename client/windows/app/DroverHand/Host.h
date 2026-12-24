#pragma once

#include "Text.h"

#include <atomic>
#include <filesystem>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <shobjidl.h>

namespace drover {

/** What HoldKeys adds to a virtual key. */
constexpr int kShift = 0x100;
constexpr int kControl = 0x200;
constexpr int kAlt = 0x400;
constexpr int kCharacter = 0x800;
/** Added to a key from ClaimKeys that was already down. */
constexpr int kRepeat = 0x1000;

/** What the window tells the app. Handlers may be called on any thread. */
struct HostEvents {
    std::function<void(int)> zoom;
    std::function<void()> resize;
    std::function<void(int ticket, std::string problem)> transfer;
    /** A link or shared files are ready to take. */
    std::function<void()> link;
    std::function<void()> share;
    /** The window's state, as Host::State names it. */
    std::function<void()> state;
    /** Windows turned its animations on or off. */
    std::function<void()> motion;
    /** A held or claimed key, as HoldKeys takes them, and text typed or pasted while keys are held. */
    std::function<void(int key)> key;
    std::function<void(std::string text)> text;
    /** A key from WatchKeys. */
    std::function<void(int key)> shortcut;
    /** Escape or Tab is about to arrive in a window of the app. Returns whether a lost focus was found again. */
    std::function<bool()> refocus;
    /** The person opened a notification. The chat is empty when several chats sent one. */
    std::function<void(std::string chat)> notice;
};

/** The app's one top-level window and the Windows services attached to it. */
class Host {
public:
    static Host &Shared();

    /** Sends this launch's link or files to an app that is already open. */
    static bool HandOver();
    void Attach(HWND window);
    HWND Window() const { return window_; }
    void Listen(const void *owner, HostEvents events);
    /** Ends the owner's calls, and waits for one that is running. */
    void Forget(const void *owner);

    int Zoom() const { return zoom_; }
    /**
     * Takes these keys and all typed text from the window that has the focus, before its field does.
     * A key is a virtual key plus kShift, kControl and kAlt, or a character plus kCharacter. No keys gives everything back.
     */
    void HoldKeys(std::set<int> keys);
    /** Takes only these keys, and leaves all other keys and the text to the field. It replaces what HoldKeys took. */
    void ClaimKeys(std::set<int> keys);
    /** Takes these keys, named as in HoldKeys, anywhere in the app's window. A dialog keeps its own keys, and so does a field that claims one. */
    void WatchKeys(std::set<int> keys) { shortcuts_ = std::move(keys); }
    /** Whether the last thing the person used was the keyboard. A focus ring helps only then. */
    bool ByKeyboard() const;
    void SetLightTheme(bool light);
    /** active, inactive while minimized or locked, or background while the window is closed. */
    const char *State() const;
    /** Whether closing the window leaves the app running for its notifications. It then also starts with Windows. */
    bool Stays() const { return stays_; }
    void SetStays(bool stays);
    /** Shows a Windows notification, unless the person is in the app. An urgent one also shows over the app's dialogs. */
    void Notify(const std::wstring &title, const std::wstring &body, bool urgent, std::string chat, const std::string &portrait);
    void ClearNotice();
    /** Keeps an icon beside the clock while bots can use this computer. */
    void ShowSharing(bool sharing);
    /** A quiet taskbar state while a run works or waits. It clears itself when nothing renews it. */
    void ShowRun(bool active, bool waiting);

    /** Returns the link that started the app, once. */
    std::string TakeLink();
    /** Files sent from Explorer or by a second launch, once. */
    std::vector<std::filesystem::path> TakeShared();
    std::optional<std::filesystem::path> TakeTransfer(int ticket);

private:
    static LRESULT CALLBACK OnMessage(HWND, UINT, WPARAM, LPARAM, UINT_PTR, DWORD_PTR);
    static LRESULT CALLBACK OnQueue(int code, WPARAM removed, LPARAM message);
    bool OnKey(WPARAM key, bool main);
    bool OnHeldKey(const MSG &message);
    bool OnShortcut(const MSG &message);
    void Receive(const std::vector<std::wstring> &arguments);
    void Transfer(const std::vector<std::filesystem::path> &files);
    bool PasteFiles();
    void SetZoom(int step);
    void Raise();
    void Hide();
    void ShowMenu();
    void PaintRun();
    void RestorePlace();
    void SavePlace() const;
    void ReportState();
    /** Adds or removes the entry that starts the app with Windows. */
    static bool StartWithWindows(bool start);
    void RemoveIcon();
    /** Adds an icon that the taskbar refused, with the notification it was for. */
    void RetryIcon();
    void ShowIcon(UINT extra, const std::wstring &title, const std::wstring &body, HICON portrait = nullptr);

    HWND window_ = nullptr;
    UINT taskbarCreated_ = 0;
    UINT buttonCreated_ = 0;
    /** What the button in the taskbar says about runs. */
    TBPFLAG run_ = TBPF_NOPROGRESS;
    bool notice_ = false;
    bool measuring_ = false;
    bool sharing_ = false;
    // JavaScript reads these on its own thread.
    std::atomic<int> zoom_ = 0;
    std::atomic<bool> stays_ = false;
    std::atomic<bool> hidden_ = false;
    std::atomic<bool> locked_ = false;
    std::atomic<bool> minimized_ = false;
    bool maximize_ = false;
    bool quitting_ = false;
    std::set<int> held_;
    std::set<int> shortcuts_;
    /** Whether typed text is held too. */
    bool heldText_ = false;
    HWND heldIn_ = nullptr;
    std::wstring typed_;
    /** Whether the Alt key that is down took part in a held key. */
    bool altUsed_ = false;
    DWORD lastKey_ = 0;
    std::string reported_ = "active";
    /** The chats that sent a notification since the person was last here. */
    std::set<std::string> noticed_;
    /** The title and text of a notification that the taskbar did not take yet. */
    std::optional<std::pair<std::wstring, std::wstring>> unsent_;
    std::mutex gate_;
    const void *owner_ = nullptr;
    HostEvents events_;
    std::string link_;
    std::vector<std::filesystem::path> shared_;
    std::map<int, std::filesystem::path> transfers_;
    int nextTicket_ = 0;
};

/** A folder for pasted pictures and outgoing shares. It is emptied at each start. */
std::filesystem::path TemporaryFolder();

} // namespace drover
