#pragma once

#include <functional>
#include <mutex>
#include <string>

#include <windows.h>
#include <winrt/base.h>

namespace drover {

/** The desktop control program in the Desktop folder. It runs only while this app runs. */
class DesktopHelper {
public:
    static DesktopHelper &Shared();

    /** Receives each state line, and an empty string when the program ends. `busy` means another one runs. Called on another thread. */
    void Listen(const void *owner, std::function<void(std::string)> receive);
    /** Ends the owner's calls and sharing. Waits only for a call that is running. */
    void Forget(const void *owner);
    /** Starts the program unless it already runs. */
    void Open();
    /** Writes one command line. */
    void Send(const std::string &line);
    /** Tells the program to stop sharing and end, without waiting for it. Ends it when it does not. */
    void End();
    /** Ends sharing until the app restarts. React Native reports only its first fatal error, so a later one could go unseen. */
    void Fail();
    /** Asks the program to stop sharing and end, and ends it when it does not. */
    void Close();

private:
    void Read(HANDLE output);

    std::mutex gate_;
    // Held during a call, so the receiver cannot go away under it.
    std::mutex listener_;
    const void *owner_ = nullptr;
    std::function<void(std::string)> receive_;
    winrt::handle process_;
    winrt::handle input_;
    winrt::handle job_;
    bool failed_ = false;
};

} // namespace drover
