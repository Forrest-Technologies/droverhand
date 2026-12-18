#import "Keychain.h"
#include <stdio.h>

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

int main(void) {
  @autoreleasepool {
    NSDictionary *status = [DroverKeychain status];
    BOOL sessionOnly = [status[@"sessionOnly"] boolValue];
    BOOL available = [status[@"available"] boolValue];
    expect(sessionOnly != available, "status reports one storage mode");

    NSString *first = uniqueKey(@"refresh");
    NSString *second = uniqueKey(@"origin");
    NSString *other = uniqueKey(@"other");
    NSError *error = nil;

    if (sessionOnly) {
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
    if (failures) {
      fprintf(stderr, "%d Keychain checks failed\n", failures);
      return 1;
    }
    fprintf(stdout, "Keychain storage checks passed (%s)\n", sessionOnly ? "session-only" : "persistent");
    return 0;
  }
}
