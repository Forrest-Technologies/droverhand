#import <React/RCTBridgeModule.h>
#import <React/RCTInvalidating.h>

#import "DroverSocket.h"

@interface DroverSocketModule : NSObject <RCTBridgeModule, RCTInvalidating>
@end

@implementation DroverSocketModule {
    DroverSocketSessions *sessions;
    dispatch_queue_t queue;
}

RCT_EXPORT_MODULE(DroverSocket)

+ (BOOL)requiresMainQueueSetup {
    return NO;
}

- (instancetype)init {
    self = [super init];
    if (self) {
        sessions = [DroverSocketSessions new];
        queue = dispatch_queue_create("drover.socket.module", DISPATCH_QUEUE_CONCURRENT);
    }
    return self;
}

- (void)invalidate {
    [sessions closeAll];
}

- (NSString *)safeMessage:(NSError *)error fallback:(NSString *)fallback {
    NSString *message = error.localizedDescription;
    if ([message isEqualToString:DroverSocketCancelledMessage] || [message isEqualToString:DroverSocketConnectFailedMessage] ||
        [message isEqualToString:DroverSocketReadFailedMessage] || [message isEqualToString:DroverSocketOpenFailedMessage] ||
        [message isEqualToString:DroverSocketSendFailedMessage]) {
        return message;
    }
    return fallback;
}

RCT_EXPORT_METHOD(open:(NSDictionary *)request
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    NSString *socketId = [request[@"id"] isKindOfClass:[NSString class]] ? request[@"id"] : nil;
    NSString *url = [request[@"url"] isKindOfClass:[NSString class]] ? request[@"url"] : nil;
    NSDictionary *headers = [request[@"headers"] isKindOfClass:[NSDictionary class]] ? request[@"headers"] : @{};
    if (socketId.length == 0 || url.length == 0) {
        reject(@"SOCKET_OPEN_FAILED", DroverSocketOpenFailedMessage, nil);
        return;
    }
    dispatch_async(queue, ^{
        NSError *error = nil;
        BOOL opened = [self->sessions open:socketId url:url headers:headers error:&error];
        if (!opened) {
            NSString *code = [error.localizedDescription isEqualToString:DroverSocketCancelledMessage] ? @"CANCELLED" : @"SOCKET_OPEN_FAILED";
            reject(code, [self safeMessage:error fallback:DroverSocketOpenFailedMessage], nil);
            return;
        }
        resolve(@{@"id" : socketId});
    });
}

RCT_EXPORT_METHOD(send:(NSDictionary *)request
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    NSString *socketId = [request[@"id"] isKindOfClass:[NSString class]] ? request[@"id"] : nil;
    BOOL hasText = [request[@"text"] isKindOfClass:[NSString class]];
    BOOL hasBinary = [request[@"data"] isKindOfClass:[NSString class]];
    if (socketId.length == 0 || hasText == hasBinary) {
        reject(@"SOCKET_SEND_FAILED", DroverSocketSendFailedMessage, nil);
        return;
    }
    NSString *text = hasText ? request[@"text"] : nil;
    NSData *data = nil;
    if (hasBinary) {
        data = [[NSData alloc] initWithBase64EncodedString:request[@"data"] options:0];
        if (data == nil) {
            reject(@"SOCKET_SEND_FAILED", DroverSocketSendFailedMessage, nil);
            return;
        }
    }
    dispatch_async(queue, ^{
        NSError *error = nil;
        BOOL sent = [self->sessions send:socketId text:text data:data error:&error];
        if (!sent) {
            reject(@"SOCKET_SEND_FAILED", [self safeMessage:error fallback:DroverSocketSendFailedMessage], nil);
            return;
        }
        resolve(nil);
    });
}

RCT_EXPORT_METHOD(receive:(NSString *)socketId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    dispatch_async(queue, ^{
        NSError *error = nil;
        DroverSocketMessage *message = [self->sessions receive:socketId error:&error];
        if (error != nil) {
            NSString *code = [error.localizedDescription isEqualToString:DroverSocketCancelledMessage] ? @"CANCELLED" : @"SOCKET_READ_FAILED";
            reject(code, [self safeMessage:error fallback:DroverSocketReadFailedMessage], nil);
            return;
        }
        if (message == nil) {
            resolve(@{@"done" : @YES});
            return;
        }
        if (message.text) {
            resolve(@{@"done" : @NO, @"text" : message.string ?: @""});
            return;
        }
        resolve(@{@"done" : @NO, @"data" : [(message.data ?: [NSData data]) base64EncodedStringWithOptions:0]});
    });
}

RCT_EXPORT_METHOD(close:(NSString *)socketId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    dispatch_async(queue, ^{
        [self->sessions close:socketId];
        resolve(nil);
    });
}

@end
