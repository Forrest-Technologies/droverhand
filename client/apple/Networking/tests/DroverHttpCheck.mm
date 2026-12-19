#import "DroverHttp.h"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

static int failures = 0;

static void expect(bool ok, const char *message) {
    if (!ok) {
        fprintf(stderr, "FAIL %s\n", message);
        failures++;
    }
}

static std::string readHeaders(int fd) {
    std::string text;
    char c = 0;
    while (text.size() < 65536) {
        ssize_t n = recv(fd, &c, 1, 0);
        if (n <= 0) {
            break;
        }
        text.push_back(c);
        if (text.size() >= 4 && text.compare(text.size() - 4, 4, "\r\n\r\n") == 0) {
            break;
        }
    }
    return text;
}

static size_t contentLengthOf(const std::string &headers) {
    std::string lower = headers;
    for (char &c : lower) {
        if (c >= 'A' && c <= 'Z') {
            c = (char)(c - 'A' + 'a');
        }
    }
    auto at = lower.find("content-length:");
    if (at == std::string::npos) {
        return 0;
    }
    at += 15;
    while (at < lower.size() && (lower[at] == ' ' || lower[at] == '\t')) {
        at++;
    }
    size_t length = 0;
    while (at < lower.size() && lower[at] >= '0' && lower[at] <= '9') {
        length = length * 10 + (size_t)(lower[at] - '0');
        at++;
    }
    return length;
}

static std::string readExact(int fd, size_t length) {
    std::string body;
    body.resize(length);
    size_t got = 0;
    while (got < length) {
        ssize_t n = recv(fd, body.data() + got, length - got, 0);
        if (n <= 0) {
            body.resize(got);
            break;
        }
        got += (size_t)n;
    }
    return body;
}

static void writeAll(int fd, const std::string &text) {
    size_t sent = 0;
    while (sent < text.size()) {
        ssize_t n = send(fd, text.data() + sent, text.size() - sent, 0);
        if (n <= 0) {
            return;
        }
        sent += (size_t)n;
    }
}

class LocalHttpServer {
  public:
    using Handler = void (*)(const std::string &request, int fd, LocalHttpServer *server);

