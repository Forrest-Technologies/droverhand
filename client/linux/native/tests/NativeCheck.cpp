// Checks the native code that works without React Native. Usage: native_check FOLDER [keyring]
//
// The folder is for the files of the checks and must not exist. "keyring" says that this session has
// an unlocked one. run.sh starts both forms.
#include "../Files.h"
#include "../Helper.h"
#include "../Keys.h"
#include "../Network.h"
#include "../Secrets.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <tuple>

#include <gdk-pixbuf/gdk-pixbuf.h>
#include <libsoup/soup.h>
#include <sys/stat.h>
#include <unistd.h>

using namespace drover;

namespace {

int failures = 0;
std::string folder;

void report(bool good, const char *what, int line) {
    if (good) return;
    failures++;
    std::printf("line %d: %s\n", line, what);
}
#define CHECK(what) report(static_cast<bool>(what), #what, __LINE__)

/// Runs the main loop until something happened.
bool until(const std::function<bool()> &happened, int seconds = 10) {
    const gint64 end = g_get_monotonic_time() + seconds * G_USEC_PER_SEC;
    // Answers can come from another thread, which does not wake the loop.
    const guint tick = g_timeout_add(2, [](gpointer) -> gboolean { return G_SOURCE_CONTINUE; }, nullptr);
    while (!happened() && g_get_monotonic_time() < end) g_main_context_iteration(nullptr, TRUE);
    g_source_remove(tick);
    return happened();
}

void pause(int milliseconds) {
    const gint64 end = g_get_monotonic_time() + milliseconds * 1000;
    until([end] { return g_get_monotonic_time() >= end; });
}

/// One answer that is still to come.
template <class... Result> class Awaited {
public:
    Reply<Result...> reply() {
        return {
            [state = state_](Result... value) {
                state->value.emplace(std::move(value)...);
                state->calls++;
            },
            [state = state_](const std::string &problem) {
                state->problem = problem;
                state->calls++;
            },
        };
    }
    bool answered() const { return state_->calls > 0; }
    /// The problem, or nothing after a good answer.
    std::string problem() {
        CHECK(until([this] { return answered(); }));
        CHECK(state_->calls == 1);
        return state_->problem;
    }
    auto value() {
        const std::string found = problem();
        if (!found.empty()) std::printf("answered: %s\n", found.c_str());
        CHECK(state_->value);
        return state_->value ? std::get<0>(*state_->value) : std::tuple_element_t<0, std::tuple<Result...>>{};
    }

private:
    struct State {
        std::optional<std::tuple<Result...>> value;
        std::string problem;
        std::atomic<int> calls = 0;
    };
    std::shared_ptr<State> state_ = std::make_shared<State>();
};

std::string textOf(const std::string &path) {
    std::ifstream file(path);
    std::ostringstream text;
    text << file.rdbuf();
    return text.str();
}

void write(const std::string &path, const std::string &text) { std::ofstream(path) << text; }

template <class Work> std::string problemOf(Work work) {
    try {
        work();
        return {};
    } catch (const std::runtime_error &problem) {
        return problem.what();
    }
}

// ---------------------------------------------------------------------------------------- network

/// A server on this computer. It answers on the same thread.
class Server {
public:
    Server() : server_(soup_server_new(nullptr, nullptr)) {
        soup_server_add_handler(server_, nullptr, &Server::answer, this, nullptr);
        soup_server_add_websocket_handler(server_, "/socket", nullptr, nullptr, &Server::connected, this, nullptr);
        g_signal_connect(server_, "request-started", G_CALLBACK(+[](SoupServer *, SoupServerMessage *, gpointer self) {
            static_cast<Server *>(self)->asked++;
        }), this);
        if (!soup_server_listen_local(server_, 0, SOUP_SERVER_LISTEN_IPV4_ONLY, nullptr)) throw std::runtime_error("no port");
        GSList *found = soup_server_get_uris(server_);
        port_ = g_uri_get_port(static_cast<GUri *>(found->data));
        g_slist_free_full(found, reinterpret_cast<GDestroyNotify>(g_uri_unref));
    }

