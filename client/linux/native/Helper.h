#pragma once

#include "Reply.h"

#include <functional>
#include <memory>
#include <string>

namespace drover {

/// The desktop control program in the Desktop folder. It runs only while this app runs: it stops
/// sharing and ends when its input closes, which also happens when this app crashes.
/// Everything here runs on the thread of the window.
class DesktopHelper {
public:
    /// Receives each line of the program, and an empty one when it ends. `busy` means that another
    /// program already controls this computer.
    using Receive = std::function<void(const std::string &line)>;

    DesktopHelper(std::string program, std::string version, Receive receive);
    ~DesktopHelper();
    /// Starts the program unless it already runs. Throws std::runtime_error.
    void open();
    /// Writes one command line. Throws std::runtime_error.
    void send(const std::string &line);
    /// Tells the program to stop sharing and end. Ends it when it does not.
    void end();

private:
    struct Run;
    std::string program_;
    std::string version_;
    Receive receive_;
    std::shared_ptr<Run> run_;
};

} // namespace drover