    explicit LocalHttpServer(Handler handler) : handler(handler) {
        listenFd = socket(AF_INET, SOCK_STREAM, 0);
        int yes = 1;
        setsockopt(listenFd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        addr.sin_port = 0;
        bind(listenFd, (sockaddr *)&addr, sizeof(addr));
        socklen_t len = sizeof(addr);
        getsockname(listenFd, (sockaddr *)&addr, &len);
        port = ntohs(addr.sin_port);
        listen(listenFd, 16);
        thread = std::thread([this] { serve(); });
    }

    ~LocalHttpServer() { closeServer(); }

    void closeServer() {
        if (listenFd >= 0) {
            shutdown(listenFd, SHUT_RDWR);
            close(listenFd);
            listenFd = -1;
        }
        if (thread.joinable()) {
            thread.join();
        }
    }

    int port = 0;
    std::mutex mutex;
    std::vector<std::string> requests;
    std::vector<std::string> bodies;
    std::mutex gateMutex;
    std::condition_variable gate;
    bool released = false;

    void release() {
        std::lock_guard<std::mutex> lock(gateMutex);
        released = true;
        gate.notify_all();
    }

    void waitReleased() {
        std::unique_lock<std::mutex> lock(gateMutex);
        gate.wait(lock, [&] { return released; });
    }

  private:
    void serve() {
        while (listenFd >= 0) {
            int fd = accept(listenFd, nullptr, nullptr);
            if (fd < 0) {
                return;
            }
            std::thread([this, fd] {
                std::string request = readHeaders(fd);
                std::string body = readExact(fd, contentLengthOf(request));
                {
                    std::lock_guard<std::mutex> lock(mutex);
                    requests.push_back(request);
                    bodies.push_back(body);
                }
                handler(request, fd, this);
                close(fd);
            }).detach();
        }
    }

    int listenFd = -1;
    Handler handler;
    std::thread thread;
};

static NSString *origin(int port) {
    return [NSString stringWithFormat:@"http://127.0.0.1:%d", port];
}

static NSData *readAll(DroverHttpSessions *sessions, NSString *requestId) {
    NSMutableData *out = [NSMutableData data];
    while (true) {
        NSError *error = nil;
        NSData *chunk = [sessions read:requestId error:&error];
        expect(error == nil, "read succeeded");
        if (chunk == nil) {
            break;
        }
        [out appendData:chunk];
    }
    return out;
}

static void testSplitCookies() {
    NSArray *cookies = DroverSplitSetCookieHeader(
        @"Session=beta; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/, XSRF-TOKEN=alpha; Path=/; HttpOnly");
    expect(cookies.count == 2, "two cookies after Expires comma");
    expect([cookies[0] containsString:@"Expires=Wed, 21 Oct 2099 07:28:00 GMT"], "Expires date stays intact");
    expect([cookies[1] hasPrefix:@"XSRF-TOKEN=alpha"], "second cookie starts at the next name");
}

static void handleCookies(const std::string &request, int fd, LocalHttpServer *) {
    if (request.find("GET /api/next") != std::string::npos) {
        writeAll(fd, "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n");
        return;
    }
    writeAll(fd,
             "HTTP/1.1 200 OK\r\n"
             "Content-Type: application/json\r\n"
             "Set-Cookie: XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure\r\n"
             "Set-Cookie: Session=beta; Expires=Wed, 21 Oct 2099 07:28:00 GMT; Path=/\r\n"
             "Content-Length: 2\r\n"
             "Connection: close\r\n"
             "\r\n"
             "{}");
}

static void testCookiesAndNoReplay() {
    LocalHttpServer server(handleCookies);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"one"
                                      url:[origin(server.port) stringByAppendingString:@"/api/session"]
                                   method:@"GET"
                                  headers:@{}
                                     body:nil
                                    error:&error];
    expect(error == nil && head.status == 200, "cookie response opened");
    expect(head.setCookies.count == 2, "native layer returns each Set-Cookie");
    expect([head.setCookies[0] containsString:@"XSRF-TOKEN=alpha"], "first cookie preserved");
    expect([head.setCookies[1] containsString:@"Expires=Wed, 21 Oct 2099 07:28:00 GMT"], "Expires comma preserved");
    expect(head.headers[@"Set-Cookie"] == nil && head.headers[@"set-cookie"] == nil, "Set-Cookie is not folded into headers");
    NSString *body = [[NSString alloc] initWithData:readAll(sessions, @"one") encoding:NSUTF8StringEncoding];
    expect([body isEqualToString:@"{}"], "cookie response body");

    DroverHttpHead *next = [sessions open:@"two"
                                      url:[origin(server.port) stringByAppendingString:@"/api/next"]
                                   method:@"GET"
                                  headers:@{@"Cookie" : @"XSRF-TOKEN=alpha"}
                                     body:nil
                                    error:&error];
    expect(error == nil && next.status == 204, "follow-up opened");
    expect([sessions read:@"two" error:&error] == nil, "empty follow-up body");
    [sessions close];

    std::lock_guard<std::mutex> lock(server.mutex);
    expect(server.requests.size() == 2, "two requests reached the server");
    if (server.requests.size() == 2) {
        expect(server.requests[1].find("Cookie: XSRF-TOKEN=alpha") != std::string::npos, "caller cookie is sent");
        expect(server.requests[1].find("Session=beta") == std::string::npos, "stored cookie is not replayed");
        BOOL leaked = NO;
        for (NSHTTPCookie *cookie in [NSHTTPCookieStorage sharedHTTPCookieStorage].cookies) {
            if ([cookie.name isEqualToString:@"XSRF-TOKEN"] || [cookie.name isEqualToString:@"Session"]) {
                leaked = YES;
            }
        }
        expect(!leaked, "global cookie store did not keep the response cookies");
    }
}

static void handleRedirect(const std::string &, int fd, LocalHttpServer *server) {
    std::string location = "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:" + std::to_string(server->port) +
                           "/api/landed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
    writeAll(fd, location);
}

