#include "Network.h"

#include <algorithm>
#include <deque>
#include <set>
#include <string_view>
#include <utility>

#include <libsoup/soup.h>

namespace drover {

namespace {

// The same limits as client/windows/app/DroverHand/Network.cpp.
constexpr size_t kMaxBody = 64 * 1024 * 1024;
constexpr size_t kMaxFrame = 1024 * 1024;
constexpr size_t kMaxQueued = 4 * 1024 * 1024;
// A message without content takes memory too.
constexpr size_t kMaxWaiting = 4096;
constexpr size_t kChunk = 16 * 1024;
constexpr guint kConnectSeconds = 60;
constexpr guint kKeepAliveSeconds = 30;

constexpr char kOpenFailed[] = "The request could not be opened.";
constexpr char kConnectFailed[] = "Couldn’t connect.";
constexpr char kReadFailed[] = "The response could not be read.";
constexpr char kCancelled[] = "The request was cancelled.";
constexpr char kSocketFailed[] = "The call could not be connected. Try again.";

struct FreeUri {
    void operator()(GUri *uri) const { g_uri_unref(uri); }
};
using Uri = std::unique_ptr<GUri, FreeUri>;

struct FreeBytes {
    void operator()(GBytes *bytes) const { g_bytes_unref(bytes); }
};
using Bytes = std::unique_ptr<GBytes, FreeBytes>;

Bytes bytesOf(const std::string &data) { return Bytes(g_bytes_new(data.data(), data.size())); }

std::string stringOf(GBytes *bytes) {
    gsize size = 0;
    const auto *data = static_cast<const char *>(g_bytes_get_data(bytes, &size));
    return size ? std::string(data, size) : std::string();
}

bool hasControl(std::string_view text) {
    return std::any_of(text.begin(), text.end(), [](unsigned char c) { return c < 0x20 || c == 0x7f; });
}

std::string lower(std::string_view text) {
    std::string out(text);
    std::transform(out.begin(), out.end(), out.begin(), g_ascii_tolower);
    return out;
}

/// An address that this app may reach: encrypted, or on this computer.
Uri addressOf(const std::string &url, std::string_view secure, std::string_view plain) {
    if (hasControl(url) || url.find_first_of("\\# ") != std::string::npos) return nullptr;
    Uri uri(g_uri_parse(url.c_str(), static_cast<GUriFlags>(SOUP_HTTP_URI_FLAGS), nullptr));
    const char *host = uri ? g_uri_get_host(uri.get()) : nullptr;
    if (!host || !*host || g_uri_get_userinfo(uri.get())) return nullptr;
    const std::string_view scheme = g_uri_get_scheme(uri.get());
    const std::string name = lower(host);
    const bool here = name == "localhost" || name == "127.0.0.1" || name == "::1";
    return scheme == secure || (scheme == plain && here) ? std::move(uri) : nullptr;
}

/// False when a header could change the request around it.
bool addHeaders(SoupMessage *message, const Headers &headers, const std::set<std::string> &skipped) {
    SoupMessageHeaders *target = soup_message_get_request_headers(message);
    for (const auto &[name, value] : headers) {
        if (name.empty() || name.find_first_of(": ") != std::string::npos || hasControl(name) || hasControl(value)) return false;
        if (!skipped.contains(lower(name))) soup_message_headers_replace(target, name.c_str(), value.c_str());
    }
    return true;
}

SoupSession *session() {
    static SoupSession *const shared = [] {
        // A run's event stream can stay quiet for hours, so only connecting has a deadline, see
        // Deadline. Each open chat holds one stream, and libsoup allows two for a server by default.
        SoupSession *made = soup_session_new_with_options("max-conns", 128, "max-conns-per-host", 64, "timeout", 0, nullptr);
        soup_session_remove_feature_by_type(made, SOUP_TYPE_AUTH_MANAGER);
        soup_session_remove_feature_by_type(made, SOUP_TYPE_CONTENT_DECODER);
        return made;
    }();
    return shared;
}

/// Cancels a connection that takes too long. It ends when the request goes out.
class Deadline {
public:
    Deadline(SoupMessage *message, GCancellable *cancel) : cancel_(cancel) {
        timer_ = g_timeout_add_seconds(kConnectSeconds, [](gpointer data) -> gboolean {
            auto *self = static_cast<Deadline *>(data);
            self->timer_ = 0;
            g_cancellable_cancel(self->cancel_);
            return G_SOURCE_REMOVE;
        }, this);
        message_.reset(SOUP_MESSAGE(g_object_ref(message)));
        signal_ = g_signal_connect_swapped(message, "starting", G_CALLBACK(+[](Deadline *self) { self->stop(); }), this);
    }
    ~Deadline() {
        stop();
        g_signal_handler_disconnect(message_.get(), signal_);
    }
    Deadline(const Deadline &) = delete;
    Deadline &operator=(const Deadline &) = delete;

private:
    void stop() {
        if (const guint timer = std::exchange(timer_, 0)) g_source_remove(timer);
    }

