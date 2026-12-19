#import "DroverSocket.h"

#include <stdio.h>
#include <stdlib.h>

static int failures = 0;

static void expect(BOOL condition, const char *message) {
    if (!condition) {
        fprintf(stderr, "FAIL %s\n", message);
        failures += 1;
    }
}

static void refuse(NSString *url, NSDictionary *headers, const char *message) {
    DroverSocketSessions *sessions = [DroverSocketSessions new];
    NSError *error = nil;
    BOOL opened = [sessions open:@"one" url:url headers:headers error:&error];
    expect(opened == NO && error != nil, message);
    expect([error.localizedDescription rangeOfString:@"Bearer"].location == NSNotFound, "error must not echo a bearer");
    expect([error.localizedDescription rangeOfString:@"secret"].location == NSNotFound, "error must not echo a secret");
    [sessions closeAll];
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        refuse(@"http://127.0.0.1:9/call", @{}, "plain HTTP is refused");
        refuse(@"ws://example.test/api/spaces/s/threads/t/call", @{}, "non-loopback ws is refused");
        refuse(@"wss://user:secret@example.test/api/spaces/s/threads/t/call", @{@"Authorization" : @"Bearer secret-token"},
               "URL credentials refused");
        refuse(@"wss://example.test/api/spaces/s/threads/t/call", @{@"Authorization" : @"Bearer secret\ntoken"},
               "split header refused");

        const char *origin = getenv("DROVER_SOCKET_ORIGIN");
        if (origin != NULL && origin[0] != '\0') {
            NSString *url = [NSString stringWithFormat:@"%s/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1", origin];
            DroverSocketSessions *sessions = [DroverSocketSessions new];
            NSError *error = nil;
            BOOL opened = [sessions open:@"live"
                                     url:url
                                 headers:@{@"Authorization" : @"Bearer socket-token", @"Origin" : @"https://evil.example"}
                                   error:&error];
            expect(opened, "loopback socket opens with a bearer");
            if (opened) {
                BOOL sent = [sessions send:@"live" text:@"{\"type\":\"hangup\"}" data:nil error:&error];
                expect(sent, "text frame is sent");
                NSData *pcm = [NSData dataWithBytes:"\x01\x00\x02\x00" length:4];
                sent = [sessions send:@"live" text:nil data:pcm error:&error];
                expect(sent, "binary frame is sent");
                DroverSocketMessage *text = [sessions receive:@"live" error:&error];
                expect(text != nil && text.text && [text.string containsString:@"ready"], "ready text is received");
                DroverSocketMessage *binary = [sessions receive:@"live" error:&error];
                expect(binary != nil && !binary.text && binary.data.length == 4, "binary PCM is received");
                [sessions close:@"live"];
                [sessions close:@"live"];
            }
            [sessions closeAll];
        }

        if (failures == 0) {
            fprintf(stdout, "DroverSocketCheck passed\n");
            return 0;
        }
        fprintf(stderr, "DroverSocketCheck failed: %d\n", failures);
        return 1;
    }
}