static void testRedirects() {
    LocalHttpServer server(handleRedirect);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"redir"
                                      url:[origin(server.port) stringByAppendingString:@"/api/start"]
                                   method:@"GET"
                                  headers:@{}
                                     body:nil
                                    error:&error];
    expect(error == nil && head.status == 302, "redirect status is returned");
    expect([head.headers[@"Location"] containsString:@"/api/landed"] || [head.headers[@"location"] containsString:@"/api/landed"],
           "Location is exposed");
    [sessions close];
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    std::lock_guard<std::mutex> lock(server.mutex);
    expect(server.requests.size() == 1, "redirect is not followed");
    expect(server.requests[0].find("GET /api/start") != std::string::npos, "original path was requested");
}

static void handleSse(const std::string &, int fd, LocalHttpServer *server) {
    writeAll(fd, "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n");
    std::string first = "id: 1\ndata: one\n\n";
    char header[16];
    snprintf(header, sizeof(header), "%lx\r\n", (unsigned long)first.size());
    writeAll(fd, std::string(header) + first + "\r\n");
    server->waitReleased();
    std::string second = "id: 2\ndata: two\n\n";
    snprintf(header, sizeof(header), "%lx\r\n", (unsigned long)second.size());
    writeAll(fd, std::string(header) + second + "\r\n0\r\n\r\n");
}

static void testIncrementalSse() {
    LocalHttpServer server(handleSse);
    DroverHttpSessions *sessions = [[DroverHttpSessions alloc] initWithMaxChunkBytes:64 maxQueuedBytes:256];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"sse"
                                      url:[origin(server.port) stringByAppendingString:@"/api/events"]
                                   method:@"GET"
                                  headers:@{@"Accept" : @"text/event-stream"}
                                     body:nil
                                    error:&error];
    expect(error == nil && head.status == 200, "sse opened");
    NSMutableString *seen = [NSMutableString string];
    NSData *first = [sessions read:@"sse" error:&error];
    expect(error == nil && first.length > 0, "first sse chunk arrived before the second event");
    [seen appendString:[[NSString alloc] initWithData:first encoding:NSUTF8StringEncoding]];
    expect([seen containsString:@"data: one"], "first event is readable immediately");
    expect(![seen containsString:@"data: two"], "second event is still held");
    server.release();
    while (true) {
        NSData *chunk = [sessions read:@"sse" error:&error];
        expect(error == nil, "sse read continued");
        if (chunk == nil) {
            break;
        }
        [seen appendString:[[NSString alloc] initWithData:chunk encoding:NSUTF8StringEncoding]];
    }
    expect([seen containsString:@"data: two"], "second event arrived after release");
    [sessions close];
}

static void handleHold(const std::string &, int fd, LocalHttpServer *) {
    char buf[64];
    while (recv(fd, buf, sizeof(buf), 0) > 0) {
    }
}

