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

    /** Receives each state line, and an empty string when the program ends. Called on another thread. */
    void Listen(std::function<void(std::string)> receive);
    /** Starts the program unless it already runs. */
    void Open();
    /** Writes one command line. */
    void Send(const std::string &line);
    /** Asks the program to stop sharing and end, and ends it when it does not. */
    void Close();

private:
    void Read(HANDLE output);

    std::mutex gate_;
    std::function<void(std::string)> receive_;
    winrt::handle process_;
    winrt::handle input_;
    winrt::handle job_;
};

} // namespace drover
