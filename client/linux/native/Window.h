#pragma once

#include "Keys.h"

#include <atomic>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace drover {

/// What the app's window does beyond Basalt's own. Everything runs on the thread of the window,
/// except zoom().
class Window {
public:
    struct Events {
        std::function<void(const KeyPress &press)> key;
        std::function<void(int step)> zoom;
        /// A link that another program opened with this app.
        std::function<void(const std::string &link)> link;
    };

    static Window &shared();
    /// Starts everything once. A later call changes nothing.
    void start(Events events);
    /// The size of the content in steps of 10 %, kept between launches.
    int zoom() const { return zoom_; }
    void holdKeys(int field, const std::vector<std::string> &keys);
    /// Does nothing while the person looks at the window.
    void notify(const std::string &title, const std::string &body, bool urgent);

private:
    struct Parts;
    Window();
    std::atomic<int> zoom_ = 0;
    std::unique_ptr<Parts> parts_;
};

} // namespace drover
