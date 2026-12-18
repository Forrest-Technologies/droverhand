#import "DroverSocket.h"

NSString *const DroverSocketErrorDomain = @"DroverSocket";
NSString *const DroverSocketOpenFailedMessage = @"The call could not be connected. Try again.";
NSString *const DroverSocketReadFailedMessage = @"The call could not be connected. Try again.";
NSString *const DroverSocketSendFailedMessage = @"The call could not be connected. Try again.";
NSString *const DroverSocketCancelledMessage = @"The request was cancelled.";
NSString *const DroverSocketConnectFailedMessage = @"The call could not be connected. Try again.";
const NSUInteger DroverSocketMaxFrameBytes = 1024 * 1024;

static const NSUInteger DroverSocketMaxQueuedBytes = 4 * 1024 * 1024;

static NSError *DroverSocketError(NSInteger code, NSString *message) {
    return [NSError errorWithDomain:DroverSocketErrorDomain code:code userInfo:@{NSLocalizedDescriptionKey : message}];
}

static BOOL DroverSocketHasCtl(NSString *value) {
    for (NSUInteger i = 0; i < value.length; i++) {
        unichar c = [value characterAtIndex:i];
        if (c < 32 || c == 127) {
            return YES;
        }
    }
    return NO;
}

static BOOL DroverSocketLoopbackHost(NSString *host) {
    NSString *name = host.lowercaseString;
    return [name isEqualToString:@"localhost"] || [name isEqualToString:@"127.0.0.1"] || [name isEqualToString:@"::1"] ||
           [name isEqualToString:@"[::1]"];
}

static BOOL DroverSocketForbiddenHeader(NSString *name) {
    NSString *lower = name.lowercaseString;
    return [lower isEqualToString:@"origin"] || [lower isEqualToString:@"cookie2"];
}

@interface DroverSocketMessage ()
@property(nonatomic, readwrite) BOOL text;
@property(nonatomic, readwrite, nullable) NSString *string;
@property(nonatomic, readwrite, nullable) NSData *data;
@end

@implementation DroverSocketMessage
@end

@interface DroverSocketLink : NSObject
@property(nonatomic, copy) NSString *socketId;
@property(nonatomic, strong) NSURLSessionWebSocketTask *task;
@property(nonatomic, strong) NSCondition *condition;
@property(nonatomic, strong) NSMutableArray<DroverSocketMessage *> *inbox;
@property(nonatomic) NSUInteger queuedBytes;
@property(nonatomic) BOOL opened;
@property(nonatomic) BOOL finished;
@property(nonatomic) BOOL cancelled;
@property(nonatomic, strong, nullable) NSError *failure;
@end

@implementation DroverSocketLink
- (instancetype)init {
    self = [super init];
    if (self) {
        _condition = [NSCondition new];
        _inbox = [NSMutableArray array];
    }
    return self;
}

- (void)fail:(NSError *)error {
    [self.condition lock];
    if (!self.cancelled && self.failure == nil) {
        self.failure = error;
    }
    self.finished = YES;
    [self.condition broadcast];
    [self.condition unlock];
}

- (void)markOpened {
    [self.condition lock];
    self.opened = YES;
    [self.condition broadcast];
    [self.condition unlock];
}

- (void)markClosed {
    [self.condition lock];
    self.finished = YES;
    [self.condition broadcast];
    [self.condition unlock];
}

- (void)enqueue:(DroverSocketMessage *)message {
    NSUInteger size = message.text ? [message.string lengthOfBytesUsingEncoding:NSUTF8StringEncoding] : message.data.length;
    [self.condition lock];
    if (self.cancelled || self.finished) {
        [self.condition unlock];
        return;
    }
    if (size > DroverSocketMaxFrameBytes || self.queuedBytes + size > DroverSocketMaxQueuedBytes) {
        self.failure = DroverSocketError(4, DroverSocketReadFailedMessage);
        self.finished = YES;
        [self.condition broadcast];
        [self.condition unlock];
        [self.task cancel];
        return;
    }
    [self.inbox addObject:message];
    self.queuedBytes += size;
    [self.condition broadcast];
    [self.condition unlock];
}
@end