    std::string url(const std::string &path, const std::string &scheme = "http") const {
        return scheme + "://127.0.0.1:" + std::to_string(port_) + path;
    }

    int asked = 0;
    int gone = 0;
    /// Where "/away" sends a client.
    std::string away;
    std::string origin = "nothing yet";
    std::string authorization;
    std::vector<SoupServerMessage *> streams;
    std::vector<SoupWebsocketConnection *> sockets;
    int closeCode = 0;

private:
    static void answer(SoupServer *, SoupServerMessage *message, const char *path, GHashTable *, gpointer data) {
        auto *self = static_cast<Server *>(data);
        const std::string wanted = path;
        SoupMessageHeaders *headers = soup_server_message_get_response_headers(message);
        const auto say = [&](int status, const std::string &body) {
            soup_server_message_set_status(message, static_cast<guint>(status), nullptr);
            soup_server_message_set_response(message, "text/plain", SOUP_MEMORY_COPY, body.data(), body.size());
        };
        if (wanted == "/hello") {
            soup_message_headers_append(headers, "Set-Cookie", "one=1; Path=/");
            soup_message_headers_append(headers, "Set-Cookie", "two=2; Path=/, really");
            soup_message_headers_append(headers, "X-Twice", "a");
            soup_message_headers_append(headers, "X-Twice", "b");
            return say(200, "hello");
        }
        if (wanted == "/moved") {
            soup_message_headers_append(headers, "Location", "/hello");
            return say(302, "");
        }
        if (wanted == "/away") {
            soup_message_headers_append(headers, "Location", self->away.c_str());
            return say(302, "");
        }
        if (wanted == "/refused") {
            soup_message_headers_append(headers, "WWW-Authenticate", "Basic realm=\"sample\"");
            return say(401, "no");
        }
        if (wanted == "/echo") {
            SoupMessageBody *body = soup_server_message_get_request_body(message);
            std::string text = std::string(soup_server_message_get_method(message)) + "\n";
            SoupMessageHeadersIter each;
            soup_message_headers_iter_init(&each, soup_server_message_get_request_headers(message));
            const char *name = nullptr;
            const char *value = nullptr;
            while (soup_message_headers_iter_next(&each, &name, &value)) text += std::string(name) + ": " + value + "\n";
            return say(200, text + "\n" + std::string(body->data ? body->data : "", static_cast<size_t>(body->length)));
        }
        if (wanted == "/events" || wanted == "/silent") {
            // The end of the connection, however it comes.
            g_signal_connect(message, "disconnected", G_CALLBACK(+[](SoupServerMessage *ended, gpointer server) {
                static_cast<Server *>(server)->gone++;
                std::erase(static_cast<Server *>(server)->streams, ended);
            }), self);
            if (wanted == "/silent") return soup_server_message_pause(message);
            soup_server_message_set_status(message, 200, nullptr);
            soup_message_headers_set_encoding(headers, SOUP_ENCODING_CHUNKED);
            self->streams.push_back(message);
            return self->push(message, "data: 1\n\n");
        }
        if (wanted == "/broken") {
            soup_server_message_set_status(message, 200, nullptr);
            soup_message_headers_set_content_length(headers, 1000);
            g_signal_connect(message, "wrote-body-data", G_CALLBACK(+[](SoupServerMessage *sent, guint, gpointer) {
                g_socket_shutdown(soup_server_message_get_socket(sent), TRUE, TRUE, nullptr);
            }), nullptr);
            return self->push(message, "only a part");
        }
        say(404, "");
    }

    static void connected(SoupServer *, SoupServerMessage *message, const char *, SoupWebsocketConnection *socket, gpointer data) {
        auto *self = static_cast<Server *>(data);
        SoupMessageHeaders *headers = soup_server_message_get_request_headers(message);
        const char *origin = soup_message_headers_get_one(headers, "Origin");
        const char *authorization = soup_message_headers_get_one(headers, "Authorization");
        self->origin = origin ? origin : "";
        self->authorization = authorization ? authorization : "";
        self->sockets.push_back(SOUP_WEBSOCKET_CONNECTION(g_object_ref(socket)));
        soup_websocket_connection_set_max_incoming_payload_size(socket, 0);
        g_signal_connect(socket, "message", G_CALLBACK(+[](SoupWebsocketConnection *from, gint type, GBytes *bytes, gpointer) {
            soup_websocket_connection_send_message(from, static_cast<SoupWebsocketDataType>(type), bytes);
        }), nullptr);
        g_signal_connect(socket, "closed", G_CALLBACK(+[](SoupWebsocketConnection *ended, gpointer server) {
            static_cast<Server *>(server)->closeCode = soup_websocket_connection_get_close_code(ended);
        }), self);
    }

