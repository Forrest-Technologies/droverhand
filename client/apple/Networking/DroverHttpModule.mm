#import <React/RCTBridgeModule.h>
#import <React/RCTInvalidating.h>

#import "DroverHttp.h"

@interface DroverHttpModule : NSObject <RCTBridgeModule, RCTInvalidating>
@end

@implementation DroverHttpModule {
    DroverHttpSessions *sessions;
    dispatch_queue_t queue;
}

RCT_EXPORT_MODULE(DroverHttp)

+ (BOOL)requiresMainQueueSetup {
    return NO;
}

- (instancetype)init {
    self = [super init];
    if (self) {
        sessions = [DroverHttpSessions new];
        queue = dispatch_queue_create("drover.http.module", DISPATCH_QUEUE_CONCURRENT);
    }
    return self;
}

- (void)invalidate {
    [sessions close];
}

- (NSString *)safeMessage:(NSError *)error fallback:(NSString *)fallback {
    NSString *message = error.localizedDescription;
    if ([message isEqualToString:DroverHttpCancelledMessage] || [message isEqualToString:DroverHttpConnectFailedMessage] ||
        [message isEqualToString:DroverHttpReadFailedMessage] || [message isEqualToString:DroverHttpOpenFailedMessage]) {
        return message;
    }
    return fallback;
}

RCT_EXPORT_METHOD(open:(NSDictionary *)request
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    NSString *requestId = [request[@"id"] isKindOfClass:[NSString class]] ? request[@"id"] : nil;
    NSString *url = [request[@"url"] isKindOfClass:[NSString class]] ? request[@"url"] : nil;
    NSString *method = [request[@"method"] isKindOfClass:[NSString class]] ? request[@"method"] : @"GET";
    NSDictionary *headers = [request[@"headers"] isKindOfClass:[NSDictionary class]] ? request[@"headers"] : @{};
    BOOL hasText = request[@"body"] != nil && request[@"body"] != [NSNull null];
    BOOL hasBinary = request[@"bodyBase64"] != nil && request[@"bodyBase64"] != [NSNull null];
    if (requestId.length == 0 || url.length == 0 || (hasText && hasBinary)) {
        reject(@"HTTP_OPEN_FAILED", DroverHttpOpenFailedMessage, nil);
        return;
    }
    NSData *body = nil;
    if (hasBinary) {
        if (![request[@"bodyBase64"] isKindOfClass:[NSString class]]) {
            reject(@"HTTP_OPEN_FAILED", DroverHttpOpenFailedMessage, nil);
            return;
        }
        body = DroverHttpDecodeBodyBase64(request[@"bodyBase64"]);
        if (body == nil) {
            reject(@"HTTP_OPEN_FAILED", DroverHttpOpenFailedMessage, nil);
            return;
        }
    } else if (hasText) {
        if (![request[@"body"] isKindOfClass:[NSString class]]) {
            reject(@"HTTP_OPEN_FAILED", DroverHttpOpenFailedMessage, nil);
            return;
        }
        body = [(NSString *)request[@"body"] dataUsingEncoding:NSUTF8StringEncoding];
        if (body == nil) {
            reject(@"HTTP_OPEN_FAILED", DroverHttpOpenFailedMessage, nil);
            return;
        }
    }
    dispatch_async(queue, ^{
        NSError *error = nil;
        DroverHttpHead *head = [self->sessions open:requestId url:url method:method headers:headers body:body error:&error];
        if (head == nil) {
            NSString *code = [error.localizedDescription isEqualToString:DroverHttpCancelledMessage] ? @"CANCELLED" : @"HTTP_OPEN_FAILED";
            reject(code, [self safeMessage:error fallback:DroverHttpOpenFailedMessage], nil);
            return;
        }
        resolve(@{
            @"id" : requestId,
            @"status" : @(head.status),
            @"headers" : head.headers,
            @"setCookies" : head.setCookies,
        });
    });
}

RCT_EXPORT_METHOD(read:(NSString *)requestId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    dispatch_async(queue, ^{
        NSError *error = nil;
        NSData *chunk = [self->sessions read:requestId error:&error];
        if (error != nil) {
            NSString *code = [error.localizedDescription isEqualToString:DroverHttpCancelledMessage] ? @"CANCELLED" : @"HTTP_READ_FAILED";
            reject(code, [self safeMessage:error fallback:DroverHttpReadFailedMessage], nil);
            return;
        }
        if (chunk == nil) {
            resolve(@{@"done" : @YES});
            return;
        }
        resolve(@{@"done" : @NO, @"chunk" : [chunk base64EncodedStringWithOptions:0]});
    });
}

RCT_EXPORT_METHOD(cancel:(NSString *)requestId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    dispatch_async(queue, ^{
        [self->sessions cancel:requestId];
        resolve(nil);
    });
}

@end
