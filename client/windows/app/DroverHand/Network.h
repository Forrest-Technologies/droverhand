#pragma once

#include "Text.h"

#include <condition_variable>
#include <deque>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <stdexcept>

#include <winhttp.h>

namespace drover {

using Headers = std::map<std::string, std::string>;

/** A message that is safe to show. It never carries an address, a header or a server's words. */
struct NetworkError : std::runtime_error {
    NetworkError(const char *code, const char *message) : std::runtime_error(message), code(code) {}
    const char *code;
};

struct HandleCloser {
    void operator()(void *handle) const noexcept { WinHttpCloseHandle(handle); }
};
using Handle = std::unique_ptr<void, HandleCloser>;

struct Address {
    std::wstring host;
    std::wstring path;
    INTERNET_PORT port = 0;
    bool secure = false;
};

/** Accepts `secure`, or `plain` for this computer only. Refuses credentials and fragments. */
std::optional<Address> ParseAddress(std::string_view url, std::string_view secure, std::string_view plain);

struct HttpHead {
    int status = 0;
    Headers headers;
    std::vector<std::string> cookies;
};

/** Blocking requests for worker threads. Cancel and Close wake every waiting call. */
class HttpSessions {
public:
    ~HttpSessions();
    HttpHead Open(const std::string &id, const std::string &url, std::string method, const Headers &headers, const Bytes &body);
    /** Returns nothing at the end of the response. */
    std::optional<Bytes> Read(const std::string &id);
    void Cancel(const std::string &id);
    void Close();

private:
    struct Exchange;
    std::shared_ptr<Exchange> Find(const std::string &id);
    void Drop(const std::string &id);

    std::mutex gate_;
    std::map<std::string, std::shared_ptr<Exchange>> open_;
    std::set<std::string> cancelled_;
    bool closed_ = false;
};

struct SocketMessage {
    bool text = false;
    Bytes data;
};

class SocketSessions {
public:
    ~SocketSessions();
    void Open(const std::string &id, const std::string &url, const Headers &headers);
    void Send(const std::string &id, bool text, const Bytes &data);
    /** Returns nothing after the server closes the socket. */
    std::optional<SocketMessage> Receive(const std::string &id);
    void Close(const std::string &id);
    void CloseAll();

private:
    struct Link;
    std::shared_ptr<Link> Find(const std::string &id);

    std::mutex gate_;
    std::map<std::string, std::shared_ptr<Link>> links_;
    bool closed_ = false;
};

} // namespace drover