static void testCancelBeforeHeaders() {
    LocalHttpServer server(handleHold);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    std::atomic<bool> cancelled{false};
    std::thread worker([&] {
        NSError *error = nil;
        DroverHttpHead *head = [sessions open:@"held"
                                          url:[origin(server.port) stringByAppendingString:@"/api/events"]
                                       method:@"GET"
                                      headers:@{}
                                         body:nil
                                        error:&error];
        cancelled = head == nil && [error.localizedDescription isEqualToString:DroverHttpCancelledMessage];
    });
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (std::chrono::steady_clock::now() < deadline) {
        std::lock_guard<std::mutex> lock(server.mutex);
        if (!server.requests.empty()) {
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    [sessions cancel:@"held"];
    worker.join();
    expect(cancelled.load(), "cancel before headers stops open");
    [sessions close];
}

static void handleHeldStream(const std::string &, int fd, LocalHttpServer *) {
    writeAll(fd, "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n");
    char buf[64];
    while (recv(fd, buf, sizeof(buf), 0) > 0) {
    }
}

static void testCancelHeldRead() {
    LocalHttpServer server(handleHeldStream);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"stream"
                                      url:[origin(server.port) stringByAppendingString:@"/api/events"]
                                   method:@"GET"
                                  headers:@{}
                                     body:nil
                                    error:&error];
    expect(error == nil && head.status == 200, "held stream opened");
    NSData *first = [sessions read:@"stream" error:&error];
    NSString *text = [[NSString alloc] initWithData:first encoding:NSUTF8StringEncoding];
    expect([text isEqualToString:@"hello"], "held stream first chunk");
    std::atomic<bool> cancelled{false};
    std::thread worker([&] {
        NSError *readError = nil;
        NSData *chunk = [sessions read:@"stream" error:&readError];
        cancelled = chunk == nil && [readError.localizedDescription isEqualToString:DroverHttpCancelledMessage];
    });
    std::this_thread::sleep_for(std::chrono::milliseconds(100));
    [sessions cancel:@"stream"];
    worker.join();
    expect(cancelled.load(), "cancel unblocks a held read");
    [sessions close];
}

static void testEarlyCancel() {
    LocalHttpServer server(handleCookies);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    [sessions cancel:@"early"];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"early"
                                      url:[origin(server.port) stringByAppendingString:@"/api/session"]
                                   method:@"GET"
                                  headers:@{}
                                     body:nil
                                    error:&error];
    expect(head == nil && [error.localizedDescription isEqualToString:DroverHttpCancelledMessage], "early cancel skips connect");
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    std::lock_guard<std::mutex> lock(server.mutex);
    expect(server.requests.empty(), "early cancel never contacted the server");
    [sessions close];
}

static void handleLarge(const std::string &, int fd, LocalHttpServer *) {
    std::string body(32 * 1024, 'a');
    std::string response = "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: " +
                           std::to_string(body.size()) + "\r\nConnection: close\r\n\r\n" + body;
    writeAll(fd, response);
}

static void testBoundedReads() {
    LocalHttpServer server(handleLarge);
    DroverHttpSessions *sessions = [[DroverHttpSessions alloc] initWithMaxChunkBytes:1024 maxQueuedBytes:2048];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"large"
                                      url:[origin(server.port) stringByAppendingString:@"/api/blob"]
                                   method:@"GET"
                                  headers:@{}
                                     body:nil
                                    error:&error];
    expect(error == nil && head.status == 200, "large body opened");
    NSUInteger total = 0;
    NSUInteger parts = 0;
    while (true) {
        NSData *chunk = [sessions read:@"large" error:&error];
        expect(error == nil, "large body read");
        if (chunk == nil) {
            break;
        }
        expect(chunk.length <= 1024, "chunk stays within the bound");
        total += chunk.length;
        parts++;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    expect(total == 32 * 1024, "bounded reads still deliver the whole body");
    expect(parts > 1, "body arrived in more than one chunk");
    [sessions close];
}

static void testFailClosed() {
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"secret"
                                      url:@"https://user:secret-password@example.test/api/session"
                                   method:@"GET"
                                  headers:@{}
                                     body:nil
                                    error:&error];
    expect(head == nil && [error.localizedDescription isEqualToString:DroverHttpOpenFailedMessage], "URL credentials refused");
    expect(![error.localizedDescription containsString:@"secret"], "credential error hides the password");

    head = [sessions open:@"inject"
                      url:@"http://127.0.0.1/api/session"
                   method:@"GET"
                  headers:@{@"X-Test" : @"bad\r\nCookie: stolen"}
                     body:nil
                    error:&error];
    expect(head == nil && [error.localizedDescription isEqualToString:DroverHttpOpenFailedMessage], "split header refused");
    expect(![error.localizedDescription containsString:@"stolen"], "header error hides the value");

    head = [sessions open:@"remote-http"
                      url:@"http://example.test/api/session"
                   method:@"GET"
                  headers:@{}
                     body:nil
                    error:&error];
    expect(head == nil, "non-loopback HTTP refused");

    int closed = socket(AF_INET, SOCK_STREAM, 0);
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;
    bind(closed, (sockaddr *)&addr, sizeof(addr));
    socklen_t len = sizeof(addr);
    getsockname(closed, (sockaddr *)&addr, &len);
    int port = ntohs(addr.sin_port);
    close(closed);
    head = [sessions open:@"closed"
                      url:[origin(port) stringByAppendingString:@"/api/session"]
                   method:@"GET"
                  headers:@{@"Authorization" : @"Bearer secret-token", @"Cookie" : @"Session=secret-cookie"}
                     body:nil
                    error:&error];
    expect(head == nil && [error.localizedDescription isEqualToString:DroverHttpConnectFailedMessage], "closed port fails closed");
    expect(![error.localizedDescription containsString:@"secret"], "connect error hides secrets");
    [sessions close];
}