    GCancellable *cancel_;
    Object<SoupMessage> message_;
    guint timer_ = 0;
    gulong signal_ = 0;
};

} // namespace

struct Http::Exchange {
    Object<GCancellable> cancel{g_cancellable_new()};
    Object<GInputStream> stream;
    bool cancelled = false;

    void close() {
        // With its cancellable cancelled, libsoup drops the connection. It would read on to the end
        // of the response otherwise, and an event stream has no end.
        if (!stream || g_input_stream_has_pending(stream.get())) return;
        g_input_stream_close_async(stream.get(), G_PRIORITY_DEFAULT, cancel.get(), [](GObject *source, GAsyncResult *result, gpointer) {
            g_input_stream_close_finish(G_INPUT_STREAM(source), result, nullptr);
        }, nullptr);
        stream.reset();
    }
};

struct Http::Opening {
    std::string id;
    std::shared_ptr<Exchange> exchange;
    Object<SoupMessage> message;
    std::unique_ptr<Deadline> deadline;
    Reply<HttpHead> reply;
};

struct Http::Reading {
    std::string id;
    std::shared_ptr<Exchange> exchange;
    Reply<std::optional<std::string>> reply;
};

Http &Http::shared() {
    // Never destroyed, because libsoup can still answer while the app ends.
    static Http &http = *new Http();
    return http;
}

std::shared_ptr<Http::Exchange> Http::take(const std::string &id) {
    auto node = open_.extract(id);
    return node ? node.mapped() : nullptr;
}

void Http::open(const HttpRequest &request, Reply<HttpHead> reply) {
    const Uri uri = addressOf(request.url, "https", "http");
    std::string method = request.method;
    std::transform(method.begin(), method.end(), method.begin(), g_ascii_toupper);
    const bool named = !method.empty() && std::all_of(method.begin(), method.end(), [](char c) { return c >= 'A' && c <= 'Z'; });
    const bool sends = method != "GET" && method != "HEAD";
    if (request.id.empty() || open_.contains(request.id) || !uri || !named || (sends && request.body.size() > kMaxBody)) {
        return reply.failed(kOpenFailed);
    }
    Object<SoupMessage> message(soup_message_new_from_uri(method.c_str(), uri.get()));
    soup_message_add_flags(message.get(), SOUP_MESSAGE_NO_REDIRECT);
    if (sends) soup_message_set_request_body_from_bytes(message.get(), nullptr, bytesOf(request.body).get());
    // libsoup writes the length itself. A second one could split the request.
    if (!addHeaders(message.get(), request.headers, {"content-length", "host", "transfer-encoding"})) return reply.failed(kOpenFailed);

    const auto exchange = std::make_shared<Exchange>();
    open_[request.id] = exchange;
    auto deadline = std::make_unique<Deadline>(message.get(), exchange->cancel.get());
    SoupMessage *const sent = message.get();
    auto *opening = new Opening{request.id, exchange, std::move(message), std::move(deadline), std::move(reply)};
    soup_session_send_async(session(), sent, G_PRIORITY_DEFAULT, exchange->cancel.get(), [](GObject *source, GAsyncResult *result, gpointer data) {
        const std::unique_ptr<Opening> call(static_cast<Opening *>(data));
        call->deadline.reset();
        call->exchange->stream.reset(soup_session_send_finish(SOUP_SESSION(source), result, nullptr));
        if (call->exchange->cancelled || !call->exchange->stream) {
            call->exchange->close();
            shared().open_.erase(call->id);
            return call->reply.failed(call->exchange->cancelled ? kCancelled : kConnectFailed);
        }
        HttpHead head;
        head.status = static_cast<int>(soup_message_get_status(call->message.get()));
        SoupMessageHeadersIter each;
        soup_message_headers_iter_init(&each, soup_message_get_response_headers(call->message.get()));
        const char *name = nullptr;
        const char *value = nullptr;
        while (soup_message_headers_iter_next(&each, &name, &value)) {
            const Text clean(g_utf8_make_valid(value, -1));
            const std::string key = lower(name);
            if (key == "set-cookie") head.cookies.emplace_back(clean.get());
            else if (auto &held = head.headers[key]; held.empty()) held = clean.get();
            else held += std::string(", ") + clean.get();
        }
        call->reply.done(std::move(head));
    }, opening);
}

void Http::read(const std::string &id, Reply<std::optional<std::string>> reply) {
    const auto found = open_.find(id);
    if (found == open_.end() || !found->second->stream) return reply.failed(kReadFailed);
    const auto exchange = found->second;
    auto *reading = new Reading{id, exchange, std::move(reply)};
    // Gives what is there, and does not wait for a full piece.
    g_input_stream_read_bytes_async(exchange->stream.get(), kChunk, G_PRIORITY_DEFAULT, exchange->cancel.get(),
                                    [](GObject *source, GAsyncResult *result, gpointer data) {
        const std::unique_ptr<Reading> call(static_cast<Reading *>(data));
        const Bytes bytes(g_input_stream_read_bytes_finish(G_INPUT_STREAM(source), result, nullptr));
        if (bytes && !call->exchange->cancelled && g_bytes_get_size(bytes.get())) return call->reply.done(stringOf(bytes.get()));
        // The end, an error or a cancelled request. None of them has another piece.
        shared().open_.erase(call->id);
        call->exchange->close();
        if (call->exchange->cancelled) call->reply.failed(kCancelled);
        else if (bytes) call->reply.done(std::nullopt);
        else call->reply.failed(kReadFailed);
    }, reading);
}

void Http::cancel(const std::string &id) {
    const auto exchange = take(id);
    if (!exchange) return;
    exchange->cancelled = true;
    g_cancellable_cancel(exchange->cancel.get());
    exchange->close();
}

struct Sockets::Link {
    Object<GCancellable> cancel{g_cancellable_new()};
    Object<SoupWebsocketConnection> connection;
    std::deque<SocketMessage> inbox;
    size_t queued = 0;
    std::deque<Reply<std::optional<SocketMessage>>> waiting;
    bool cancelled = false;
    bool failed = false;
    bool ended = false;

