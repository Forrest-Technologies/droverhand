#import "DroverSocket.h"

#include <stdio.h>

// URLSession WebSocket helper for the Node loopback test. Receive runs on its
// own thread so send can proceed while a read is outstanding. Secrets stay out of errors.

static NSLock *outputLock;
static DroverSocketSessions *sessions;
static NSString *openedId;
static volatile BOOL pumping;

static NSDictionary *readLine() {
    NSMutableData *input = [NSMutableData data];
    while (true) {
        int c = fgetc(stdin);
        if (c == EOF) {
            break;
        }
        if (c == '\n') {
            break;
        }
        unsigned char byte = (unsigned char)c;
        [input appendBytes:&byte length:1];
    }
    if (input.length == 0) {
        return nil;
    }
    id value = [NSJSONSerialization JSONObjectWithData:input options:0 error:nil];
    return [value isKindOfClass:[NSDictionary class]] ? value : nil;
}

static void writeLine(NSDictionary *value) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:value options:0 error:nil];
    [outputLock lock];
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
    fflush(stdout);
    [outputLock unlock];
}

static void pump(NSString *socketId) {
    pumping = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        while (pumping) {
            NSError *error = nil;
            DroverSocketMessage *message = [sessions receive:socketId error:&error];
            if (!pumping) {
                break;
            }
            if (error != nil) {
                writeLine(@{@"event" : @"error", @"error" : DroverSocketReadFailedMessage});
                break;
            }
            if (message == nil) {
                writeLine(@{@"event" : @"message", @"done" : @YES});
                break;
            }
            if (message.text) {
                writeLine(@{@"event" : @"message", @"done" : @NO, @"text" : message.string ?: @""});
                continue;
            }
            writeLine(@{
                @"event" : @"message",
                @"done" : @NO,
                @"data" : [(message.data ?: [NSData data]) base64EncodedStringWithOptions:0]
            });
        }
    });
}

int main() {
    @autoreleasepool {
        outputLock = [NSLock new];
        sessions = [DroverSocketSessions new];
        while (true) {
            NSDictionary *request = readLine();
            if (request == nil) {
                break;
            }
            NSString *op = [request[@"op"] isKindOfClass:[NSString class]] ? request[@"op"] : nil;
            NSString *socketId = [request[@"id"] isKindOfClass:[NSString class]] ? request[@"id"] : @"once";
            NSError *error = nil;
            if ([op isEqualToString:@"open"]) {
                NSString *url = [request[@"url"] isKindOfClass:[NSString class]] ? request[@"url"] : nil;
                NSDictionary *headers = [request[@"headers"] isKindOfClass:[NSDictionary class]] ? request[@"headers"] : @{};
                BOOL opened = url.length > 0 && [sessions open:socketId url:url headers:headers error:&error];
                if (!opened) {
                    writeLine(@{@"error" : DroverSocketOpenFailedMessage});
                    break;
                }
                openedId = socketId;
                writeLine(@{@"id" : socketId});
                pump(socketId);
                continue;
            }
            if ([op isEqualToString:@"send"]) {
                NSString *text = [request[@"text"] isKindOfClass:[NSString class]] ? request[@"text"] : nil;
                NSData *data = nil;
                if ([request[@"data"] isKindOfClass:[NSString class]]) {
                    data = [[NSData alloc] initWithBase64EncodedString:request[@"data"] options:0];
                }
                BOOL sent = [sessions send:socketId text:text data:data error:&error];
                writeLine(sent ? @{@"ok" : @YES} : @{@"error" : DroverSocketSendFailedMessage});
                continue;
            }
            if ([op isEqualToString:@"close"]) {
                pumping = NO;
                [sessions close:socketId];
                writeLine(@{@"ok" : @YES});
                break;
            }
            writeLine(@{@"error" : DroverSocketOpenFailedMessage});
            break;
        }
        pumping = NO;
        if (openedId != nil) {
            [sessions close:openedId];
        }
        [sessions closeAll];
        return 0;
    }
}