@interface DroverSocketSessions () <NSURLSessionTaskDelegate, NSURLSessionWebSocketDelegate>
@property(nonatomic, strong) NSURLSession *session;
@property(nonatomic, strong) NSMutableDictionary<NSString *, DroverSocketLink *> *links;
@property(nonatomic, strong) NSMutableDictionary<NSNumber *, NSString *> *tasks;
@property(nonatomic, strong) NSCondition *mapCondition;
@end

@implementation DroverSocketSessions

- (instancetype)init {
    self = [super init];
    if (self) {
        _links = [NSMutableDictionary dictionary];
        _tasks = [NSMutableDictionary dictionary];
        _mapCondition = [NSCondition new];
        NSURLSessionConfiguration *config = [NSURLSessionConfiguration ephemeralSessionConfiguration];
        config.HTTPCookieStorage = nil;
        config.HTTPShouldSetCookies = NO;
        config.HTTPCookieAcceptPolicy = NSHTTPCookieAcceptPolicyNever;
        config.URLCache = nil;
        config.requestCachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
        config.timeoutIntervalForRequest = 60;
        config.timeoutIntervalForResource = 60 * 60 * 24;
        NSOperationQueue *queue = [NSOperationQueue new];
        queue.maxConcurrentOperationCount = 1;
        queue.name = @"drover.socket";
        _session = [NSURLSession sessionWithConfiguration:config delegate:self delegateQueue:queue];
    }
    return self;
}

- (void)dealloc {
    [self closeAll];
}

- (nullable NSURLRequest *)requestWithURL:(NSString *)url
                                  headers:(NSDictionary<NSString *, NSString *> *)headers
                                    error:(NSError **)error {
    NSURL *parsed = [NSURL URLWithString:url];
    if (parsed == nil || parsed.scheme.length == 0 || parsed.host.length == 0) {
        if (error) {
            *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
        }
        return nil;
    }
    NSString *scheme = parsed.scheme.lowercaseString;
    BOOL wss = [scheme isEqualToString:@"wss"];
    BOOL loopbackWs = [scheme isEqualToString:@"ws"] && DroverSocketLoopbackHost(parsed.host);
    if (!wss && !loopbackWs) {
        if (error) {
            *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
        }
        return nil;
    }
    if (parsed.user.length > 0 || parsed.password.length > 0) {
        if (error) {
            *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
        }
        return nil;
    }
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:parsed];
    request.HTTPShouldHandleCookies = NO;
    request.cachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
    for (id name in headers) {
        id value = headers[name];
        if (![name isKindOfClass:[NSString class]] || ![value isKindOfClass:[NSString class]]) {
            if (error) {
                *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
            }
            return nil;
        }
        NSString *header = (NSString *)name;
        NSString *text = (NSString *)value;
        if (header.length == 0 || DroverSocketHasCtl(header) || DroverSocketHasCtl(text) ||
            [header rangeOfString:@":"].location != NSNotFound) {
            if (error) {
                *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
            }
            return nil;
        }
        if (DroverSocketForbiddenHeader(header)) {
            continue;
        }
        [request setValue:text forHTTPHeaderField:header];
    }
    [request setValue:nil forHTTPHeaderField:@"Origin"];
    return request;
}

