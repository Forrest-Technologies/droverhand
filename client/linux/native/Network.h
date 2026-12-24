#pragma once

#include "Reply.h"

#include <map>
#include <optional>
#include <string>
#include <vector>

namespace drover {

using Headers = std::map<std::string, std::string>;

struct HttpRequest {
    std::string id;
    std::string url;
    std::string method = "GET";
    Headers headers{};
    std::string body{};
};

struct HttpHead {
    int status = 0;
    Headers headers;
    std::vector<std::string> cookies;
};

struct SocketMessage {
    bool text = false;
    std::string data;
};

// All of this runs on the thread of the window. libsoup does the waiting.

/// Requests that JavaScript reads piece by piece. They keep no cookies, sign-ins or cache and follow
/// no redirect. The shared client does that itself.
class Http {
public:
    static Http &shared();
    void open(const HttpRequest &request, Reply<HttpHead> reply);
    /// Nothing means that the response is complete.
    void read(const std::string &id, Reply<std::optional<std::string>> reply);
    void cancel(const std::string &id);

private:
    struct Exchange;
    struct Opening;
    struct Reading;
    std::shared_ptr<Exchange> take(const std::string &id);
    std::map<std::string, std::shared_ptr<Exchange>> open_;
};

/// The terminal's WebSockets.
class Sockets {
public:
    static Sockets &shared();
    void open(const std::string &id, const std::string &url, const Headers &headers, Reply<> reply);
    void send(const std::string &id, const SocketMessage &message, Reply<> reply);
    /// Nothing means that the other side closed the socket.
    void receive(const std::string &id, Reply<std::optional<SocketMessage>> reply);
    void close(const std::string &id);

private:
    struct Link;
    struct Opening;
    std::map<std::string, std::shared_ptr<Link>> links_;
};

} // namespace drover
