#import "DroverHttp.h"

#include <stdio.h>

// One-shot URLSession client for the Node loopback test. Reads a JSON request
// on stdin and writes a JSON response on stdout. Secrets stay out of errors.

static NSDictionary *readRequest() {
    NSMutableData *input = [NSMutableData data];
    char buffer[4096];
    while (true) {
        size_t n = fread(buffer, 1, sizeof(buffer), stdin);
        if (n > 0) {
            [input appendBytes:buffer length:n];
        }
        if (n < sizeof(buffer)) {
            break;
        }
    }
    if (input.length == 0) {
        return nil;
    }
    id value = [NSJSONSerialization JSONObjectWithData:input options:0 error:nil];
    return [value isKindOfClass:[NSDictionary class]] ? value : nil;
}

static void writeResponse(NSDictionary *value) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:value options:0 error:nil];
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
}

int main() {
    @autoreleasepool {
        NSDictionary *request = readRequest();
        NSString *url = [request[@"url"] isKindOfClass:[NSString class]] ? request[@"url"] : nil;
        NSString *method = [request[@"method"] isKindOfClass:[NSString class]] ? request[@"method"] : @"GET";
        NSDictionary *headers = [request[@"headers"] isKindOfClass:[NSDictionary class]] ? request[@"headers"] : @{};
        if (url.length == 0) {
            writeResponse(@{ @"error" : DroverHttpOpenFailedMessage });
            return 1;
        }
        NSData *body = nil;
        if ([request[@"bodyBase64"] isKindOfClass:[NSString class]]) {
            body = DroverHttpDecodeBodyBase64(request[@"bodyBase64"]);
            if (body == nil) {
                writeResponse(@{ @"error" : DroverHttpOpenFailedMessage });
                return 1;
            }
        } else if ([request[@"body"] isKindOfClass:[NSString class]]) {
            body = [request[@"body"] dataUsingEncoding:NSUTF8StringEncoding];
        }
        DroverHttpSessions *sessions = [DroverHttpSessions new];
        NSError *error = nil;
        DroverHttpHead *head = [sessions open:@"once" url:url method:method headers:headers body:body error:&error];
        if (head == nil) {
            writeResponse(@{ @"error" : error.localizedDescription ?: DroverHttpOpenFailedMessage });
            [sessions close];
            return 1;
        }
        NSMutableData *payload = [NSMutableData data];
        while (true) {
            NSData *chunk = [sessions read:@"once" error:&error];
            if (error != nil) {
                writeResponse(@{ @"error" : error.localizedDescription ?: DroverHttpReadFailedMessage });
                [sessions close];
                return 1;
            }
            if (chunk == nil) {
                break;
            }
            [payload appendData:chunk];
        }
        writeResponse(@{
            @"status" : @(head.status),
            @"headers" : head.headers,
            @"setCookies" : head.setCookies,
            @"bodyBase64" : [payload base64EncodedStringWithOptions:0],
        });
        [sessions close];
        return 0;
    }
}
