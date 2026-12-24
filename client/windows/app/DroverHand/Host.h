#pragma once

#include "Text.h"

#include <filesystem>
#include <functional>
#include <map>
#include <memory>
#include <mutex>

namespace drover {

/** What the window tells the app. Handlers may be called on any thread. */
struct HostEvents {
    std::function<void(int)> zoom;
    std::function<void()> resize;
    std::function<void(int ticket, std::string problem)> transfer;
    /** A link or shared files are ready to take. */
    std::function<void()> link;
    std::function<void()> share;
    std::function<void(int)> notice;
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
    void SetLightTheme(bool light);
    /** Shows a Windows notification, unless the person is in the app. An urgent one also shows over the app's dialogs. */
    void Notify(const std::wstring &title, const std::wstring &body, bool urgent, int ticket, const std::string &portrait);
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
    void Receive(const std::vector<std::wstring> &arguments);
    void Transfer(const std::vector<std::filesystem::path> &files);
    bool PasteFiles();
    void SetZoom(int step);
    void Raise();
    void ShowIcon(UINT extra, const std::wstring &title, const std::wstring &body, HICON portrait = nullptr);

    HWND window_ = nullptr;
    int zoom_ = 0;
    UINT taskbarCreated_ = 0;
    bool notice_ = false;
    int ticket_ = 0;
    bool measuring_ = false;
    bool sharing_ = false;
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