    SoupServer *server_;
    int port_ = 0;

public:
    void push(SoupServerMessage *message, const std::string &text) {
        soup_message_body_append(soup_server_message_get_response_body(message), SOUP_MEMORY_COPY, text.data(), text.size());
        soup_server_message_unpause(message);
    }
};

Awaited<HttpHead> request(const HttpRequest &given) {
    Awaited<HttpHead> answer;
    Http::shared().open(given, answer.reply());
    return answer;
}

Awaited<std::optional<std::string>> piece(const std::string &id) {
    Awaited<std::optional<std::string>> answer;
    Http::shared().read(id, answer.reply());
    return answer;
}

std::string whole(const std::string &id) {
    std::string text;
    while (const auto part = piece(id).value()) text += *part;
    return text;
}

constexpr char kUnopened[] = "The request could not be opened.";
constexpr char kNoConnection[] = "Couldn’t connect.";
constexpr char kStopped[] = "The request was cancelled.";
constexpr char kNoCall[] = "The call could not be connected. Try again.";

void checkRequests(Server &server) {
    HttpHead head = request({"1", server.url("/hello")}).value();
    CHECK(head.status == 200);
    CHECK(head.headers["content-type"] == "text/plain");
    CHECK(head.headers["x-twice"] == "a, b");
    CHECK((head.cookies == std::vector<std::string>{"one=1; Path=/", "two=2; Path=/, really"}));
    CHECK(!head.headers.contains("set-cookie"));
    CHECK(whole("1") == "hello");
    CHECK(piece("1").problem() == "The response could not be read.");

    // The shared client follows a redirect and answers a refusal itself.
    head = request({"2", server.url("/moved")}).value();
    CHECK(head.status == 302 && head.headers["location"] == "/hello");
    CHECK(whole("2").empty());
    CHECK(request({"3", server.url("/refused")}).value().status == 401);
    CHECK(whole("3") == "no");

    // No cookie of an earlier answer goes out, and nothing can change the request around a header.
    CHECK(request({"4", server.url("/echo?a=%2F"), "post",
                   {{"X-One", "1"}, {"Content-Length", "1"}, {"host", "elsewhere.test"}, {"Transfer-Encoding", "chunked"}, {"Cookie", "mine=1"}},
                   std::string("a\0b", 3)}).value().status == 200);
    std::string echoed = whole("4");
    CHECK(echoed.starts_with("POST\n"));
    CHECK(echoed.ends_with(std::string("\n\na\0b", 5)));
    CHECK(echoed.find("X-One: 1\n") != std::string::npos);
    CHECK(echoed.find("Content-Length: 3\n") != std::string::npos);
    CHECK(echoed.find("Cookie: mine=1\n") != std::string::npos);
    CHECK(echoed.find("elsewhere.test") == std::string::npos);
    CHECK(echoed.find("Transfer-Encoding") == std::string::npos);
    CHECK(echoed.find("one=1") == std::string::npos);
    CHECK(echoed.find("Accept-Encoding") == std::string::npos);

    CHECK(request({"5", server.url("/broken")}).value().status == 200);
    CHECK(piece("5").value() == "only a part");
    CHECK(piece("5").problem() == "The response could not be read.");
}

void checkAddresses(Server &server) {
    const std::vector<std::string> refused = {
        "", "hello", "http://example.test/", "http://localhost.example.test/", "http://127.0.0.2/", "ftp://127.0.0.1/",
        "file:///etc/passwd", "ws://127.0.0.1/", "https://person@example.test/", "https://a:b@example.test/", "https:///path",
        server.url("/a b"), server.url("/hello#part"), server.url("/hello\r\nX: 1"), server.url("/\\hello"),
    };
    for (const auto &url : refused) {
        const std::string problem = request({"no", url}).problem();
        if (problem != kUnopened) std::printf("not refused: %s\n", url.c_str());
        CHECK(problem == kUnopened);
    }
    // These two are allowed. Nothing answers there.
    CHECK(request({"ipv6", "http://[::1]:1/"}).problem() == kNoConnection);
    CHECK(request({"tls", "https://127.0.0.1:1/"}).problem() == kNoConnection);

    CHECK(request({"no", server.url("/hello"), "GET /x"}).problem() == kUnopened);
    CHECK(request({"no", server.url("/hello"), ""}).problem() == kUnopened);
    CHECK(request({"no", server.url("/hello"), "GET", {{"X-One", "1\r\nX-Two: 2"}}}).problem() == kUnopened);
    CHECK(request({"no", server.url("/hello"), "GET", {{"X One", "1"}}}).problem() == kUnopened);
    CHECK(request({"", server.url("/hello")}).problem() == kUnopened);
    CHECK(request({"no", server.url("/echo"), "POST", {}, std::string(64 * 1024 * 1024 + 1, 'a')}).problem() == kUnopened);
}

void checkStreams(Server &server) {
    // Each open chat holds one stream, and an ordinary request still gets through.
    constexpr int kStreams = 12;
    for (int index = 0; index < kStreams; index++) {
        const std::string id = "stream" + std::to_string(index);
        CHECK(request({id, server.url("/events")}).value().status == 200);
        CHECK(piece(id).value() == "data: 1\n\n");
    }
    CHECK(server.streams.size() == kStreams);
    CHECK(request({"beside", server.url("/hello")}).value().status == 200);
    CHECK(whole("beside") == "hello");
    CHECK(request({"stream0", server.url("/hello")}).problem() == kUnopened);

    // A part arrives as soon as the server sends it.
    auto waiting = piece("stream0");
    pause(100);
    CHECK(!waiting.answered());
    server.push(server.streams.front(), "data: 2\n\n");
    CHECK(waiting.value() == "data: 2\n\n");

    // Cancelling ends the connection, so the server stops its work for this chat.
    waiting = piece("stream0");
    Http::shared().cancel("stream0");
    CHECK(waiting.problem() == kStopped);
    for (int index = 1; index < kStreams; index++) Http::shared().cancel("stream" + std::to_string(index));
    CHECK(until([&] {
        // The server notices with its next write.
        for (auto *stream : std::vector(server.streams)) server.push(stream, ": still there\n\n");
        return server.gone == kStreams;
    }));

    auto opening = request({"silent", server.url("/silent")});
    pause(100);
    CHECK(!opening.answered());
    Http::shared().cancel("silent");
    Http::shared().cancel("silent");
    CHECK(opening.problem() == kStopped);
}

void checkSockets(Server &server) {
    Sockets &sockets = Sockets::shared();
    const auto open = [&](const std::string &id, const std::string &url, const Headers &headers = {}) {
        Awaited<> answer;
        sockets.open(id, url, headers, answer.reply());
        return answer.problem();
    };
    const auto send = [&](const std::string &id, const SocketMessage &message) {
        Awaited<> answer;
        sockets.send(id, message, answer.reply());
        return answer.problem();
    };
    const auto receive = [&](const std::string &id) {
        Awaited<std::optional<SocketMessage>> answer;
        sockets.receive(id, answer.reply());
        return answer;
    };
    const std::string url = server.url("/socket", "ws");

    CHECK(open("no", "ws://example.test/socket") == kNoCall);
    CHECK(open("no", server.url("/socket")) == kNoCall);
    CHECK(open("no", server.url("/hello", "ws")) == kNoCall);
    CHECK(open("no", url, {{"X-One", "1\r\nX-Two: 2"}}) == kNoCall);
    CHECK(send("no", {true, "a"}) == kNoCall);
    CHECK(receive("no").problem() == kNoCall);

    // A redirect does not carry the sign-in to another server.
    Server other;
    for (const auto &scheme : {"http", "ws"}) {
        server.away = other.url("/socket", scheme);
        CHECK(open("no", server.url("/away", "ws"), {{"Authorization", "Bearer sample"}, {"Cookie", "mine=1"}}) == kNoCall);
        CHECK(other.asked == 0);
        CHECK(other.authorization.empty());
        sockets.close("no");
    }

    CHECK(open("1", url, {{"Authorization", "Bearer sample"}, {"Origin", "https://example.test"}}).empty());
    CHECK(open("1", url) == kNoCall);
    CHECK(server.origin.empty());
    CHECK(server.authorization == "Bearer sample");
    const std::string binary("\0\xff\x01", 3);
    CHECK(send("1", {true, "größer"}).empty());
    CHECK(send("1", {false, binary}).empty());
    CHECK(send("1", {true, ""}).empty());
    CHECK(send("1", {true, binary}) == kNoCall);
    CHECK(send("1", {false, std::string(1024 * 1024 + 1, 'a')}) == kNoCall);
    auto message = receive("1").value();
    CHECK(message && message->text && message->data == "größer");
    message = receive("1").value();
    CHECK(message && !message->text && message->data == binary);
    message = receive("1").value();
    CHECK(message && message->text && message->data.empty());
    CHECK(send("1", {false, std::string(1024 * 1024, 'a')}).empty());
    message = receive("1").value();
    CHECK(message && message->data.size() == 1024 * 1024);

    auto waiting = receive("1");
    pause(50);
    CHECK(!waiting.answered());
    sockets.close("1");
    sockets.close("1");
    CHECK(waiting.problem() == kStopped);
    CHECK(until([&] { return server.closeCode == SOUP_WEBSOCKET_CLOSE_NORMAL; }));

    // The other side closes, after a last message.
    CHECK(open("2", url).empty());
    soup_websocket_connection_send_text(server.sockets.back(), "last");
    soup_websocket_connection_close(server.sockets.back(), SOUP_WEBSOCKET_CLOSE_NORMAL, nullptr);
    message = receive("2").value();
    CHECK(message && message->data == "last");
    CHECK(!receive("2").value());
    CHECK(send("2", {true, "late"}) == kNoCall);
    sockets.close("2");

    // A message that is too large ends the call and is never handed on.
    CHECK(open("3", url).empty());
    const std::string large(1024 * 1024 + 1, 'a');
    soup_websocket_connection_send_binary(server.sockets.back(), large.data(), large.size());
    CHECK(receive("3").problem() == kNoCall);
    sockets.close("3");

    // Messages that nobody reads do not fill the memory.
    CHECK(open("4", url).empty());
    for (int index = 0; index < 5; index++) soup_websocket_connection_send_binary(server.sockets.back(), large.data(), 1024 * 1024);
    pause(500);
    int read = 0;
    auto next = receive("4");
    while (next.problem().empty() && read < 5) {
        read++;
        next = receive("4");
    }
    CHECK(read == 4);
    sockets.close("4");

    // Neither do messages without any content.
    CHECK(open("5", url).empty());
    for (int index = 0; index < 5000; index++) soup_websocket_connection_send_text(server.sockets.back(), "");
    pause(1000);
    read = 0;
    next = receive("5");
    while (next.problem().empty() && read < 5000) {
        read++;
        next = receive("5");
    }
    CHECK(read == 4096);
    sockets.close("5");
}

// ------------------------------------------------------------------------------------------ files

void checkFiles() {
    HeldFiles &files = HeldFiles::shared();
    const std::string path = folder + "/Notes größer.txt";
    write(path, "first text");
    const PickedFile held = files.hold(path);
    CHECK(held.name == "Notes größer.txt" && held.size == 10 && held.contentType == "text/plain");
    CHECK(held.width == 0 && held.height == 0);

    // Another file under the same name does not take its place.
    write(folder + "/other", "other text");
    CHECK(!rename((folder + "/other").c_str(), path.c_str()));
    CHECK(files.read(held.id, 0, 5) == "first");
    CHECK(files.read(held.id, 6, 65536) == "text");
    CHECK(files.read(held.id, 10, 10).empty());
    CHECK(!problemOf([&] { files.read(held.id, -1, 1); }).empty());
    CHECK(!problemOf([&] { files.read(held.id, 0, 0); }).empty());
    CHECK(!problemOf([&] { files.read(held.id, 0, 65537); }).empty());
    files.release(held.id);
    CHECK(problemOf([&] { files.read(held.id, 0, 1); }) == "The file is no longer available.");

    const Object<GdkPixbuf> picture(gdk_pixbuf_new(GDK_COLORSPACE_RGB, FALSE, 8, 30, 20));
    gdk_pixbuf_fill(picture.get(), 0x336699ff);
    CHECK(gdk_pixbuf_save(picture.get(), (folder + "/picture").c_str(), "png", nullptr, nullptr));
    const PickedFile image = files.hold(folder + "/picture");
    CHECK(image.contentType == "image/png" && image.width == 30 && image.height == 20);
    files.release(image.id);

    CHECK(!mkfifo((folder + "/pipe").c_str(), 0600));
    for (const auto &name : {"/pipe", "/missing", ""}) CHECK(!problemOf([&] { files.hold(folder + name); }).empty());

    CHECK(safeName("report.pdf") == "report.pdf");
    CHECK(safeName("../../etc/passwd") == "passwd");
    CHECK(safeName("C:\\Users\\sample\\notes.txt") == "notes.txt");
    CHECK(safeName("..hidden") == "hidden");
    CHECK(safeName("a\nb\x7f.txt") == "a_b_.txt");
    CHECK(safeName("") == "download" && safeName("folder/") == "download" && safeName(". .") == "download");
    const std::string longName = safeName(std::string("x") + std::string(200, 'y') + "ä" + std::string(176, 'z') + ".pdf");
    CHECK(longName == std::string(176, 'z') + ".pdf");
    CHECK(g_utf8_validate(safeName("bad\xff.txt").c_str(), -1, nullptr));

    Awaited<> saved;
    saveFile(path, std::string("new\0text", 8), saved.reply());
    CHECK(saved.problem().empty());
    CHECK(textOf(path) == std::string("new\0text", 8));

    // What a bot sent is for this account alone, also in the place of a file that was.
    const std::string own = folder + "/own";
    write(own, "old");
    CHECK(!chmod(own.c_str(), 0600));
    for (const auto &target : {own, folder + "/fresh"}) {
        Awaited<> kept;
        saveFile(target, "private", kept.reply());
        CHECK(kept.problem().empty());
        struct stat about{};
        CHECK(!stat(target.c_str(), &about) && (about.st_mode & 0777) == 0600);
    }

    // A failed save leaves the old file.
    const std::string locked = folder + "/locked";
    CHECK(!mkdir(locked.c_str(), 0700));
    write(locked + "/kept", "kept");
    CHECK(!chmod(locked.c_str(), 0500));
    if (geteuid()) {
        Awaited<> refused;
        saveFile(locked + "/kept", "lost", refused.reply());
        CHECK(refused.problem() == "The file could not be saved.");
    }
    CHECK(!chmod(locked.c_str(), 0700));
    CHECK(textOf(locked + "/kept") == "kept");
}

// ------------------------------------------------------------------------------------------- keys

void checkKeys() {
    CHECK(keyName(GDK_KEY_Return) == "Enter" && keyName(GDK_KEY_KP_Enter) == "Enter");
    CHECK(keyName(GDK_KEY_ISO_Left_Tab) == "Tab" && keyName(GDK_KEY_Escape) == "Escape");
    CHECK(keyName(GDK_KEY_Up) == "ArrowUp" && keyName(GDK_KEY_Down) == "ArrowDown");
    CHECK(keyName(GDK_KEY_a).empty());

    const auto with = [](int modifiers) { return static_cast<GdkModifierType>(modifiers); };
    CHECK(zoomOf(GDK_KEY_plus, with(GDK_CONTROL_MASK | GDK_SHIFT_MASK)) == Zoom::In);
    CHECK(zoomOf(GDK_KEY_equal, GDK_CONTROL_MASK) == Zoom::In);
    CHECK(zoomOf(GDK_KEY_minus, GDK_CONTROL_MASK) == Zoom::Out);
    CHECK(zoomOf(GDK_KEY_KP_0, GDK_CONTROL_MASK) == Zoom::Reset);
    CHECK(zoomOf(GDK_KEY_plus, with(0)) == Zoom::None);
    CHECK(zoomOf(GDK_KEY_plus, with(GDK_CONTROL_MASK | GDK_ALT_MASK)) == Zoom::None);
    CHECK(zoomOf(GDK_KEY_a, GDK_CONTROL_MASK) == Zoom::None);

    HeldKeys held;
    held.hold(7, {"Enter", "Ctrl+Shift+Enter"});
    CHECK(held.takes({7, "Enter"}));
    CHECK(!held.takes({8, "Enter"}));
    CHECK(!held.takes({7, "Enter", false, true}));
    CHECK(held.takes({7, "Enter", true, true}));
    CHECK(!held.takes({7, "Tab"}));
    held.hold(7, {});
    CHECK(!held.takes({7, "Enter"}));
}

// ----------------------------------------------------------------------------------------- helper

/// A shell script in the place of the desktop control program.
std::string program(const std::string &name, const std::string &text) {
    const std::string path = folder + "/" + name;
    write(path, "#!/bin/sh\n" + text);
    chmod(path.c_str(), 0700);
    return path;
}

bool runs(const std::string &file) {
    const std::string id = textOf(folder + "/" + file);
    return !id.empty() && !kill(std::atoi(id.c_str()), 0);
}

void checkHelper() {
    std::vector<std::string> said;
    const auto listen = [&said](const std::string &line) { said.push_back(line); };
    const auto ended = [&said] { return !said.empty() && (said.back().empty() || said.back() == "busy"); };
    using Lines = std::vector<std::string>;

    {
        DesktopHelper helper(program("talks", "echo \"version $1\"\nwhile read -r line; do echo \"got $line\"; done\n"), "1.2.3", listen);
        CHECK(problemOf([&] { helper.send("early"); }) == "Desktop control stopped. Try again.");
        helper.end();
        // It can start again after an end.
        for (int round = 0; round < 2; round++) {
            said.clear();
            helper.open();
            helper.open();
            helper.send("one");
            helper.send("two");
            CHECK(until([&] { return said.size() == 3; }));
            helper.end();
            CHECK(problemOf([&] { helper.send("late"); }) == "Desktop control stopped. Try again.");
            CHECK(until(ended));
            CHECK((said == Lines{"version 1.2.3", "got one", "got two", ""}));
        }
    }
    {
        said.clear();
        DesktopHelper helper(program("busy", "exit 3\n"), "1", listen);
        helper.open();
        CHECK(until(ended));
        CHECK(said == Lines{"busy"});
        // A program that ended while the app was writing is no signal that ends the app.
        CHECK(!problemOf([&] { helper.send("late"); }).empty());
    }
    {
        // It ignores that it should end, and so does what it started.
        said.clear();
        DesktopHelper helper(program("hangs", "trap '' TERM\necho $$ > \"$0.id\"\nsleep 600 &\necho $! > \"$0.child\"\necho ready\nwhile :; do sleep 1; done\n"), "1", listen);
        helper.open();
        CHECK(until([&] { return !said.empty(); }));
        CHECK(runs("hangs.id") && runs("hangs.child"));
        helper.end();
        CHECK(until(ended, 12));
        CHECK(until([] { return !runs("hangs.id") && !runs("hangs.child"); }));
    }
    {
        // It does not read. The window must not wait for it.
        said.clear();
        DesktopHelper helper(program("deaf", "echo ready\nexec sleep 600\n"), "1", listen);
        helper.open();
        CHECK(until([&] { return !said.empty(); }));
        const gint64 start = g_get_monotonic_time();
        std::string problem;
        for (int count = 0; count < 100 && problem.empty(); count++) problem = problemOf([&] { helper.send(std::string(4096, 'a')); });
        CHECK(problem == "Desktop control stopped. Try again.");
        CHECK(g_get_monotonic_time() - start < G_USEC_PER_SEC);
        CHECK(until(ended, 12));
    }
    {
        said.clear();
        {
            DesktopHelper helper(program("closed", "echo ready\ncat > /dev/null\ntouch \"$0.done\"\n"), "1", listen);
            helper.open();
            CHECK(until([&] { return !said.empty(); }));
        }
        CHECK(until([] { return !access((folder + "/closed.done").c_str(), F_OK); }));
        CHECK(said == Lines{"ready"});
    }
    DesktopHelper missing(folder + "/nothing", "1", listen);
    CHECK(problemOf([&] { missing.open(); }) == "Desktop control could not start. Reinstall DroverHand.");
}

// ---------------------------------------------------------------------------------------- secrets

void lockKeyring() {
    const Object<GDBusConnection> bus(g_bus_get_sync(G_BUS_TYPE_SESSION, nullptr, nullptr));
    GVariantBuilder all;
    g_variant_builder_init(&all, G_VARIANT_TYPE("ao"));
    g_variant_builder_add(&all, "o", "/org/freedesktop/secrets/aliases/default");
    GVariant *answer = g_dbus_connection_call_sync(bus.get(), "org.freedesktop.secrets", "/org/freedesktop/secrets", "org.freedesktop.Secret.Service", "Lock",
                                                   g_variant_new("(ao)", &all), G_VARIANT_TYPE("(aoo)"), G_DBUS_CALL_FLAGS_NONE, 5000, nullptr, nullptr);
    CHECK(answer);
    if (!answer) return;
    GVariant *locked = g_variant_get_child_value(answer, 0);
    CHECK(g_variant_n_children(locked) == 1);
    g_variant_unref(locked);
    g_variant_unref(answer);
}

void checkSecrets(bool keyring) {
    Secrets &secrets = Secrets::shared();
    const auto get = [&](const std::string &key) {
        Awaited<std::optional<std::string>> answer;
        secrets.get(key, answer.reply());
        return answer.value();
    };
    const auto done = [](auto call) {
        Awaited<> answer;
        call(answer.reply());
        CHECK(answer.problem().empty());
    };
    Awaited<SecretStatus> status;
    secrets.status(status.reply());
    CHECK(status.value().available == keyring);
    CHECK(status.value().sessionOnly == !keyring);

    CHECK(!get("a.one"));
    done([&](Reply<> reply) { secrets.remove("a.one", std::move(reply)); });
    done([&](Reply<> reply) { secrets.set("a.one", "größer \"1\"", std::move(reply)); });
    done([&](Reply<> reply) { secrets.set("a.two", "", std::move(reply)); });
    done([&](Reply<> reply) { secrets.set("b.one", "old", std::move(reply)); });
    done([&](Reply<> reply) { secrets.set("b.one", "new", std::move(reply)); });
    CHECK(get("a.one") == "größer \"1\"");
    CHECK(get("a.two") == "");
    CHECK(get("b.one") == "new");
    done([&](Reply<> reply) { secrets.clearPrefix("a.", std::move(reply)); });
    CHECK(!get("a.one") && !get("a.two"));
    CHECK(get("b.one") == "new");
    done([&](Reply<> reply) { secrets.remove("b.one", std::move(reply)); });
    CHECK(!get("b.one"));
    if (!keyring) return;

    // Nothing can ask for the password here, which is the same as a person who refuses it. The app
    // must not take that for an account that never signed in.
    done([&](Reply<> reply) { secrets.set("c.one", "kept", std::move(reply)); });
    lockKeyring();
    Awaited<std::optional<std::string>> refused;
    secrets.get("c.one", refused.reply());
    CHECK(refused.problem() == "Secure storage is unavailable.");
    CHECK(!get("c.none"));
}

} // namespace

int main(int count, char **given) {
    if (count < 2) return 2;
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    folder = given[1];
    if (mkdir(folder.c_str(), 0700)) return 2;
    checkSecrets(count > 2);
    if (count == 2) {
        checkKeys();
        checkFiles();
        checkHelper();
        Server server;
        checkRequests(server);
        checkAddresses(server);
        checkStreams(server);
        checkSockets(server);
    }
    std::printf("%s\n", failures ? "FAILED" : "passed");
    return failures ? 1 : 0;
}
