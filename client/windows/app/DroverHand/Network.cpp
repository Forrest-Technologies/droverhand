#include "pch.h"
#include "Network.h"

#include <algorithm>
#include <array>

namespace drover {

namespace {

constexpr size_t kMaxBody = 64 * 1024 * 1024;
constexpr size_t kMaxFrame = 1024 * 1024;
constexpr size_t kMaxQueued = 4 * 1024 * 1024;
// A message without content has no size, but takes memory too.
constexpr size_t kMaxWaiting = 4096;
constexpr DWORD kChunk = 16 * 1024;
constexpr DWORD kConnectMs = 60'000;

const NetworkError kOpenFailed{"HTTP_OPEN_FAILED", "The request could not be opened."};
const NetworkError kConnectFailed{"HTTP_OPEN_FAILED", "Couldn’t connect."};
const NetworkError kReadFailed{"HTTP_READ_FAILED", "The response could not be read."};
const NetworkError kCancelled{"CANCELLED", "The request was cancelled."};
constexpr char kCallFailed[] = "The call could not be connected. Try again.";
const NetworkError kSocketOpenFailed{"SOCKET_OPEN_FAILED", kCallFailed};
const NetworkError kSocketSendFailed{"SOCKET_SEND_FAILED", kCallFailed};
const NetworkError kSocketReadFailed{"SOCKET_READ_FAILED", kCallFailed};

bool Loopback(const std::string &host) {
    return host == "localhost" || host == "127.0.0.1" || host == "::1" || host == "[::1]";
}

template <class T> void SetOption(HINTERNET handle, DWORD option, T value) {
    WinHttpSetOption(handle, option, &value, sizeof(value));
}

/** One WinHTTP session serves the process. It keeps no cookies, credentials or cache. */
HINTERNET Session() {
    static const Handle session = [] {
        Handle handle(WinHttpOpen(L"DroverHand", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY, WINHTTP_NO_PROXY_NAME,
                                  WINHTTP_NO_PROXY_BYPASS, WINHTTP_FLAG_ASYNC));
        if (!handle) return handle;
        // Older Windows 10 releases refuse the TLS 1.3 flag. They then keep TLS 1.2 alone.
        DWORD protocols = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2 | WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_3;
        if (!WinHttpSetOption(handle.get(), WINHTTP_OPTION_SECURE_PROTOCOLS, &protocols, sizeof(protocols))) {
            SetOption<DWORD>(handle.get(), WINHTTP_OPTION_SECURE_PROTOCOLS, WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2);
        }
        return handle;
    }();
    return session.get();
}

/** Shared state for one native handle. WinHTTP reports into it from its own threads. */
struct Channel : std::enable_shared_from_this<Channel> {
    // Recursive because WinHTTP may complete a call before that call returns.
    std::recursive_mutex gate;
    std::condition_variable_any changed;
    Handle connection;
    HINTERNET request = nullptr;
    Bytes body;
    bool done = false;
    bool failed = false;
    bool cancelled = false;
    DWORD count = 0;
    std::shared_ptr<Channel> alive; // Released when WinHTTP reports that it is finished with this object.

    virtual ~Channel() = default;

    virtual void Report(DWORD status, void *info, DWORD size) {
        switch (status) {
        case WINHTTP_CALLBACK_STATUS_SENDREQUEST_COMPLETE:
        case WINHTTP_CALLBACK_STATUS_HEADERS_AVAILABLE:
            done = true;
            break;
        case WINHTTP_CALLBACK_STATUS_DATA_AVAILABLE:
            count = *static_cast<DWORD *>(info);
            done = true;
            break;
        case WINHTTP_CALLBACK_STATUS_READ_COMPLETE:
            count = size;
            done = true;
            break;
        case WINHTTP_CALLBACK_STATUS_REQUEST_ERROR:
            failed = true;
            break;
        default:
            return;
        }
        changed.notify_all();
    }

    static void CALLBACK OnStatus(HINTERNET, DWORD_PTR context, DWORD status, void *info, DWORD size) {
        const auto channel = reinterpret_cast<Channel *>(context);
        if (!channel) return;
        std::shared_ptr<Channel> last;
        const std::lock_guard lock(channel->gate);
        if (status == WINHTTP_CALLBACK_STATUS_HANDLE_CLOSING) {
            // `last` is declared before the lock, so the lock is gone before the object is.
            last = std::move(channel->alive);
            return;
        }
        channel->Report(status, info, size);
    }

