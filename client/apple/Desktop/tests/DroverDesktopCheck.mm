// Runs the packaged helper the way the Mac app does. No profile, server, screen or input is used.
#import "../DroverDesktopHelper.h"

#include <cstdio>
#include <cstdlib>

static void expect(BOOL condition, const char *what) {
    if (condition) return;
    fprintf(stderr, "failed: %s\n", what);
    exit(1);
}

/// Waits for the line that starts with, or is, this text.
@interface Lines : NSObject
@property(nonatomic, readonly) void (^receiver)(NSString *line);
- (NSString *)until:(BOOL (^)(NSString *line))wanted what:(const char *)what;
@end

@implementation Lines {
    NSCondition *changed;
    NSMutableArray<NSString *> *waiting;
}
- (instancetype)init {
    self = [super init];
    changed = [NSCondition new];
    waiting = [NSMutableArray new];
    return self;
}
- (void (^)(NSString *))receiver {
    return ^(NSString *line) {
        [self->changed lock];
        [self->waiting addObject:line];
        [self->changed signal];
        [self->changed unlock];
    };
}
- (NSString *)until:(BOOL (^)(NSString *line))wanted what:(const char *)what {
    NSDate *limit = [NSDate dateWithTimeIntervalSinceNow:30];
    [changed lock];
    while (true) {
        while (waiting.count) {
            NSString *line = waiting.firstObject;
            [waiting removeObjectAtIndex:0];
            if (!wanted(line)) continue;
            [changed unlock];
            return line;
        }
        expect([changed waitUntilDate:limit], what);
    }
}
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        expect(argc == 2, "usage: DroverDesktopCheck <program>");
        NSURL *program = [NSURL fileURLWithPath:@(argv[1])];
        BOOL (^unpaired)(NSString *) = ^BOOL(NSString *line) { return [line containsString:@"\"phase\":\"unpaired\""]; };
        BOOL (^ended)(NSString *) = ^BOOL(NSString *line) { return line.length == 0; };

        NSURL *absent = [program URLByAppendingPathExtension:@"absent"];
        expect(![[DroverDesktopHelper alloc] initWithProgram:absent version:@"1.0" receiver:^(NSString *line) { (void)line; }],
               "a missing program is reported");

        Lines *first = [Lines new];
        DroverDesktopHelper *helper = [[DroverDesktopHelper alloc] initWithProgram:program version:@"1.0" receiver:first.receiver];
        expect(helper != nil, "the helper starts");
        [first until:unpaired what:"the helper reports its state"];
        expect([helper send:@"{\"do\":\"start\"}"], "a command is sent");

        Lines *second = [Lines new];
        DroverDesktopHelper *other = [[DroverDesktopHelper alloc] initWithProgram:program version:@"1.0" receiver:second.receiver];
        [second until:^BOOL(NSString *line) { return [line isEqualToString:@"busy"]; } what:"a second helper reports busy"];
        expect(![other send:@"{}"], "a command after the end is refused");

        [helper end];
        [first until:ended what:"the helper ends with its input"];

        // A program that ignores its input is ended.
        Lines *stuck = [Lines new];
        NSURL *folder = [NSURL fileURLWithPath:NSTemporaryDirectory()];
        NSURL *script = [folder URLByAppendingPathComponent:NSUUID.UUID.UUIDString];
        [@"#!/bin/sh\necho ready\nsleep 600 &\nwait\n" writeToURL:script atomically:YES encoding:NSUTF8StringEncoding error:nil];
        [NSFileManager.defaultManager setAttributes:@{NSFilePosixPermissions : @0700} ofItemAtPath:script.path error:nil];
        DroverDesktopHelper *hangs = [[DroverDesktopHelper alloc] initWithProgram:script version:@"1.0" receiver:stuck.receiver];
        [stuck until:^BOOL(NSString *line) { return [line isEqualToString:@"ready"]; } what:"the script starts"];
        [hangs end];
        [stuck until:ended what:"a helper that hangs is ended"];

        // Commands to such a program never hold up the app, and end it once its pipe is full.
        Lines *full = [Lines new];
        DroverDesktopHelper *deaf = [[DroverDesktopHelper alloc] initWithProgram:script version:@"1.0" receiver:full.receiver];
        [full until:^BOOL(NSString *line) { return [line isEqualToString:@"ready"]; } what:"the script starts again"];
        NSString *command = [@"" stringByPaddingToLength:1000 withString:@"x" startingAtIndex:0];
        NSDate *began = [NSDate date];
        int taken = 0;
        while (taken < 1000 && [deaf send:command]) taken++;
        expect(taken > 10 && taken < 1000, "a full pipe refuses a command");
        expect(-began.timeIntervalSinceNow < 2, "a full pipe does not hold up the app");
        [full until:ended what:"a helper that does not read is ended"];
        [NSFileManager.defaultManager removeItemAtURL:script error:nil];
        puts("desktop helper process checks passed");
    }
}