    ~Link() { release(); }

    void listen() {
        auto *socket = connection.get();
        soup_websocket_connection_set_max_incoming_payload_size(socket, kMaxFrame);
#if SOUP_CHECK_VERSION(3, 8, 0)
        soup_websocket_connection_set_max_total_message_size(socket, kMaxFrame);
#endif
        soup_websocket_connection_set_keepalive_interval(socket, kKeepAliveSeconds);
        g_signal_connect(socket, "message", G_CALLBACK(+[](SoupWebsocketConnection *, gint type, GBytes *data, gpointer self) {
            static_cast<Link *>(self)->accept({type == SOUP_WEBSOCKET_DATA_TEXT, stringOf(data)});
        }), this);
        g_signal_connect(socket, "error", G_CALLBACK(+[](SoupWebsocketConnection *, GError *, gpointer self) {
            static_cast<Link *>(self)->failed = true;
            static_cast<Link *>(self)->deliver();
        }), this);
        g_signal_connect(socket, "closed", G_CALLBACK(+[](SoupWebsocketConnection *, gpointer self) {
            static_cast<Link *>(self)->ended = true;
            static_cast<Link *>(self)->deliver();
        }), this);
    }

    void accept(SocketMessage message) {
        if (failed) return;
        failed = message.data.size() > kMaxFrame || queued + message.data.size() > kMaxQueued || inbox.size() >= kMaxWaiting;
        if (!failed) {
            queued += message.data.size();
            inbox.push_back(std::move(message));
        }
        deliver();
    }

    void deliver() {
        // An answer can come back here through JavaScript's next call, so each step looks again.
        while (!waiting.empty() && (!inbox.empty() || cancelled || failed || ended)) {
            const auto reply = std::move(waiting.front());
            waiting.pop_front();
            if (cancelled) {
                reply.failed(kCancelled);
            } else if (!inbox.empty()) {
                SocketMessage message = std::move(inbox.front());
                inbox.pop_front();
                queued -= message.data.size();
                reply.done(std::move(message));
            } else if (failed) {
                reply.failed(kSocketFailed);
            } else {
                reply.done(std::nullopt);
            }
        }
    }