    /** Call with the lock held. The handle is closed once, and no call can start on it afterwards. */
    void CloseRequest() {
        if (const auto handle = std::exchange(request, nullptr)) WinHttpCloseHandle(handle);
    }

    void Cancel() {
        const std::lock_guard lock(gate);
        cancelled = true;
        CloseRequest();
        changed.notify_all();
    }

    /** Starts one asynchronous step and waits for it. */
    template <class Start> void Step(Start start, const NetworkError &problem) {
        std::unique_lock lock(gate);
        if (cancelled) throw kCancelled;
        done = false;
        if (failed || !request || !start(request)) throw problem;
        changed.wait(lock, [&] { return done || failed || cancelled; });
        if (cancelled) throw kCancelled;
        if (failed) throw problem;
    }

    void Start(const Address &address, const std::wstring &verb, const std::wstring &headers, const NetworkError &invalid,
               const NetworkError &unreachable, bool upgrade) {
        {
            const std::lock_guard lock(gate);
            if (cancelled) throw kCancelled;
            connection.reset(WinHttpConnect(Session(), address.host.c_str(), address.port, 0));
            if (!connection) throw invalid;
            request = WinHttpOpenRequest(connection.get(), verb.c_str(), address.path.c_str(), nullptr, WINHTTP_NO_REFERER,
                                         WINHTTP_DEFAULT_ACCEPT_TYPES,
                                         WINHTTP_FLAG_ESCAPE_DISABLE | WINHTTP_FLAG_REFRESH | (address.secure ? WINHTTP_FLAG_SECURE : 0));
            if (!request) throw invalid;
            alive = shared_from_this();
            // Closing the handle releases `alive`, so the context must be set before anything can fail.
            SetOption<DWORD_PTR>(request, WINHTTP_OPTION_CONTEXT_VALUE, reinterpret_cast<DWORD_PTR>(this));
            WinHttpSetStatusCallback(request, OnStatus, WINHTTP_CALLBACK_FLAG_ALL_COMPLETIONS | WINHTTP_CALLBACK_FLAG_HANDLES, 0);
            const DWORD disabled = WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_AUTHENTICATION;
            DWORD features = disabled;
            if (!WinHttpSetOption(request, WINHTTP_OPTION_DISABLE_FEATURE, &features, sizeof(features))) throw invalid;
            // A run's event stream may stay quiet for hours. Only connecting has a deadline.
            WinHttpSetTimeouts(request, 0, kConnectMs, 0, 0);
            SetOption<DWORD>(request, WINHTTP_OPTION_RECEIVE_RESPONSE_TIMEOUT, INFINITE);
            if (upgrade && !WinHttpSetOption(request, WINHTTP_OPTION_UPGRADE_TO_WEB_SOCKET, nullptr, 0)) throw invalid;
            if (!headers.empty() &&
                !WinHttpAddRequestHeaders(request, headers.c_str(), static_cast<DWORD>(-1), WINHTTP_ADDREQ_FLAG_ADD)) {
                throw invalid;
            }
        }
        const auto size = static_cast<DWORD>(body.size());
        Step([&](HINTERNET handle) {
            return WinHttpSendRequest(handle, WINHTTP_NO_ADDITIONAL_HEADERS, 0, size ? body.data() : WINHTTP_NO_REQUEST_DATA, size,
                                      size, reinterpret_cast<DWORD_PTR>(this));
        }, unreachable);
        Step([](HINTERNET handle) { return WinHttpReceiveResponse(handle, nullptr); }, unreachable);
    }