- (BOOL)open:(NSString *)socketId
         url:(NSString *)url
     headers:(NSDictionary<NSString *, NSString *> *)headers
       error:(NSError **)error {
    if (socketId.length == 0) {
        if (error) {
            *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
        }
        return NO;
    }
    NSURLRequest *request = [self requestWithURL:url headers:headers ?: @{} error:error];
    if (request == nil) {
        return NO;
    }
    DroverSocketLink *link = [DroverSocketLink new];
    link.socketId = socketId;
    NSURLSessionWebSocketTask *task = [self.session webSocketTaskWithRequest:request];
    task.maximumMessageSize = DroverSocketMaxFrameBytes;
    link.task = task;
    [self.mapCondition lock];
    if (self.links[socketId] != nil) {
        [self.mapCondition unlock];
        [task cancel];
        if (error) {
            *error = DroverSocketError(2, DroverSocketOpenFailedMessage);
        }
        return NO;
    }
    self.links[socketId] = link;
    self.tasks[@(task.taskIdentifier)] = socketId;
    [self.mapCondition unlock];
    [task resume];
    [link.condition lock];
    while (!link.opened && link.failure == nil && !link.cancelled && !link.finished) {
        [link.condition wait];
    }
    BOOL opened = link.opened && link.failure == nil && !link.cancelled;
    NSError *failure = link.failure;
    BOOL cancelled = link.cancelled;
    [link.condition unlock];
    if (!opened) {
        [self close:socketId];
        if (error) {
            *error = cancelled ? DroverSocketError(1, DroverSocketCancelledMessage)
                               : (failure ?: DroverSocketError(3, DroverSocketConnectFailedMessage));
        }
        return NO;
    }
    return YES;
}

- (BOOL)send:(NSString *)socketId text:(NSString *)text data:(NSData *)data error:(NSError **)error {
    DroverSocketLink *link = [self linkForId:socketId];
    if (link == nil) {
        if (error) {
            *error = DroverSocketError(4, DroverSocketSendFailedMessage);
        }
        return NO;
    }
    if ((text == nil) == (data == nil)) {
        if (error) {
            *error = DroverSocketError(4, DroverSocketSendFailedMessage);
        }
        return NO;
    }
    NSUInteger size = text != nil ? [text lengthOfBytesUsingEncoding:NSUTF8StringEncoding] : data.length;
    if (size > DroverSocketMaxFrameBytes) {
        if (error) {
            *error = DroverSocketError(4, DroverSocketSendFailedMessage);
        }
        return NO;
    }
    NSURLSessionWebSocketMessage *message =
        text != nil ? [[NSURLSessionWebSocketMessage alloc] initWithString:text]
                    : [[NSURLSessionWebSocketMessage alloc] initWithData:data];
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block NSError *sendError = nil;
    [link.task sendMessage:message
         completionHandler:^(NSError *problem) {
             sendError = problem;
             dispatch_semaphore_signal(done);
         }];
    dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER);
    if (sendError != nil) {
        if (error) {
            *error = DroverSocketError(4, DroverSocketSendFailedMessage);
        }
        return NO;
    }
    return YES;
}

- (nullable DroverSocketMessage *)receive:(NSString *)socketId error:(NSError **)error {
    DroverSocketLink *link = [self linkForId:socketId];
    if (link == nil) {
        if (error) {
            *error = DroverSocketError(4, DroverSocketReadFailedMessage);
        }
        return nil;
    }
    [link.condition lock];
    while (link.inbox.count == 0 && link.failure == nil && !link.cancelled && !link.finished) {
        [link.condition wait];
    }
    if (link.cancelled) {
        [link.condition unlock];
        if (error) {
            *error = DroverSocketError(1, DroverSocketCancelledMessage);
        }
        return nil;
    }
    if (link.failure != nil) {
        NSError *failure = link.failure;
        [link.condition unlock];
        if (error) {
            *error = failure;
        }
        return nil;
    }
    if (link.inbox.count == 0) {
        [link.condition unlock];
        return nil;
    }
    DroverSocketMessage *message = link.inbox.firstObject;
    [link.inbox removeObjectAtIndex:0];
    NSUInteger size = message.text ? [message.string lengthOfBytesUsingEncoding:NSUTF8StringEncoding] : message.data.length;
    if (link.queuedBytes >= size) {
        link.queuedBytes -= size;
    } else {
        link.queuedBytes = 0;
    }
    [link.condition unlock];
    return message;
}

- (void)close:(NSString *)socketId {
    [self.mapCondition lock];
    DroverSocketLink *link = self.links[socketId];
    if (link != nil) {
        [self.links removeObjectForKey:socketId];
        [self.tasks removeObjectForKey:@(link.task.taskIdentifier)];
    }
    [self.mapCondition unlock];
    if (link == nil) {
        return;
    }
    [link.condition lock];
    link.cancelled = YES;
    link.finished = YES;
    [link.condition broadcast];
    [link.condition unlock];
    [link.task cancelWithCloseCode:NSURLSessionWebSocketCloseCodeNormalClosure reason:nil];
}

