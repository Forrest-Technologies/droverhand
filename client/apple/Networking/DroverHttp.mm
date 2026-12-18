#import "DroverHttp.h"

NSString *const DroverHttpErrorDomain = @"DroverHttp";
NSString *const DroverHttpOpenFailedMessage = @"The request could not be opened.";
NSString *const DroverHttpReadFailedMessage = @"The response could not be read.";
NSString *const DroverHttpCancelledMessage = @"The request was cancelled.";
NSString *const DroverHttpConnectFailedMessage = @"Couldn’t connect.";
const NSUInteger DroverHttpMaxBodyBytes = 64 * 1024 * 1024;

static const NSUInteger DroverHttpDefaultChunkBytes = 16 * 1024;
static const NSUInteger DroverHttpDefaultQueuedBytes = 64 * 1024;

static NSError *DroverHttpError(NSInteger code, NSString *message) {
    return [NSError errorWithDomain:DroverHttpErrorDomain code:code userInfo:@{NSLocalizedDescriptionKey : message}];
}

static BOOL DroverHttpIsTokenChar(unichar c) {
    if (c <= 32 || c >= 127) {
        return NO;
    }
    switch (c) {
        case '(':
        case ')':
        case '<':
        case '>':
        case '@':
        case ',':
        case ';':
        case ':':
        case '\\':
        case '"':
        case '/':
        case '[':
        case ']':
        case '?':
        case '=':
        case '{':
        case '}':
            return NO;
        default:
            return YES;
    }
}