    /// Says goodbye. libsoup ends a socket whose other side does not answer.
    void release() {
        if (!connection) return;
        auto *socket = connection.release();
        g_signal_handlers_disconnect_by_data(socket, this);
        const auto state = soup_websocket_connection_get_state(socket);
        if (state == SOUP_WEBSOCKET_STATE_CLOSED) return g_object_unref(socket);
        g_signal_connect(socket, "closed", G_CALLBACK(+[](SoupWebsocketConnection *ended, gpointer) { g_object_unref(ended); }), nullptr);
        if (state == SOUP_WEBSOCKET_STATE_OPEN) soup_websocket_connection_close(socket, SOUP_WEBSOCKET_CLOSE_NORMAL, nullptr);
    }
};

struct Sockets::Opening {
    std::string id;
    std::shared_ptr<Link> link;
    std::unique_ptr<Deadline> deadline;
    Reply<> reply;
};

Sockets &Sockets::shared() {
    static Sockets &sockets = *new Sockets();
    return sockets;
}

void Sockets::open(const std::string &id, const std::string &url, const Headers &headers, Reply<> reply) {
    const Uri uri = addressOf(url, "wss", "ws");
    if (id.empty() || links_.contains(id) || !uri) return reply.failed(kSocketFailed);
    const Object<SoupMessage> message(soup_message_new_from_uri("GET", uri.get()));
    // Another server would get the sign-in that belongs to this one.
    soup_message_add_flags(message.get(), SOUP_MESSAGE_NO_REDIRECT);
    // A native client never claims a web origin. The server refuses one that is not its own.
    if (!addHeaders(message.get(), headers, {"origin", "cookie2", "content-length", "host", "transfer-encoding"})) {
        return reply.failed(kSocketFailed);
    }
    const auto link = std::make_shared<Link>();
    links_[id] = link;
    auto *opening = new Opening{id, link, std::make_unique<Deadline>(message.get(), link->cancel.get()), std::move(reply)};
    soup_session_websocket_connect_async(session(), message.get(), nullptr, nullptr, G_PRIORITY_DEFAULT, link->cancel.get(),
                                         [](GObject *source, GAsyncResult *result, gpointer data) {
        const std::unique_ptr<Opening> call(static_cast<Opening *>(data));
        call->deadline.reset();
        call->link->connection.reset(soup_session_websocket_connect_finish(SOUP_SESSION(source), result, nullptr));
        if (call->link->cancelled || !call->link->connection) {
            call->link->release();
            shared().links_.erase(call->id);
            return call->reply.failed(call->link->cancelled ? kCancelled : kSocketFailed);
        }
        call->link->listen();
        call->reply.done();
    }, opening);
}

void Sockets::send(const std::string &id, const SocketMessage &message, Reply<> reply) {
    const auto found = links_.find(id);
    auto *socket = found == links_.end() ? nullptr : found->second->connection.get();
    const bool fits = message.data.size() <= kMaxFrame && (!message.text || g_utf8_validate_len(message.data.data(), message.data.size(), nullptr));
    if (!socket || !fits || found->second->failed || soup_websocket_connection_get_state(socket) != SOUP_WEBSOCKET_STATE_OPEN) {
        return reply.failed(kSocketFailed);
    }
    soup_websocket_connection_send_message(socket, message.text ? SOUP_WEBSOCKET_DATA_TEXT : SOUP_WEBSOCKET_DATA_BINARY, bytesOf(message.data).get());
    reply.done();
}

void Sockets::receive(const std::string &id, Reply<std::optional<SocketMessage>> reply) {
    const auto found = links_.find(id);
    if (found == links_.end()) return reply.failed(kSocketFailed);
    const auto link = found->second;
    link->waiting.push_back(std::move(reply));
    link->deliver();
}

void Sockets::close(const std::string &id) {
    auto node = links_.extract(id);
    if (!node) return;
    const auto link = node.mapped();
    link->cancelled = true;
    g_cancellable_cancel(link->cancel.get());
    link->deliver();
    link->release();
}

} // namespace drover