    int Status() {
        const std::lock_guard lock(gate);
        DWORD status = 0;
        DWORD size = sizeof(status);
        if (request) {
            WinHttpQueryHeaders(request, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER, WINHTTP_HEADER_NAME_BY_INDEX, &status,
                                &size, WINHTTP_NO_HEADER_INDEX);
        }
        return static_cast<int>(status);
    }
};

std::wstring HeaderLines(const Headers &headers, const std::set<std::string> &skipped, const NetworkError &problem) {
    std::string out;
    for (const auto &[name, value] : headers) {
        if (name.empty() || HasControl(name) || HasControl(value) || name.find(':') != std::string::npos) throw problem;
        if (skipped.contains(Lower(name))) continue;
        out += name + ": " + value + "\r\n";
    }
    return Wide(out);
}

} // namespace

std::optional<Address> ParseAddress(std::string_view url, std::string_view secure, std::string_view plain) {
    const auto split = url.find("://");
    if (split == std::string_view::npos || HasControl(url) || url.find_first_of("\\# ") != std::string_view::npos) return std::nullopt;
    const std::string scheme = Lower(url.substr(0, split));
    if (scheme != secure && scheme != plain) return std::nullopt;
    const bool encrypted = scheme == secure;
    std::string_view rest = url.substr(split + 3);
    const auto end = rest.find_first_of("/?");
    std::string_view authority = rest.substr(0, end);
    std::string path = end == std::string_view::npos ? "/" : std::string(rest.substr(end));
    if (path.front() == '?') path.insert(path.begin(), '/');
    if (authority.empty() || authority.find('@') != std::string_view::npos) return std::nullopt;

    int port = encrypted ? 443 : 80;
    std::string_view host = authority;
    const auto colon = authority.rfind(':');
    const auto bracket = authority.rfind(']');
    if (colon != std::string_view::npos && (bracket == std::string_view::npos || colon > bracket)) {
        const auto digits = authority.substr(colon + 1);
        host = authority.substr(0, colon);
        if (digits.empty() || digits.size() > 5 || digits.find_first_not_of("0123456789") != std::string_view::npos) return std::nullopt;
        port = std::stoi(std::string(digits));
        if (port < 1 || port > 65535) return std::nullopt;
    }
    if (host.empty()) return std::nullopt;
    const std::string name = Lower(host);
    if (!encrypted && !Loopback(name)) return std::nullopt;
    return Address{Wide(name), Wide(path), static_cast<INTERNET_PORT>(port), encrypted};
}

struct HttpSessions::Exchange : Channel {
    std::array<uint8_t, kChunk> buffer{};
};

HttpSessions::~HttpSessions() { Close(); }

HttpHead HttpSessions::Open(const std::string &id, const std::string &url, std::string method, const Headers &headers, const Bytes &body) {
    const auto address = ParseAddress(url, "https", "http");
    std::transform(method.begin(), method.end(), method.begin(), [](char c) { return c >= 'a' && c <= 'z' ? char(c - 32) : c; });
    const bool verb = !method.empty() && std::all_of(method.begin(), method.end(), [](char c) { return c >= 'A' && c <= 'Z'; });
    const bool sends = method != "GET" && method != "HEAD";
    if (id.empty() || !address || !verb || (sends && body.size() > kMaxBody)) throw kOpenFailed;
    // WinHTTP writes the length itself. A second, conflicting one could split the request.
    const auto lines = HeaderLines(headers, {"content-length", "host", "transfer-encoding"}, kOpenFailed);

    const auto exchange = std::make_shared<Exchange>();
    if (sends) exchange->body = body;
    {
        const std::lock_guard lock(gate_);
        if (closed_ || cancelled_.erase(id)) throw kCancelled;
        if (!open_.emplace(id, exchange).second) throw kOpenFailed;
    }
    try {
        exchange->Start(*address, Wide(method), lines, kOpenFailed, kConnectFailed, false);
        HttpHead head;
        head.status = exchange->Status();
        const std::lock_guard lock(exchange->gate);
        if (exchange->cancelled) throw kCancelled;
        DWORD size = 0;
        WinHttpQueryHeaders(exchange->request, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX, nullptr, &size,
                            WINHTTP_NO_HEADER_INDEX);
        std::wstring raw(size / sizeof(wchar_t), L'\0');
        if (raw.empty() || !WinHttpQueryHeaders(exchange->request, WINHTTP_QUERY_RAW_HEADERS_CRLF, WINHTTP_HEADER_NAME_BY_INDEX,
                                                raw.data(), &size, WINHTTP_NO_HEADER_INDEX)) {
            throw kConnectFailed;
        }
        raw.resize(size / sizeof(wchar_t));
        for (size_t start = raw.find(L"\r\n"); start != std::wstring::npos;) {
            start += 2;
            const size_t end = raw.find(L"\r\n", start);
            const std::string line = Narrow(std::wstring_view(raw).substr(start, end == std::wstring::npos ? end : end - start));
            start = end;
            const auto colon = line.find(':');
            if (colon == std::string::npos) continue;
            const auto from = line.find_first_not_of(" \t", colon + 1);
            std::string value = from == std::string::npos ? "" : line.substr(from);
            const std::string name = line.substr(0, colon);
            if (Lower(name) == "set-cookie") head.cookies.push_back(std::move(value));
            else if (auto &held = head.headers[Lower(name)]; held.empty()) held = std::move(value);
            else held += ", " + value;
        }
        return head;
    } catch (...) {
        Drop(id);
        throw;
    }
}

std::optional<Bytes> HttpSessions::Read(const std::string &id) {
    const auto exchange = Find(id);
    if (!exchange) throw kReadFailed;
    try {
        // WinHttpReadData waits for a full buffer. Asking first delivers each event as it arrives.
        exchange->Step([](HINTERNET handle) { return WinHttpQueryDataAvailable(handle, nullptr); }, kReadFailed);
        if (const DWORD ready = std::min(exchange->count, kChunk)) {
            exchange->Step([&](HINTERNET handle) { return WinHttpReadData(handle, exchange->buffer.data(), ready, nullptr); }, kReadFailed);
        }
    } catch (...) {
        Drop(id);
        throw;
    }
    if (!exchange->count) {
        Drop(id);
        return std::nullopt;
    }
    return Bytes(exchange->buffer.begin(), exchange->buffer.begin() + exchange->count);
}

void HttpSessions::Cancel(const std::string &id) {
    {
        const std::lock_guard lock(gate_);
        // The screen may cancel before the worker has opened the request.
        if (!open_.contains(id)) {
            cancelled_.insert(id);
            return;
        }
    }
    Drop(id);
}

void HttpSessions::Close() {
    std::map<std::string, std::shared_ptr<Exchange>> open;
    {
        const std::lock_guard lock(gate_);
        closed_ = true;
        open.swap(open_);
    }
    for (const auto &[id, exchange] : open) exchange->Cancel();
}

std::shared_ptr<HttpSessions::Exchange> HttpSessions::Find(const std::string &id) {
    const std::lock_guard lock(gate_);
    const auto found = open_.find(id);
    return found == open_.end() ? nullptr : found->second;
}

void HttpSessions::Drop(const std::string &id) {
    std::shared_ptr<Exchange> exchange;
    {
        const std::lock_guard lock(gate_);
        if (const auto found = open_.extract(id)) exchange = found.mapped();
    }
    if (exchange) exchange->Cancel();
}

/** The upgraded socket. Its handshake runs on a separate channel that is then discarded. */
struct SocketSessions::Link : Channel {
    std::shared_ptr<Channel> handshake = std::make_shared<Channel>();
    std::deque<SocketMessage> inbox;
    size_t queued = 0;
    std::array<uint8_t, kChunk> buffer{};
    Bytes partial;
    Bytes outgoing;
    bool sending = false;
    bool ended = false;