NSArray<NSString *> *DroverSplitSetCookieHeader(NSString *value) {
    if (value.length == 0) {
        return @[];
    }
    NSMutableArray<NSString *> *cookies = [NSMutableArray array];
    NSUInteger start = 0;
    NSUInteger length = value.length;
    for (NSUInteger i = 0; i < length; i++) {
        if ([value characterAtIndex:i] != ',') {
            continue;
        }
        NSUInteger j = i + 1;
        while (j < length && [[NSCharacterSet whitespaceCharacterSet] characterIsMember:[value characterAtIndex:j]]) {
            j++;
        }
        NSUInteger k = j;
        while (k < length && DroverHttpIsTokenChar([value characterAtIndex:k])) {
            k++;
        }
        NSUInteger eq = k;
        while (eq < length && [[NSCharacterSet whitespaceCharacterSet] characterIsMember:[value characterAtIndex:eq]]) {
            eq++;
        }
        if (k > j && eq < length && [value characterAtIndex:eq] == '=') {
            NSString *cookie = [[value substringWithRange:NSMakeRange(start, i - start)]
                stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
            if (cookie.length > 0) {
                [cookies addObject:cookie];
            }
            start = j;
            i = j - 1;
        }
    }
    NSString *last = [[value substringFromIndex:start]
        stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if (last.length > 0) {
        [cookies addObject:last];
    }
    return cookies;
}

static BOOL DroverHttpHasCtl(NSString *value) {
    for (NSUInteger i = 0; i < value.length; i++) {
        unichar c = [value characterAtIndex:i];
        if (c < 32 || c == 127) {
            return YES;
        }
    }
    return NO;
}

NSData *DroverHttpDecodeBodyBase64(NSString *value) {
    if (value == nil) {
        return [NSData data];
    }
    if (value.length == 0) {
        return [NSData data];
    }
    NSUInteger maxChars = ((DroverHttpMaxBodyBytes + 2) / 3) * 4;
    if (value.length > maxChars || value.length % 4 != 0) {
        return nil;
    }
    NSData *decoded = [[NSData alloc] initWithBase64EncodedString:value options:0];
    if (decoded == nil || decoded.length > DroverHttpMaxBodyBytes) {
        return nil;
    }
    NSString *roundTrip = [decoded base64EncodedStringWithOptions:0];
    if (![roundTrip isEqualToString:value]) {
        return nil;
    }
    return decoded;
}

static BOOL DroverHttpLoopbackHost(NSString *host) {
    NSString *name = host.lowercaseString;
    return [name isEqualToString:@"localhost"] || [name isEqualToString:@"127.0.0.1"] || [name isEqualToString:@"::1"] ||
           [name isEqualToString:@"[::1]"];
}

@interface DroverHttpHead ()
@property(nonatomic, readwrite) NSInteger status;
@property(nonatomic, readwrite) NSDictionary<NSString *, NSString *> *headers;
@property(nonatomic, readwrite) NSArray<NSString *> *setCookies;
@end

@implementation DroverHttpHead
@end

@interface DroverHttpExchange : NSObject
@property(nonatomic, strong) NSURLSessionDataTask *task;
@property(nonatomic, strong) NSMutableArray<NSData *> *chunks;
@property(nonatomic, strong) NSCondition *condition;
@property(nonatomic) NSUInteger queuedBytes;
@property(nonatomic) NSUInteger maxChunkBytes;
@property(nonatomic) NSUInteger maxQueuedBytes;
@property(nonatomic) BOOL headersReady;
@property(nonatomic) BOOL finished;
@property(nonatomic) BOOL cancelled;
@property(nonatomic) BOOL suspended;
@property(nonatomic) NSInteger status;
@property(nonatomic, copy) NSDictionary<NSString *, NSString *> *headers;
@property(nonatomic, copy) NSArray<NSString *> *setCookies;
@property(nonatomic, strong, nullable) NSError *failure;
@end

@implementation DroverHttpExchange
- (instancetype)initWithMaxChunkBytes:(NSUInteger)maxChunkBytes maxQueuedBytes:(NSUInteger)maxQueuedBytes {
    self = [super init];
    if (self) {
        _chunks = [NSMutableArray array];
        _condition = [NSCondition new];
        _maxChunkBytes = maxChunkBytes;
        _maxQueuedBytes = maxQueuedBytes;
        _headers = @{};
        _setCookies = @[];
    }
    return self;
}

- (void)signal {
    [self.condition lock];
    [self.condition broadcast];
    [self.condition unlock];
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

- (void)cancelExchange {
    [self.condition lock];
    self.cancelled = YES;
    self.finished = YES;
    [self.chunks removeAllObjects];
    self.queuedBytes = 0;
    [self.condition broadcast];
    [self.condition unlock];
    [self.task cancel];
}

- (void)enqueue:(NSData *)data {
    if (data.length == 0) {
        return;
    }
    [self.condition lock];
    if (self.cancelled || self.finished) {
        [self.condition unlock];
        return;
    }
    NSUInteger offset = 0;
    while (offset < data.length) {
        NSUInteger take = MIN(self.maxChunkBytes, data.length - offset);
        [self.chunks addObject:[data subdataWithRange:NSMakeRange(offset, take)]];
        self.queuedBytes += take;
        offset += take;
    }
    BOOL shouldSuspend = !self.suspended && self.queuedBytes >= self.maxQueuedBytes;
    if (shouldSuspend) {
        self.suspended = YES;
    }
    [self.condition broadcast];
    [self.condition unlock];
    if (shouldSuspend) {
        [self.task suspend];
    }
}

- (nullable NSData *)readChunk:(NSError **)error {
    [self.condition lock];
    while (self.chunks.count == 0 && !self.finished && !self.cancelled && self.failure == nil) {
        [self.condition wait];
    }
    if (self.cancelled) {
        [self.condition unlock];
        if (error) {
            *error = DroverHttpError(1, DroverHttpCancelledMessage);
        }
        return nil;
    }
    if (self.failure != nil && self.chunks.count == 0) {
        NSError *failure = self.failure;
        [self.condition unlock];
        if (error) {
            *error = failure;
        }
        return nil;
    }
    if (self.chunks.count == 0) {
        [self.condition unlock];
        return nil;
    }
    NSData *chunk = self.chunks.firstObject;
    [self.chunks removeObjectAtIndex:0];
    self.queuedBytes -= chunk.length;
    BOOL shouldResume = self.suspended && self.queuedBytes < self.maxQueuedBytes / 2;
    if (shouldResume) {
        self.suspended = NO;
    }
    [self.condition unlock];
    if (shouldResume) {
        [self.task resume];
    }
    return chunk;
}
@end

@interface DroverHttpSessions () <NSURLSessionDataDelegate>
@property(nonatomic, strong) NSURLSession *session;
@property(nonatomic, strong) NSMutableDictionary<NSString *, DroverHttpExchange *> *exchanges;
@property(nonatomic, strong) NSMutableDictionary<NSNumber *, NSString *> *tasks;
@property(nonatomic, strong) NSMutableSet<NSString *> *cancelledIds;
@property(nonatomic, strong) NSCondition *mapCondition;
@property(nonatomic) NSUInteger maxChunkBytes;
@property(nonatomic) NSUInteger maxQueuedBytes;
@end

@implementation DroverHttpSessions

- (instancetype)init {
    return [self initWithMaxChunkBytes:DroverHttpDefaultChunkBytes maxQueuedBytes:DroverHttpDefaultQueuedBytes];
}

- (instancetype)initWithMaxChunkBytes:(NSUInteger)maxChunkBytes maxQueuedBytes:(NSUInteger)maxQueuedBytes {
    self = [super init];
    if (self) {
        _maxChunkBytes = MAX(maxChunkBytes, (NSUInteger)1);
        _maxQueuedBytes = MAX(maxQueuedBytes, _maxChunkBytes);
        _exchanges = [NSMutableDictionary dictionary];
        _tasks = [NSMutableDictionary dictionary];
        _cancelledIds = [NSMutableSet set];
        _mapCondition = [NSCondition new];
        NSURLSessionConfiguration *config = [NSURLSessionConfiguration ephemeralSessionConfiguration];
        config.HTTPCookieStorage = nil;
        config.HTTPShouldSetCookies = NO;
        config.HTTPCookieAcceptPolicy = NSHTTPCookieAcceptPolicyNever;
        config.URLCache = nil;
        config.requestCachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
        config.timeoutIntervalForRequest = 60 * 60 * 24 * 7;
        config.timeoutIntervalForResource = 60 * 60 * 24 * 7;
        config.HTTPMaximumConnectionsPerHost = 8;
        NSOperationQueue *queue = [NSOperationQueue new];
        queue.maxConcurrentOperationCount = 1;
        queue.name = @"drover.http";
        _session = [NSURLSession sessionWithConfiguration:config delegate:self delegateQueue:queue];
    }
    return self;
}

- (void)dealloc {
    [self close];
}

- (nullable NSURLRequest *)requestWithURL:(NSString *)url
                                   method:(NSString *)method
                                  headers:(NSDictionary<NSString *, NSString *> *)headers
                                     body:(nullable NSData *)body
                                    error:(NSError **)error {
    NSURL *parsed = [NSURL URLWithString:url];
    if (parsed == nil || parsed.scheme.length == 0 || parsed.host.length == 0) {
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    NSString *scheme = parsed.scheme.lowercaseString;
    BOOL https = [scheme isEqualToString:@"https"];
    BOOL loopbackHttp = [scheme isEqualToString:@"http"] && DroverHttpLoopbackHost(parsed.host);
    if (!https && !loopbackHttp) {
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    if (parsed.user.length > 0 || parsed.password.length > 0) {
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    NSString *verb = method.uppercaseString;
    if (verb.length == 0) {
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    for (NSUInteger i = 0; i < verb.length; i++) {
        unichar c = [verb characterAtIndex:i];
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'))) {
            if (error) {
                *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
            }
            return nil;
        }
    }
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:parsed];
    request.HTTPMethod = verb;
    request.HTTPShouldHandleCookies = NO;
    request.cachePolicy = NSURLRequestReloadIgnoringLocalCacheData;
    for (id name in headers) {
        id value = headers[name];
        if (![name isKindOfClass:[NSString class]] || ![value isKindOfClass:[NSString class]]) {
            if (error) {
                *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
            }
            return nil;
        }
        if (((NSString *)name).length == 0 || DroverHttpHasCtl(name) || DroverHttpHasCtl(value) ||
            [(NSString *)name rangeOfString:@":"].location != NSNotFound) {
            if (error) {
                *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
            }
            return nil;
        }
        [request setValue:value forHTTPHeaderField:name];
    }
    BOOL allowsBody = ![verb isEqualToString:@"GET"] && ![verb isEqualToString:@"HEAD"];
    if (allowsBody && body.length > DroverHttpMaxBodyBytes) {
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    if (allowsBody && body != nil) {
        request.HTTPBody = body;
    }
    NSString *declared = [request valueForHTTPHeaderField:@"Content-Length"];
    if (declared.length > 0) {
        NSInteger length = declared.integerValue;
        NSUInteger actual = allowsBody && body != nil ? body.length : 0;
        if (length < 0 || (NSUInteger)length != actual ||
            [declared rangeOfCharacterFromSet:[[NSCharacterSet decimalDigitCharacterSet] invertedSet]].location != NSNotFound) {
            if (error) {
                *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
            }
            return nil;
        }
    }
    return request;
}

- (nullable DroverHttpHead *)open:(NSString *)requestId
                              url:(NSString *)url
                           method:(NSString *)method
                          headers:(NSDictionary<NSString *, NSString *> *)headers
                             body:(nullable NSData *)body
                            error:(NSError **)error {
    if (requestId.length == 0) {
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    [self.mapCondition lock];
    if ([self.cancelledIds containsObject:requestId]) {
        [self.cancelledIds removeObject:requestId];
        [self.mapCondition unlock];
        if (error) {
            *error = DroverHttpError(1, DroverHttpCancelledMessage);
        }
        return nil;
    }
    if (self.exchanges[requestId] != nil) {
        [self.mapCondition unlock];
        if (error) {
            *error = DroverHttpError(2, DroverHttpOpenFailedMessage);
        }
        return nil;
    }
    [self.mapCondition unlock];

    NSError *requestError = nil;
    NSURLRequest *request = [self requestWithURL:url method:method headers:headers ?: @{} body:body error:&requestError];
    if (request == nil) {
        if (error) {
            *error = requestError;
        }
        return nil;
    }

    DroverHttpExchange *exchange = [[DroverHttpExchange alloc] initWithMaxChunkBytes:self.maxChunkBytes
                                                                   maxQueuedBytes:self.maxQueuedBytes];
    NSURLSessionDataTask *task = [self.session dataTaskWithRequest:request];
    exchange.task = task;

    [self.mapCondition lock];
    if ([self.cancelledIds containsObject:requestId]) {
        [self.cancelledIds removeObject:requestId];
        [self.mapCondition unlock];
        [exchange cancelExchange];
        if (error) {
            *error = DroverHttpError(1, DroverHttpCancelledMessage);
        }
        return nil;
    }
    self.exchanges[requestId] = exchange;
    self.tasks[@(task.taskIdentifier)] = requestId;
    [self.mapCondition unlock];

    [task resume];

    [exchange.condition lock];
    while (!exchange.headersReady && !exchange.cancelled && exchange.failure == nil) {
        [exchange.condition wait];
    }
    BOOL cancelled = exchange.cancelled;
    NSError *failure = exchange.failure;
    BOOL ready = exchange.headersReady;
    NSInteger status = exchange.status;
    NSDictionary *headHeaders = exchange.headers;
    NSArray *cookies = exchange.setCookies;
    BOOL finished = exchange.finished && exchange.chunks.count == 0;
    [exchange.condition unlock];

    if (cancelled) {
        [self drop:requestId];
        if (error) {
            *error = DroverHttpError(1, DroverHttpCancelledMessage);
        }
        return nil;
    }
    if (!ready || failure != nil) {
        [self drop:requestId];
        [exchange cancelExchange];
        if (error) {
            *error = failure ?: DroverHttpError(3, DroverHttpConnectFailedMessage);
        }
        return nil;
    }
    if (finished) {
        [self drop:requestId];
    }
    DroverHttpHead *head = [DroverHttpHead new];
    head.status = status;
    head.headers = headHeaders;
    head.setCookies = cookies;
    return head;
}

- (nullable NSData *)read:(NSString *)requestId error:(NSError **)error {
    [self.mapCondition lock];
    DroverHttpExchange *exchange = self.exchanges[requestId];
    [self.mapCondition unlock];
    if (exchange == nil) {
        if (error) {
            *error = DroverHttpError(4, DroverHttpReadFailedMessage);
        }
        return nil;
    }
    NSError *readError = nil;
    NSData *chunk = [exchange readChunk:&readError];
    if (readError != nil) {
        [self drop:requestId];
        if (error) {
            *error = readError;
        }
        return nil;
    }
    if (chunk == nil) {
        [self drop:requestId];
    }
    return chunk;
}

- (void)cancel:(NSString *)requestId {
    [self.mapCondition lock];
    DroverHttpExchange *exchange = self.exchanges[requestId];
    if (exchange == nil) {
        [self.cancelledIds addObject:requestId];
        [self.mapCondition unlock];
        return;
    }
    [self.exchanges removeObjectForKey:requestId];
    [self.tasks removeObjectForKey:@(exchange.task.taskIdentifier)];
    [self.mapCondition unlock];
    [exchange cancelExchange];
}

- (void)close {
    [self.mapCondition lock];
    NSArray<DroverHttpExchange *> *open = self.exchanges.allValues;
    [self.exchanges removeAllObjects];
    [self.tasks removeAllObjects];
    [self.cancelledIds removeAllObjects];
    NSURLSession *session = self.session;
    self.session = nil;
    [self.mapCondition unlock];
    for (DroverHttpExchange *exchange in open) {
        [exchange cancelExchange];
    }
    [session invalidateAndCancel];
}

- (void)drop:(NSString *)requestId {
    [self.mapCondition lock];
    DroverHttpExchange *exchange = self.exchanges[requestId];
    [self.exchanges removeObjectForKey:requestId];
    if (exchange != nil) {
        [self.tasks removeObjectForKey:@(exchange.task.taskIdentifier)];
    }
    [self.mapCondition unlock];
}

- (nullable DroverHttpExchange *)exchangeForTask:(NSURLSessionTask *)task {
    [self.mapCondition lock];
    NSString *requestId = self.tasks[@(task.taskIdentifier)];
    DroverHttpExchange *exchange = requestId == nil ? nil : self.exchanges[requestId];
    [self.mapCondition unlock];
    return exchange;
}

- (void)URLSession:(NSURLSession *)session
                          task:(NSURLSessionTask *)task
    willPerformHTTPRedirection:(NSHTTPURLResponse *)response
                    newRequest:(NSURLRequest *)request
             completionHandler:(void (^)(NSURLRequest *_Nullable))completionHandler {
    completionHandler(nil);
}

- (void)URLSession:(NSURLSession *)session
          dataTask:(NSURLSessionDataTask *)dataTask
    didReceiveResponse:(NSURLResponse *)response
     completionHandler:(void (^)(NSURLSessionResponseDisposition disposition))completionHandler {
    DroverHttpExchange *exchange = [self exchangeForTask:dataTask];
    if (exchange == nil) {
        completionHandler(NSURLSessionResponseCancel);
        return;
    }
    NSHTTPURLResponse *http = [response isKindOfClass:[NSHTTPURLResponse class]] ? (NSHTTPURLResponse *)response : nil;
    NSMutableDictionary<NSString *, NSString *> *headers = [NSMutableDictionary dictionary];
    NSMutableArray<NSString *> *cookies = [NSMutableArray array];
    if (http != nil) {
        [http.allHeaderFields enumerateKeysAndObjectsUsingBlock:^(id key, id value, BOOL *) {
            NSString *name = [key isKindOfClass:[NSString class]] ? (NSString *)key : [key description];
            if ([name caseInsensitiveCompare:@"Set-Cookie"] == NSOrderedSame) {
                if ([value isKindOfClass:[NSArray class]]) {
                    for (id item in (NSArray *)value) {
                        [cookies addObjectsFromArray:DroverSplitSetCookieHeader([item description])];
                    }
                } else {
                    [cookies addObjectsFromArray:DroverSplitSetCookieHeader([value description])];
                }
                return;
            }
            headers[name] = [value description];
        }];
    }
    [exchange.condition lock];
    exchange.status = http != nil ? http.statusCode : 0;
    exchange.headers = headers;
    exchange.setCookies = cookies;
    exchange.headersReady = YES;
    [exchange.condition broadcast];
    [exchange.condition unlock];
    completionHandler(NSURLSessionResponseAllow);
}

- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)dataTask didReceiveData:(NSData *)data {
    DroverHttpExchange *exchange = [self exchangeForTask:dataTask];
    [exchange enqueue:data];
}

- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task didCompleteWithError:(NSError *)error {
    DroverHttpExchange *exchange = [self exchangeForTask:task];
    if (exchange == nil) {
        return;
    }
    if (error != nil) {
        if (error.code == NSURLErrorCancelled || exchange.cancelled) {
            [exchange cancelExchange];
            return;
        }
        NSString *message = exchange.headersReady ? DroverHttpReadFailedMessage : DroverHttpConnectFailedMessage;
        [exchange fail:DroverHttpError(5, message)];
        return;
    }
    [exchange.condition lock];
    exchange.finished = YES;
    [exchange.condition broadcast];
    [exchange.condition unlock];
}

@end
