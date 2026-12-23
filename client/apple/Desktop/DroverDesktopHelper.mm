#import "DroverDesktopHelper.h"
#import "../Keychain.h"

#include <array>
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <mutex>
#include <spawn.h>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static const int64_t DroverDesktopCloseSeconds = 5;
// client/desktop/helper.py ends with this when another program already controls this Mac.
static const int DroverDesktopBusy = 3;
static NSString *const DroverDesktopPairing = @"drover.desktop.pairing";

@implementation DroverDesktopHelper {
    std::mutex gate;
    pid_t process;
    int input;
    id<NSObject> activity;
}

/// The answer to a line in which the helper asks for its pairing or changes it. Nil for each other
/// line. This app keeps the pairing in its Keychain, because a command that a bot runs can read
/// each file of the person. The app's JavaScript cannot reach it either.
static NSString *_Nullable DroverDesktopAnswer(NSString *line) {
    if (![line hasPrefix:@"{\"pairing\":"]) return nil;
    NSDictionary *message = [NSJSONSerialization JSONObjectWithData:[line dataUsingEncoding:NSUTF8StringEncoding]
                                                            options:0
                                                              error:nil];
    NSDictionary *request = message[@"pairing"];
    NSString *action = request[@"do"];
    NSError *error = nil;
    NSString *value = nil;
    BOOL done = NO;
    if ([action isEqual:@"load"]) {
        value = [DroverKeychain getNative:DroverDesktopPairing error:&error];
        done = !error;
    } else if ([action isEqual:@"save"]) {
        done = [DroverKeychain setNative:DroverDesktopPairing value:request[@"value"] error:&error];
    } else if ([action isEqual:@"delete"]) {
        done = [DroverKeychain removeNative:DroverDesktopPairing error:&error];
    }
    NSDictionary *answer = @{
        @"do" : @"pairing",
        @"id" : request[@"id"] ?: NSNull.null,
        @"ok" : @(done),
        @"value" : value ?: NSNull.null,
    };
    return [[NSString alloc] initWithData:[NSJSONSerialization dataWithJSONObject:answer options:0 error:nil]
                                 encoding:NSUTF8StringEncoding];
}

static void DroverDesktopClose(int &file) {
    if (file >= 0) close(file);
    file = -1;
}

- (nullable instancetype)initWithProgram:(NSURL *)program
                                 version:(NSString *)version
                                receiver:(void (^)(NSString *line))receive {
    self = [super init];
    if (!self) return nil;
    int commands[2] = {-1, -1};
    int lines[2] = {-1, -1};
    if (pipe(commands) || pipe(lines)) {
        for (int *file : {&commands[0], &commands[1], &lines[0], &lines[1]}) DroverDesktopClose(*file);
        return nil;
    }
    // A write to a helper that just ended is an error here, not a signal that ends this app. A
    // write to one that hangs fails at once, because the app's window sends the commands.
    fcntl(commands[1], F_SETNOSIGPIPE, 1);
    fcntl(commands[1], F_SETFL, O_NONBLOCK);

    posix_spawn_file_actions_t files;
    posix_spawn_file_actions_init(&files);
    posix_spawn_file_actions_adddup2(&files, commands[0], STDIN_FILENO);
    posix_spawn_file_actions_adddup2(&files, lines[1], STDOUT_FILENO);
    posix_spawn_file_actions_addopen(&files, STDERR_FILENO, "/dev/null", O_WRONLY, 0);
    posix_spawnattr_t attributes;
    posix_spawnattr_init(&attributes);
    sigset_t none, all;
    sigemptyset(&none);
    sigfillset(&all);
    posix_spawnattr_setsigmask(&attributes, &none);
    posix_spawnattr_setsigdefault(&attributes, &all);
    posix_spawnattr_setpgroup(&attributes, 0);
    // The helper gets these three files and nothing else that this app has open.
    posix_spawnattr_setflags(&attributes, POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETPGROUP |
                                              POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_SETSIGDEF);
    std::string path = program.fileSystemRepresentation;
    std::string number = version.UTF8String;
    std::string pairing = "--app-pairing";
    char *arguments[] = {path.data(), number.data(), pairing.data(), nullptr};
    const int error = posix_spawn(&process, path.c_str(), &files, &attributes, arguments, environ);
    posix_spawnattr_destroy(&attributes);
    posix_spawn_file_actions_destroy(&files);
    DroverDesktopClose(commands[0]);
    DroverDesktopClose(lines[1]);
    if (error) {
        DroverDesktopClose(commands[1]);
        DroverDesktopClose(lines[0]);
        return nil;
    }
    input = commands[1];
    // Without this, macOS slows a hidden app down, and a bot's question would reach the person late.
    activity = [NSProcessInfo.processInfo
        beginActivityWithOptions:NSActivityUserInitiatedAllowingIdleSystemSleep
                          reason:@"Bots can ask to use this computer"];
    const int output = lines[0];
    dispatch_queue_t queue = dispatch_queue_create("ai.droverhand.desktop", DISPATCH_QUEUE_SERIAL);
    dispatch_async(queue, ^{ [self readFrom:output into:receive]; });
    return self;
}

- (void)readFrom:(int)output into:(void (^)(NSString *line))receive {
    std::string text;
    std::array<char, 4096> part;
    while (true) {
        const ssize_t size = read(output, part.data(), part.size());
        if (size < 0 && errno == EINTR) continue;
        if (size <= 0) break;
        text.append(part.data(), size);
        for (size_t end = text.find('\n'); end != std::string::npos; end = text.find('\n')) {
            // This block runs until the helper ends, so without a pool of its own each line, and
            // each pairing in it, would stay in memory until then.
            @autoreleasepool {
                // The helper writes ASCII only.
                NSString *line = @(text.substr(0, end).c_str());
                text.erase(0, end + 1);
                NSString *answer = DroverDesktopAnswer(line);
                if (answer) [self send:answer];
                else receive(line);
            }
        }
    }
    close(output);
    [self end];
    // Waits without the lock, because end can still have to stop a helper that hangs.
    siginfo_t left;
    while (waitid(P_PID, process, &left, WEXITED | WNOWAIT) < 0 && errno == EINTR) {}
    int status = 0;
    pid_t ended;
    {
        const std::lock_guard lock(gate);
        while ((ended = waitpid(process, &status, 0)) < 0 && errno == EINTR) {}
        process = 0;
    }
    [NSProcessInfo.processInfo endActivity:activity];
    receive(ended > 0 && WIFEXITED(status) && WEXITSTATUS(status) == DroverDesktopBusy ? @"busy" : @"");
}

- (BOOL)send:(NSString *)line {
    const std::lock_guard lock(gate);
    if (input < 0) return NO;
    const std::string text = std::string(line.UTF8String) + '\n';
    ssize_t size;
    while ((size = write(input, text.data(), text.size())) < 0 && errno == EINTR) {}
    if (size == ssize_t(text.size())) return YES;
    // The pipe holds far more commands than a person can give, so this helper no longer reads them.
    // It could not be told to stop either.
    [self close];
    return NO;
}

- (void)end {
    const std::lock_guard lock(gate);
    [self close];
}

// The caller holds the gate.
- (void)close {
    if (input < 0) return;
    DroverDesktopClose(input);
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, DroverDesktopCloseSeconds * NSEC_PER_SEC),
                   dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        const std::lock_guard late(self->gate);
        if (self->process > 0) killpg(self->process, SIGKILL);
    });
}

@end
