#include "pch.h"
#include "Network.h"
#include "Work.h"

namespace drover {

REACT_STRUCT(HttpRequest)
struct HttpRequest {
    REACT_FIELD(id)
    std::string id;
    REACT_FIELD(url)
    std::string url;
    REACT_FIELD(method)
    std::string method = "GET";
    REACT_FIELD(headers)
    Headers headers;
    REACT_FIELD(body)
    std::optional<std::string> body;
    REACT_FIELD(bodyBase64)
    std::optional<std::string> bodyBase64;
};

REACT_STRUCT(HttpAnswer)
struct HttpAnswer {
    REACT_FIELD(id)
    std::string id;
    REACT_FIELD(status)
    int status = 0;
    REACT_FIELD(headers)
    Headers headers;
    REACT_FIELD(setCookies)
    std::vector<std::string> setCookies;
};

REACT_STRUCT(HttpChunk)
struct HttpChunk {
    REACT_FIELD(done)
    bool done = true;
    REACT_FIELD(chunk)
    std::optional<std::string> chunk;
};

REACT_STRUCT(SocketRequest)
struct SocketRequest {
    REACT_FIELD(id)
    std::string id;
    REACT_FIELD(url)
    std::string url;
    REACT_FIELD(headers)
    Headers headers;
    REACT_FIELD(text)
    std::optional<std::string> text;
    REACT_FIELD(data)
    std::optional<std::string> data;
};

REACT_STRUCT(SocketAnswer)
struct SocketAnswer {
    REACT_FIELD(done)
    bool done = true;
    REACT_FIELD(text)
    std::optional<std::string> text;
    REACT_FIELD(data)
    std::optional<std::string> data;
};

REACT_STRUCT(SocketOpened)
struct SocketOpened {
    REACT_FIELD(id)
    std::string id;
};

namespace {

constexpr char kOpenFailed[] = "The request could not be sent.";
constexpr char kReadFailed[] = "The response could not be read.";
constexpr char kSendFailed[] = "The message could not be sent.";

/** A request carries text or base64, never both. */
Bytes Payload(const std::optional<std::string> &text, const std::optional<std::string> &encoded, const char *problem) {
    if (text && encoded) throw std::runtime_error(problem);
    if (encoded) {
        auto bytes = FromBase64(*encoded);
        if (!bytes) throw std::runtime_error(problem);
        return std::move(*bytes);
    }
    return text ? Bytes(text->begin(), text->end()) : Bytes{};
}

} // namespace

REACT_MODULE(HttpModule, L"DroverHttp")
struct HttpModule {
    ~HttpModule() { sessions_->Close(); }

    REACT_METHOD(Open, L"open")
    void Open(HttpRequest request, rn::ReactPromise<HttpAnswer> promise) noexcept {
        Answer(promise, "HTTP_OPEN_FAILED", kOpenFailed, [sessions = sessions_, request = std::move(request)] {
            const auto body = Payload(request.body, request.bodyBase64, kOpenFailed);
            const auto head = sessions->Open(request.id, request.url, request.method, request.headers, body);
            return HttpAnswer{request.id, head.status, head.headers, head.cookies};
        });
    }

    REACT_METHOD(Read, L"read")
    void Read(std::string id, rn::ReactPromise<HttpChunk> promise) noexcept {
        Answer(promise, "HTTP_READ_FAILED", kReadFailed, [sessions = sessions_, id] {
            const auto chunk = sessions->Read(id);
            if (!chunk) return HttpChunk{};
            return HttpChunk{false, ToBase64(chunk->data(), chunk->size())};
        });
    }

    REACT_METHOD(Cancel, L"cancel")
    void Cancel(std::string id, rn::ReactPromise<void> promise) noexcept {
        Answer(promise, "CANCELLED", kReadFailed, [sessions = sessions_, id] { sessions->Cancel(id); });
    }

private:
    std::shared_ptr<HttpSessions> sessions_ = std::make_shared<HttpSessions>();
};

REACT_MODULE(SocketModule, L"DroverSocket")
struct SocketModule {
    ~SocketModule() { sessions_->CloseAll(); }

    REACT_METHOD(Open, L"open")
    void Open(SocketRequest request, rn::ReactPromise<SocketOpened> promise) noexcept {
        Answer(promise, "SOCKET_OPEN_FAILED", kOpenFailed, [sessions = sessions_, request = std::move(request)] {
            sessions->Open(request.id, request.url, request.headers);
            return SocketOpened{request.id};
        });
    }

    /** Each socket sends in call order without making JavaScript wait for the network. */
    REACT_METHOD(Send, L"send")
    void Send(SocketRequest request, rn::ReactPromise<void> promise) noexcept {
        LineOf(request.id)->Add([sessions = sessions_, request = std::move(request), promise] {
            Settle(promise, "SOCKET_SEND_FAILED", kSendFailed, [&] {
                if (request.text.has_value() == request.data.has_value()) throw std::runtime_error(kSendFailed);
                sessions->Send(request.id, request.text.has_value(), Payload(request.text, request.data, kSendFailed));
            });
        });
    }

    REACT_METHOD(Receive, L"receive")
    void Receive(std::string id, rn::ReactPromise<SocketAnswer> promise) noexcept {
        Answer(promise, "SOCKET_READ_FAILED", kReadFailed, [sessions = sessions_, id] {
            const auto message = sessions->Receive(id);
            if (!message) return SocketAnswer{};
            if (message->text) return SocketAnswer{false, std::string(message->data.begin(), message->data.end()), {}};
            return SocketAnswer{false, {}, ToBase64(message->data.data(), message->data.size())};
        });
    }

    REACT_METHOD(Close, L"close")
    void Close(std::string id, rn::ReactPromise<void> promise) noexcept {
        {
            const std::lock_guard lock(gate_);
            lines_.erase(id);
        }
        Answer(promise, "CANCELLED", kReadFailed, [sessions = sessions_, id] { sessions->Close(id); });
    }

private:
    std::shared_ptr<Line> LineOf(const std::string &id) {
        const std::lock_guard lock(gate_);
        auto &line = lines_[id];
        if (!line) line = std::make_shared<Line>();
        return line;
    }

    std::shared_ptr<SocketSessions> sessions_ = std::make_shared<SocketSessions>();
    std::mutex gate_;
    std::map<std::string, std::shared_ptr<Line>> lines_;
};

} // namespace drover