    void Report(DWORD status, void *info, DWORD) override {
        switch (status) {
        case WINHTTP_CALLBACK_STATUS_WRITE_COMPLETE:
            sending = false;
            break;
        case WINHTTP_CALLBACK_STATUS_READ_COMPLETE:
            Accept(*static_cast<WINHTTP_WEB_SOCKET_STATUS *>(info));
            break;
        case WINHTTP_CALLBACK_STATUS_SHUTDOWN_COMPLETE:
            CloseRequest();
            break;
        case WINHTTP_CALLBACK_STATUS_REQUEST_ERROR:
            if (cancelled) CloseRequest();
            failed = true;
            sending = false;
            break;
        default:
            return;
        }
        changed.notify_all();
    }

    void Accept(const WINHTTP_WEB_SOCKET_STATUS &frame) {
        if (cancelled) return;
        if (frame.eBufferType == WINHTTP_WEB_SOCKET_CLOSE_BUFFER_TYPE) {
            ended = true;
            return;
        }
        partial.insert(partial.end(), buffer.begin(), buffer.begin() + frame.dwBytesTransferred);
        const bool text = frame.eBufferType == WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE;
        const bool whole = text || frame.eBufferType == WINHTTP_WEB_SOCKET_BINARY_MESSAGE_BUFFER_TYPE;
        if (partial.size() > kMaxFrame || queued + partial.size() > kMaxQueued || inbox.size() >= kMaxWaiting) {
            failed = true;
            return;
        }
        if (whole) {
            queued += partial.size();
            inbox.push_back({text, std::exchange(partial, {})});
        }
        Listen();
    }

    void Listen() {
        if (!request || WinHttpWebSocketReceive(request, buffer.data(), kChunk, nullptr, nullptr) != NO_ERROR) failed = true;
    }

