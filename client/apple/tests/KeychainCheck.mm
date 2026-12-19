#import "Keychain.h"
#include <spawn.h>
#include <stdio.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static int failures = 0;

static void expect(BOOL ok, const char *message) {
  if (!ok) {
    fprintf(stderr, "FAIL %s\n", message);
    failures++;
  }
}

static NSString *uniqueKey(NSString *suffix) {
  return [NSString stringWithFormat:@"drover.native.test:%@:%@", NSUUID.UUID.UUIDString, suffix];
}

static int readBack(const char *account, const char *expected) {
  @autoreleasepool {
    NSError *error = nil;
    NSString *key = [NSString stringWithUTF8String:account];
    NSString *want = [NSString stringWithUTF8String:expected];
    NSString *got = [DroverKeychain get:key error:&error];
    if (error || ![got isEqualToString:want]) {
      fprintf(stderr, "FAIL cold restore read\n");
      return 1;
    }
    return 0;
  }
}

static BOOL coldRestore(NSString *key, NSString *value) {
  NSString *selfPath = NSProcessInfo.processInfo.arguments.firstObject;
  if (!selfPath.length) return NO;
  const char *argv[] = {
    selfPath.fileSystemRepresentation,
    "read",
    key.UTF8String,
    value.UTF8String,
    NULL,
  };
  pid_t pid = 0;
  if (posix_spawn(&pid, argv[0], NULL, NULL, (char *const *)argv, environ) != 0) return NO;
  int status = 0;
  if (waitpid(pid, &status, 0) < 0) return NO;
  return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

int main(int argc, const char *argv[]) {
  @autoreleasepool {
    if (argc == 4 && strcmp(argv[1], "read") == 0) return readBack(argv[2], argv[3]);

    NSDictionary *status = [DroverKeychain status];
    BOOL sessionOnly = [status[@"sessionOnly"] boolValue];
    BOOL available = [status[@"available"] boolValue];
    expect(!(available && sessionOnly), "status never claims both persistent and session-only");

    NSString *first = uniqueKey(@"refresh");
    NSString *second = uniqueKey(@"origin");
    NSString *other = uniqueKey(@"other");
    NSString *draft = uniqueKey(@"draft");
    NSError *error = nil;

    if (!available && !sessionOnly) {
      expect(![DroverKeychain set:first value:@"locked-secret" error:&error], "locked set fails");
      expect(error != nil, "locked set reports the failure");
      error = nil;
      expect([DroverKeychain get:first error:&error] == nil, "locked get does not invent a value");
      expect(error != nil, "locked get reports the failure");
    } else if (sessionOnly) {
      expect([DroverKeychain set:first value:@"session-secret" error:&error], "session-only set");
      expect(error == nil, "session-only set stays quiet");
      expect([[DroverKeychain get:first error:&error] isEqualToString:@"session-secret"], "session-only get");
      expect([DroverKeychain remove:first error:&error], "session-only remove");
      expect([DroverKeychain get:first error:&error] == nil, "session-only remove clears memory");
      NSDictionary *after = [DroverKeychain status];
      expect([after[@"sessionOnly"] boolValue], "unavailable Keychain stays session-only");
    } else {
      expect([DroverKeychain set:first value:@"stored-secret" error:&error], "persistent set");
      expect(error == nil, "persistent set stays quiet");
      expect([[DroverKeychain get:first error:&error] isEqualToString:@"stored-secret"], "persistent get");
      expect([DroverKeychain set:first value:@"rotated-secret" error:&error], "persistent update");
      expect([[DroverKeychain get:first error:&error] isEqualToString:@"rotated-secret"], "persistent update is read back");
      expect(coldRestore(first, @"rotated-secret"), "cold restore reads the persisted secret");
      NSMutableString *large = [NSMutableString string];
      for (int i = 0; i < 4096; i++) [large appendString:@"draft-line-"];
      BOOL drafted = [DroverKeychain set:draft value:large error:&error];
      if (drafted) {
        expect([[DroverKeychain get:draft error:&error] isEqualToString:large], "large draft round trip");
      } else {
        expect(error != nil, "large draft failure is reported");
        NSDictionary *afterDraft = [DroverKeychain status];
        expect(![afterDraft[@"sessionOnly"] boolValue] && [afterDraft[@"available"] boolValue],
               "large draft failure does not drop persistent storage");
        expect([[DroverKeychain get:first error:&error] isEqualToString:@"rotated-secret"],
               "refresh token survives a large draft failure");
      }
      expect([DroverKeychain set:second value:@"origin-secret" error:&error], "second persistent set");
      expect([DroverKeychain set:other value:@"other-secret" error:&error], "unrelated persistent set");
      expect([DroverKeychain clearPrefix:@"drover.native.test:" error:&error], "clear test prefix");
      expect([DroverKeychain get:first error:&error] == nil, "prefix clear removes the first item");
      expect([DroverKeychain get:second error:&error] == nil, "prefix clear removes the second item");
      expect([DroverKeychain get:other error:&error] == nil, "prefix clear removes matching items");
      expect([DroverKeychain remove:first error:&error], "missing item stays removable");
      NSDictionary *after = [DroverKeychain status];
      expect(![after[@"sessionOnly"] boolValue] && [after[@"available"] boolValue], "working Keychain stays persistent");
    }

    [DroverKeychain remove:first error:nil];
    [DroverKeychain remove:second error:nil];
    [DroverKeychain remove:other error:nil];
    [DroverKeychain remove:draft error:nil];
    if (failures) {
      fprintf(stderr, "%d Keychain checks failed\n", failures);
      return 1;
    }
    const char *mode = sessionOnly ? "session-only" : available ? "persistent" : "locked";
    fprintf(stdout, "Keychain storage checks passed (%s)\n", mode);
    return 0;
  }
}