static const unsigned char kBinaryPayload[] = {0x00, 0xff, 0x80, 0xc3, 0x28, 0x0a, 0x7f, 0xfe, 0x01, 0x00};

static void handleBinaryEcho(const std::string &request, int fd, LocalHttpServer *server) {
    std::string body;
    {
        std::lock_guard<std::mutex> lock(server->mutex);
        if (!server->bodies.empty()) {
            body = server->bodies.back();
        }
    }
    if (request.find("POST /api/upload") != std::string::npos) {
        std::string response = "HTTP/1.1 201 Created\r\nContent-Type: application/json\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{\"ok\":true}";
        writeAll(fd, response);
        return;
    }
    std::string payload(reinterpret_cast<const char *>(kBinaryPayload), sizeof(kBinaryPayload));
    std::string response = "HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: " +
                           std::to_string(payload.size()) + "\r\nConnection: close\r\n\r\n" + payload;
    writeAll(fd, response);
}

static void testBinaryFidelity() {
    NSData *decoded = DroverHttpDecodeBodyBase64(@"AP+AwygKf/4BAA==");
    expect(decoded != nil && decoded.length == sizeof(kBinaryPayload), "base64 decode keeps non-UTF8 bytes");
    expect(decoded != nil && memcmp(decoded.bytes, kBinaryPayload, sizeof(kBinaryPayload)) == 0, "decoded payload matches");
    expect(DroverHttpDecodeBodyBase64(@"@@@") == nil, "invalid base64 is refused");
    expect(DroverHttpDecodeBodyBase64(@"AP+AwygKf/4BAA======") == nil, "padded junk is refused");

    LocalHttpServer server(handleBinaryEcho);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSData *payload = [NSData dataWithBytes:kBinaryPayload length:sizeof(kBinaryPayload)];
    NSError *error = nil;
    DroverHttpHead *posted = [sessions open:@"bin-up"
                                        url:[origin(server.port) stringByAppendingString:@"/api/upload"]
                                     method:@"POST"
                                    headers:@{
                                        @"Content-Type" : @"application/octet-stream",
                                        @"Content-Length" : [NSString stringWithFormat:@"%lu", (unsigned long)payload.length],
                                        @"Authorization" : @"Bearer secret-token",
                                    }
                                       body:payload
                                      error:&error];
    expect(error == nil && posted.status == 201, "binary upload opened");
    NSString *reply = [[NSString alloc] initWithData:readAll(sessions, @"bin-up") encoding:NSUTF8StringEncoding];
    expect([reply isEqualToString:@"{\"ok\":true}"], "binary upload JSON reply");

    DroverHttpHead *downloaded = [sessions open:@"bin-down"
                                            url:[origin(server.port) stringByAppendingString:@"/api/file"]
                                         method:@"GET"
                                        headers:@{@"Accept" : @"*/*"}
                                           body:nil
                                          error:&error];
    expect(error == nil && downloaded.status == 200, "binary download opened");
    NSData *got = readAll(sessions, @"bin-down");
    expect(got.length == sizeof(kBinaryPayload) && memcmp(got.bytes, kBinaryPayload, sizeof(kBinaryPayload)) == 0,
           "download preserves non-UTF8 bytes");
    [sessions close];

    std::lock_guard<std::mutex> lock(server.mutex);
    expect(server.requests.size() == 2, "upload and download reached the server");
    if (server.bodies.size() >= 1) {
        expect(server.bodies[0].size() == sizeof(kBinaryPayload), "server received the declared length");
        expect(server.bodies[0] == std::string(reinterpret_cast<const char *>(kBinaryPayload), sizeof(kBinaryPayload)),
               "server received the exact upload bytes");
        expect(server.requests[0].find("Authorization: Bearer secret-token") != std::string::npos, "caller bearer is sent");
    }
}

