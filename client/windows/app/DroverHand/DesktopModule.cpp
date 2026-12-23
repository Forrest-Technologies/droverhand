#include "pch.h"
#include "Desktop.h"
#include "Host.h"
#include "Work.h"

namespace drover {

namespace {

constexpr char kDesktop[] = "desktop";
constexpr char kFailed[] = "Desktop control is unavailable.";
// The helper writes its phase first.
constexpr std::string_view kSharing = "{\"phase\":\"sharing\"";

} // namespace

REACT_MODULE(DesktopModule, L"DroverDesktop")
struct DesktopModule {
    REACT_INIT(Initialize)
    void Initialize(rn::ReactContext const &context) noexcept {
        DesktopHelper::Shared().Listen(this, [this, context](std::string line) {
            context.UIDispatcher().Post([sharing = line.starts_with(kSharing)] { Host::Shared().ShowSharing(sharing); });
            changed(std::move(line));
        });
    }

    ~DesktopModule() { DesktopHelper::Shared().Forget(this); }

    REACT_METHOD(Open, L"open")
    void Open(rn::ReactPromise<void> promise) noexcept {
        Answer(promise, kDesktop, kFailed, [] { DesktopHelper::Shared().Open(); });
    }

    REACT_METHOD(Send, L"send")
    void Send(std::string command, rn::ReactPromise<void> promise) noexcept {
        line_->Add([promise, command = std::move(command)] {
            Settle(promise, kDesktop, kFailed, [&] { DesktopHelper::Shared().Send(command); });
        });
    }

    REACT_EVENT(changed, L"droverDesktop")
    std::function<void(std::string)> changed;

private:
    std::shared_ptr<Line> line_ = std::make_shared<Line>();
};

} // namespace drover
