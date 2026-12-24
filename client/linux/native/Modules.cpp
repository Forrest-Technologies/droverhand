// The native modules that the shared client uses on Linux. They have the names and methods of the
// ones in client/windows/app.
#include "Files.h"
#include "Helper.h"
#include "Network.h"
#include "Secrets.h"
#include "Version.h"
#include "Window.h"

#include "JsRuntimeAccess.h"
#include "PlatformServices.h"

#include <stdexcept>

#include <ReactCommon/TurboModule.h>
#include <folly/dynamic.h>
#include <gio/gio.h>
#include <jsi/JSIDynamic.h>
#include <react/bridging/Bridging.h>

namespace drover {

namespace jsi = facebook::jsi;
namespace react = facebook::react;
using folly::dynamic;

namespace {

constexpr char kFailed[] = "DroverHand could not do that.";
constexpr char kOpenFailed[] = "The request could not be sent.";
constexpr char kSendFailed[] = "The message could not be sent.";
constexpr char kUnsaved[] = "The file could not be saved.";
constexpr char kChoosing[] = "A file choice is already open.";

using Answer = Reply<dynamic>;
using Work = void (*)(const dynamic &given, const Answer &answer);

/// A method that returns a promise. The work runs on the thread of the window, in the order of the
/// calls, and can answer later from any thread.
template <Work work> jsi::Value promised(jsi::Runtime &runtime, react::TurboModule &, const jsi::Value *arguments, size_t count) {
    dynamic given = dynamic::array;
    for (size_t index = 0; index < count; index++) given.push_back(jsi::dynamicFromValue(runtime, arguments[index]));
    react::AsyncPromise<dynamic> promise(runtime, basalt::jsCallInvoker());
    const Answer answer{
        [promise](dynamic value) mutable { promise.resolve(std::move(value)); },
        [promise](const std::string &problem) mutable { promise.reject(react::Error(problem)); },
    };
    basalt::postToUiThread([given = std::move(given), answer] {
        try {
            work(given, answer);
        } catch (const folly::TypeError &) {
            answer.failed(kFailed);
        } catch (const std::runtime_error &problem) {
            answer.failed(problem.what());
        } catch (const std::exception &) {
            answer.failed(kFailed);
        }
    });
    return promise.get(runtime);
}

/// Sends an event to JavaScript, from any thread.
void emit(const char *name, dynamic value) {
    basalt::runOnJsRuntime([name, value = std::move(value)](jsi::Runtime &runtime) {
        const jsi::Value emitter = runtime.global().getProperty(runtime, "__rctDeviceEventEmitter");
        if (!emitter.isObject()) return;
        const jsi::Object target = emitter.asObject(runtime);
        target.getPropertyAsFunction(runtime, "emit")
            .callWithThis(runtime, target, {jsi::String::createFromAscii(runtime, name), jsi::valueFromDynamic(runtime, value)});
    });
}

/// An answer without a value.
Reply<> plain(const Answer &answer) {
    return {[answer] { answer.done(nullptr); }, answer.failed};
}

std::string encode(const std::string &data) {
    const Text text(g_base64_encode(reinterpret_cast<const guchar *>(data.data()), data.size()));
    return text.get();
}

std::string decode(const std::string &text, const char *problem) {
    gsize size = 0;
    const std::unique_ptr<guchar, Free> bytes(g_base64_decode(text.c_str(), &size));
    std::string data(reinterpret_cast<const char *>(bytes.get()), size);
    // GLib skips what it does not know.
    if (encode(data) != text) throw std::runtime_error(problem);
    return data;
}

std::string textOf(const dynamic &object, const char *name) {
    const dynamic &value = object.getDefault(name, "");
    return value.isString() ? value.getString() : "";
}

/// A request carries text or base64, never both.
std::string payload(const dynamic &request, const char *plainName, const char *encodedName, const char *problem) {
    const bool encoded = request.getDefault(encodedName, nullptr).isString();
    if (encoded && request.getDefault(plainName, nullptr).isString()) throw std::runtime_error(problem);
    return encoded ? decode(textOf(request, encodedName), problem) : textOf(request, plainName);
}

Headers headersOf(const dynamic &request) {
    Headers headers;
    const dynamic &given = request.getDefault("headers", dynamic::object);
    for (const auto &[name, value] : given.items()) headers[name.asString()] = value.asString();
    return headers;
}

/// The folder of the program, which also holds what is installed with it.
std::string installed(const char *name) {
    const Text program(g_file_read_link("/proc/self/exe", nullptr));
    const Text folder(program ? g_path_get_dirname(program.get()) : g_strdup("."));
    const Text path(g_build_filename(folder.get(), name, nullptr));
    return path.get();
}

// Drover

void copyText(const dynamic &given, const Answer &answer) {
    basalt::setClipboardText(given.at(0).getString());
    answer.done(nullptr);
}

void build(const dynamic &, const Answer &answer) {
    answer.done(dynamic::object("version", DROVER_VERSION)("build", DROVER_ARCHITECTURE));
}

void notices(const dynamic &, const Answer &answer) {
    char *text = nullptr;
    g_file_get_contents(installed("THIRD-PARTY-NOTICES.txt").c_str(), &text, nullptr, nullptr);
    const Text owned(text);
    if (!text || !*text) throw std::runtime_error("Couldn’t read the bundled notices.");
    answer.done(text);
}

void holdKeys(const dynamic &given, const Answer &answer) {
    std::vector<std::string> keys;
    for (const auto &key : given.at(1)) keys.push_back(key.asString());
    Window::shared().holdKeys(static_cast<int>(given.at(0).asInt()), keys);
    answer.done(nullptr);
}

void notify(const dynamic &given, const Answer &answer) {
    Window::shared().notify(given.at(0).asString(), given.at(1).asString(), given.at(2).asBool());
    answer.done(nullptr);
}

void setLightTheme(const dynamic &, const Answer &answer) {
    // The title bar follows the desktop. GTK has one setting for the bar and for the theme that
    // JavaScript reads as the system's, so changing it here would change the app's "System" choice.
    answer.done(nullptr);
}

void secureStatus(const dynamic &, const Answer &answer) {
    Secrets::shared().status({
        [answer](SecretStatus status) { answer.done(dynamic::object("available", status.available)("sessionOnly", status.sessionOnly)); },
        answer.failed,
    });
}

void secureGet(const dynamic &given, const Answer &answer) {
    Secrets::shared().get(given.at(0).getString(), {
        [answer](std::optional<std::string> value) { answer.done(value ? dynamic(std::move(*value)) : dynamic(nullptr)); },
        answer.failed,
    });
}

void secureSet(const dynamic &given, const Answer &answer) {
    Secrets::shared().set(given.at(0).getString(), given.at(1).getString(), plain(answer));
}

void secureRemove(const dynamic &given, const Answer &answer) { Secrets::shared().remove(given.at(0).getString(), plain(answer)); }

void secureClearPrefix(const dynamic &given, const Answer &answer) { Secrets::shared().clearPrefix(given.at(0).getString(), plain(answer)); }

jsi::Value zoomStep(jsi::Runtime &, react::TurboModule &, const jsi::Value *, size_t) { return Window::shared().zoom(); }

void startWindow() {
    basalt::postToUiThread([] {
        Window::shared().start({
            [](const KeyPress &press) {
                emit("droverKey", dynamic::object("field", press.field)("key", press.key)("ctrlKey", press.ctrl)("shiftKey", press.shift)(
                    "altKey", press.alt)("metaKey", press.super)("repeat", press.repeat));
            },
            [](int step) { emit("droverZoom", step); },
            // React Native's Linking listens for this one.
            [](const std::string &link) { emit("url", dynamic::object("url", link)); },
        });
    });
}

// DroverHttp and DroverSocket

void httpOpen(const dynamic &given, const Answer &answer) {
    const dynamic &request = given.at(0);
    const std::string id = textOf(request, "id");
    std::string method = textOf(request, "method");
    if (method.empty()) method = "GET";
    Http::shared().open({id, textOf(request, "url"), method, headersOf(request), payload(request, "body", "bodyBase64", kOpenFailed)}, {
        [answer, id](HttpHead head) {
            dynamic headers = dynamic::object;
            for (auto &[name, value] : head.headers) headers[name] = value;
            dynamic cookies = dynamic::array;
            for (auto &cookie : head.cookies) cookies.push_back(cookie);
            answer.done(dynamic::object("id", id)("status", head.status)("headers", std::move(headers))("setCookies", std::move(cookies)));
        },
        answer.failed,
    });
}

void httpRead(const dynamic &given, const Answer &answer) {
    Http::shared().read(given.at(0).getString(), {
        [answer](std::optional<std::string> chunk) {
            if (chunk) answer.done(dynamic::object("done", false)("chunk", encode(*chunk)));
            else answer.done(dynamic::object("done", true));
        },
        answer.failed,
    });
}

void httpCancel(const dynamic &given, const Answer &answer) {
    Http::shared().cancel(given.at(0).getString());
    answer.done(nullptr);
}

void socketOpen(const dynamic &given, const Answer &answer) {
    const dynamic &request = given.at(0);
    const std::string id = textOf(request, "id");
    Sockets::shared().open(id, textOf(request, "url"), headersOf(request), {
        [answer, id] { answer.done(dynamic::object("id", id)); },
        answer.failed,
    });
}

void socketSend(const dynamic &given, const Answer &answer) {
    const dynamic &request = given.at(0);
    const bool text = request.getDefault("text", nullptr).isString();
    if (text == request.getDefault("data", nullptr).isString()) throw std::runtime_error(kSendFailed);
    Sockets::shared().send(textOf(request, "id"), {text, payload(request, "text", "data", kSendFailed)}, plain(answer));
}

void socketReceive(const dynamic &given, const Answer &answer) {
    Sockets::shared().receive(given.at(0).getString(), {
        [answer](std::optional<SocketMessage> message) {
            if (!message) answer.done(dynamic::object("done", true));
            else if (message->text) answer.done(dynamic::object("done", false)("text", message->data));
            else answer.done(dynamic::object("done", false)("data", encode(message->data)));
        },
        answer.failed,
    });
}

void socketClose(const dynamic &given, const Answer &answer) {
    Sockets::shared().close(given.at(0).getString());
    answer.done(nullptr);
}

// DroverFiles

/// Asks the person for one path. An empty answer means that the person closed the dialog.
void choose(basalt::FileDialogRequest request, const Answer &answer, std::function<void(const std::string &path)> use) {
    static bool choosing = false;
    if (choosing) throw std::runtime_error(kChoosing);
    choosing = true;
    basalt::showFileDialog(request, [answer, use = std::move(use)](bool canceled, const std::vector<std::string> &paths) {
        basalt::postToUiThread([=] {
            choosing = false;
            try {
                use(canceled || paths.empty() ? "" : paths.front());
            } catch (const std::runtime_error &problem) {
                answer.failed(problem.what());
            }
        });
    });
}

void filesPick(const dynamic &given, const Answer &answer) {
    // Only Windows gives tickets for files that are dropped or pasted.
    if (given.at(0).asInt()) throw std::runtime_error("The file is no longer available.");
    choose({}, answer, [answer](const std::string &path) {
        if (path.empty()) return answer.done(nullptr);
        const PickedFile file = HeldFiles::shared().hold(path);
        dynamic info = dynamic::object("localId", file.id)("name", file.name)("size", file.size);
        if (!file.contentType.empty()) info["contentType"] = file.contentType;
        if (file.width > 0 && file.height > 0) {
            info["width"] = file.width;
            info["height"] = file.height;
        }
        answer.done(std::move(info));
    });
}

void filesRead(const dynamic &given, const Answer &answer) {
    answer.done(encode(HeldFiles::shared().read(given.at(0).getString(), given.at(1).asInt(), given.at(2).asInt())));
}

void filesRelease(const dynamic &given, const Answer &answer) {
    HeldFiles::shared().release(given.at(0).getString());
    answer.done(nullptr);
}

/// Resolves to false when the person closes the dialog.
void filesSave(const dynamic &given, const Answer &answer) {
    basalt::FileDialogRequest request;
    request.kind = basalt::FileDialogRequest::Kind::SaveFile;
    request.defaultPath = safeName(given.at(0).getString());
    choose(request, answer, [answer, data = decode(given.at(1).getString(), kUnsaved)](const std::string &path) {
        if (path.empty()) return answer.done(false);
        saveFile(path, data, {[answer] { answer.done(true); }, answer.failed});
    });
}

void filesPickFolder(const dynamic &, const Answer &answer) {
    basalt::FileDialogRequest request;
    request.kind = basalt::FileDialogRequest::Kind::OpenFolder;
    choose(request, answer, [answer](const std::string &path) { answer.done(path.empty() ? dynamic(nullptr) : dynamic(path)); });
}

// DroverDesktop

DesktopHelper &helper() {
    // Never destroyed. The program ends when its input closes, which the end of this app does.
    static DesktopHelper &shared = *new DesktopHelper(installed("Desktop/DroverHandDesktop"), DROVER_VERSION,
        [](const std::string &line) { emit("droverDesktop", line); });
    return shared;
}

void desktopOpen(const dynamic &, const Answer &answer) {
    helper().open();
    answer.done(nullptr);
}

void desktopSend(const dynamic &given, const Answer &answer) {
    helper().send(given.at(0).getString());
    answer.done(nullptr);
}

struct Method {
    const char *name;
    size_t arguments;
    jsi::Value (*run)(jsi::Runtime &, react::TurboModule &, const jsi::Value *, size_t);
};

class Module : public react::TurboModule {
public:
    Module(const std::string &name, std::shared_ptr<react::CallInvoker> invoker, std::initializer_list<Method> methods)
        : TurboModule(name, std::move(invoker)) {
        for (const auto &method : methods) methodMap_[method.name] = MethodMetadata{method.arguments, method.run};
    }
};

} // namespace

static std::shared_ptr<react::TurboModule> makeModule(const std::string &name, const std::shared_ptr<react::CallInvoker> &invoker) {
    if (name == "Drover") {
        startWindow();
        return std::make_shared<Module>(name, invoker, std::initializer_list<Method>{
            {"copyText", 1, promised<copyText>},
            {"setLightTheme", 1, promised<setLightTheme>},
            {"appBuild", 0, promised<build>},
            {"thirdPartyNotices", 0, promised<notices>},
            {"zoomStep", 0, zoomStep},
            {"holdKeys", 2, promised<holdKeys>},
            {"notify", 3, promised<notify>},
            {"secureStatus", 0, promised<secureStatus>},
            {"secureGet", 1, promised<secureGet>},
            {"secureSet", 2, promised<secureSet>},
            {"secureRemove", 1, promised<secureRemove>},
            {"secureClearPrefix", 1, promised<secureClearPrefix>},
        });
    }
    if (name == "DroverHttp") {
        return std::make_shared<Module>(name, invoker, std::initializer_list<Method>{
            {"open", 1, promised<httpOpen>}, {"read", 1, promised<httpRead>}, {"cancel", 1, promised<httpCancel>}});
    }
    if (name == "DroverSocket") {
        return std::make_shared<Module>(name, invoker, std::initializer_list<Method>{
            {"open", 1, promised<socketOpen>}, {"send", 1, promised<socketSend>}, {"receive", 1, promised<socketReceive>}, {"close", 1, promised<socketClose>}});
    }
    if (name == "DroverFiles") {
        return std::make_shared<Module>(name, invoker, std::initializer_list<Method>{
            {"pick", 1, promised<filesPick>},
            {"read", 3, promised<filesRead>},
            {"release", 1, promised<filesRelease>},
            {"save", 2, promised<filesSave>},
            {"pickFolder", 0, promised<filesPickFolder>},
        });
    }
    if (name == "DroverDesktop") {
        return std::make_shared<Module>(name, invoker, std::initializer_list<Method>{
            {"open", 0, promised<desktopOpen>}, {"send", 1, promised<desktopSend>}});
    }
    return nullptr;
}

} // namespace drover

namespace basalt {

/// Basalt calls this for each module that it does not know itself. CMakeLists.txt names it.
std::shared_ptr<facebook::react::TurboModule> makeDroverTurboModule(
    const std::string &name, const std::shared_ptr<facebook::react::CallInvoker> &invoker) {
    return drover::makeModule(name, invoker);
}

} // namespace basalt