static void handleJsonPost(const std::string &, int fd, LocalHttpServer *) {
    writeAll(fd, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}");
}

static void testJsonBodyStillUtf8() {
    LocalHttpServer server(handleJsonPost);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSData *body = [@"{\"email\":\"ada@example.com\"}" dataUsingEncoding:NSUTF8StringEncoding];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"json"
                                      url:[origin(server.port) stringByAppendingString:@"/api/session"]
                                   method:@"POST"
                                  headers:@{@"Content-Type" : @"application/json"}
                                     body:body
                                    error:&error];
    expect(error == nil && head.status == 200, "json post opened");
    expect(readAll(sessions, @"json").length == 2, "json post reply");
    [sessions close];
    std::lock_guard<std::mutex> lock(server.mutex);
    expect(server.bodies.size() == 1 && server.bodies[0] == "{\"email\":\"ada@example.com\"}", "json body stays UTF-8");
}

static void testBinaryRedirectAndCancel() {
    LocalHttpServer redirect(handleRedirect);
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSData *payload = [NSData dataWithBytes:kBinaryPayload length:sizeof(kBinaryPayload)];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"bin-redir"
                                      url:[origin(redirect.port) stringByAppendingString:@"/api/upload"]
                                   method:@"POST"
                                  headers:@{@"Content-Type" : @"application/octet-stream"}
                                     body:payload
                                    error:&error];
    expect(error == nil && head.status == 302, "binary upload redirect status is returned");
    [sessions close];
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
    {
        std::lock_guard<std::mutex> lock(redirect.mutex);
        expect(redirect.requests.size() == 1, "binary upload redirect is not followed");
    }

    LocalHttpServer held(handleHold);
    sessions = [DroverHttpSessions new];
    std::atomic<bool> cancelled{false};
    std::thread worker([&] {
        NSError *openError = nil;
        DroverHttpHead *opened = [sessions open:@"bin-held"
                                            url:[origin(held.port) stringByAppendingString:@"/api/upload"]
                                         method:@"POST"
                                        headers:@{@"Authorization" : @"Bearer secret-token"}
                                           body:payload
                                          error:&openError];
        cancelled = opened == nil && [openError.localizedDescription isEqualToString:DroverHttpCancelledMessage];
        expect(![openError.localizedDescription containsString:@"secret"], "cancel error hides the bearer");
    });
    auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (std::chrono::steady_clock::now() < deadline) {
        std::lock_guard<std::mutex> lock(held.mutex);
        if (!held.requests.empty()) {
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
    [sessions cancel:@"bin-held"];
    worker.join();
    expect(cancelled.load(), "cancel stops a binary upload before headers");
    [sessions close];
}

static void testOversizedBinaryRefused() {
    DroverHttpSessions *sessions = [DroverHttpSessions new];
    NSMutableData *huge = [NSMutableData dataWithLength:DroverHttpMaxBodyBytes + 1];
    NSError *error = nil;
    DroverHttpHead *head = [sessions open:@"huge"
                                      url:@"http://127.0.0.1:9/api/upload"
                                   method:@"POST"
                                  headers:@{}
                                     body:huge
                                    error:&error];
    expect(head == nil && [error.localizedDescription isEqualToString:DroverHttpOpenFailedMessage], "oversized body refused");
    [sessions close];
}

int main() {
    @autoreleasepool {
        testSplitCookies();
        testCookiesAndNoReplay();
        testRedirects();
        testIncrementalSse();
        testCancelBeforeHeaders();
        testCancelHeldRead();
        testEarlyCancel();
        testBoundedReads();
        testFailClosed();
        testBinaryFidelity();
        testJsonBodyStillUtf8();
        testBinaryRedirectAndCancel();
        testOversizedBinaryRefused();
        if (failures == 0) {
            fprintf(stdout, "DroverHttpCheck passed\n");
            return 0;
        }
        fprintf(stderr, "%d checks failed\n", failures);
        return 1;
    }
}