    void Finish() {
        handshake->Cancel();
        const std::lock_guard lock(gate);
        if (cancelled) return;
        cancelled = true;
        // Say goodbye when the socket is idle. A send in progress would refuse it, so just hang up.
        if (request && WinHttpWebSocketShutdown(request, WINHTTP_WEB_SOCKET_SUCCESS_CLOSE_STATUS, nullptr, 0) != NO_ERROR) CloseRequest();
        changed.notify_all();
    }
};

SocketSessions::~SocketSessions() { CloseAll(); }

void SocketSessions::Open(const std::string &id, const std::string &url, const Headers &headers) {
    const auto address = ParseAddress(url, "wss", "ws");
    if (id.empty() || !address) throw kSocketOpenFailed;
    // A native client never claims a web origin. The server refuses one that is not its own.
    const auto lines = HeaderLines(headers, {"origin", "cookie2", "content-length", "host", "transfer-encoding"}, kSocketOpenFailed);
    const auto link = std::make_shared<Link>();
    {
        const std::lock_guard lock(gate_);
        if (closed_ || !links_.emplace(id, link).second) throw kSocketOpenFailed;
    }
    try {
        link->handshake->Start(*address, L"GET", lines, kSocketOpenFailed, kSocketOpenFailed, true);
        if (link->handshake->Status() != HTTP_STATUS_SWITCH_PROTOCOLS) throw kSocketOpenFailed;
        const std::scoped_lock lock(link->handshake->gate, link->gate);
        if (link->cancelled || link->handshake->cancelled) throw kCancelled;
        link->alive = link->shared_from_this();
        // The new handle inherits the handshake's callback and reports to this context.
        link->request = WinHttpWebSocketCompleteUpgrade(link->handshake->request, reinterpret_cast<DWORD_PTR>(static_cast<Channel *>(link.get())));
        if (!link->request) {
            link->alive.reset();
            throw kSocketOpenFailed;
        }
        link->Listen();
    } catch (...) {
        Close(id);
        throw;
    }
    link->handshake->Cancel();
}

void SocketSessions::Send(const std::string &id, bool text, const Bytes &data) {
    const auto link = Find(id);
    if (!link || data.size() > kMaxFrame) throw kSocketSendFailed;
    std::unique_lock lock(link->gate);
    const auto stopped = [&] { return link->failed || link->cancelled || link->ended || !link->request; };
    link->changed.wait(lock, [&] { return !link->sending || stopped(); });
    if (stopped()) throw kSocketSendFailed;
    link->outgoing = data;
    link->sending = true;
    const auto type = text ? WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE : WINHTTP_WEB_SOCKET_BINARY_MESSAGE_BUFFER_TYPE;
    if (WinHttpWebSocketSend(link->request, type, link->outgoing.empty() ? nullptr : link->outgoing.data(),
                             static_cast<DWORD>(link->outgoing.size())) != NO_ERROR) {
        link->sending = false;
        throw kSocketSendFailed;
    }
    link->changed.wait(lock, [&] { return !link->sending || stopped(); });
    if (link->failed || link->cancelled) throw kSocketSendFailed;
}

std::optional<SocketMessage> SocketSessions::Receive(const std::string &id) {
    const auto link = Find(id);
    if (!link) throw kSocketReadFailed;
    std::unique_lock lock(link->gate);
    link->changed.wait(lock, [&] { return !link->inbox.empty() || link->failed || link->cancelled || link->ended; });
    if (link->cancelled) throw kCancelled;
    if (link->inbox.empty()) {
        if (link->failed) throw kSocketReadFailed;
        return std::nullopt;
    }
    auto message = std::move(link->inbox.front());
    link->inbox.pop_front();
    link->queued -= message.data.size();
    return message;
}

void SocketSessions::Close(const std::string &id) {
    std::shared_ptr<Link> link;
    {
        const std::lock_guard lock(gate_);
        if (auto found = links_.extract(id)) link = found.mapped();
    }
    if (link) link->Finish();
}

void SocketSessions::CloseAll() {
    std::map<std::string, std::shared_ptr<Link>> links;
    {
        const std::lock_guard lock(gate_);
        closed_ = true;
        links.swap(links_);
    }
    for (const auto &[id, link] : links) link->Finish();
}

std::shared_ptr<SocketSessions::Link> SocketSessions::Find(const std::string &id) {
    const std::lock_guard lock(gate_);
    const auto found = links_.find(id);
    return found == links_.end() ? nullptr : found->second;
}

} // namespace drover