- (void)closeAll {
    [self.mapCondition lock];
    NSArray<DroverSocketLink *> *open = self.links.allValues;
    [self.links removeAllObjects];
    [self.tasks removeAllObjects];
    [self.mapCondition unlock];
    for (DroverSocketLink *link in open) {
        [link.condition lock];
        link.cancelled = YES;
        link.finished = YES;
        [link.condition broadcast];
        [link.condition unlock];
        [link.task cancelWithCloseCode:NSURLSessionWebSocketCloseCodeGoingAway reason:nil];
    }
    [self.session invalidateAndCancel];
}

- (nullable DroverSocketLink *)linkForId:(NSString *)socketId {
    [self.mapCondition lock];
    DroverSocketLink *link = self.links[socketId];
    [self.mapCondition unlock];
    return link;
}

- (nullable DroverSocketLink *)linkForTask:(NSURLSessionTask *)task {
    [self.mapCondition lock];
    NSString *socketId = self.tasks[@(task.taskIdentifier)];
    DroverSocketLink *link = socketId == nil ? nil : self.links[socketId];
    [self.mapCondition unlock];
    return link;
}

- (void)receiveNext:(DroverSocketLink *)link {
    __weak DroverSocketSessions *weakSelf = self;
    [link.task receiveMessageWithCompletionHandler:^(NSURLSessionWebSocketMessage *message, NSError *error) {
        DroverSocketSessions *strong = weakSelf;
        if (strong == nil) {
            return;
        }
        if (error != nil) {
            if (error.code == NSURLErrorCancelled || link.cancelled) {
                [link markClosed];
                return;
            }
            [link fail:DroverSocketError(5, DroverSocketReadFailedMessage)];
            return;
        }
        if (message == nil) {
            [link markClosed];
            return;
        }
        DroverSocketMessage *next = [DroverSocketMessage new];
        if (message.type == NSURLSessionWebSocketMessageTypeString) {
            next.text = YES;
            next.string = message.string ?: @"";
        } else {
            next.text = NO;
            next.data = message.data ?: [NSData data];
        }
        [link enqueue:next];
        [link.condition lock];
        BOOL keep = !link.cancelled && !link.finished && link.failure == nil;
        [link.condition unlock];
        if (keep) {
            [strong receiveNext:link];
        }
    }];
}

- (void)URLSession:(NSURLSession *)session
                          task:(NSURLSessionTask *)task
    willPerformHTTPRedirection:(NSHTTPURLResponse *)response
                    newRequest:(NSURLRequest *)request
             completionHandler:(void (^)(NSURLRequest *_Nullable))completionHandler {
    completionHandler(nil);
}

- (void)URLSession:(NSURLSession *)session
       webSocketTask:(NSURLSessionWebSocketTask *)webSocketTask
    didOpenWithProtocol:(NSString *)protocol {
    DroverSocketLink *link = [self linkForTask:webSocketTask];
    if (link == nil) {
        return;
    }
    [link markOpened];
    [self receiveNext:link];
}

- (void)URLSession:(NSURLSession *)session
          webSocketTask:(NSURLSessionWebSocketTask *)webSocketTask
    didCloseWithCode:(NSURLSessionWebSocketCloseCode)closeCode
              reason:(NSData *)reason {
    DroverSocketLink *link = [self linkForTask:webSocketTask];
    [link markClosed];
}

- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task didCompleteWithError:(NSError *)error {
    DroverSocketLink *link = [self linkForTask:task];
    if (link == nil) {
        return;
    }
    [link.condition lock];
    BOOL opened = link.opened;
    BOOL cancelled = link.cancelled;
    [link.condition unlock];
    if (cancelled || error.code == NSURLErrorCancelled) {
        [link markClosed];
        return;
    }
    if (error != nil) {
        [link fail:DroverSocketError(5, opened ? DroverSocketReadFailedMessage : DroverSocketConnectFailedMessage)];
        return;
    }
    [link markClosed];
}

@end
