#import "Keychain.h"
#import <Security/Security.h>
#include <stdio.h>

extern void DroverKeychainTestingReset(void);
extern void DroverKeychainTestingRelaunch(void);
extern void DroverKeychainTestingForceCopy(OSStatus status);
extern void DroverKeychainTestingForceAdd(OSStatus status);
extern void DroverKeychainTestingForceUpdate(OSStatus status);
extern void DroverKeychainTestingForceDelete(OSStatus status);
extern BOOL DroverKeychainTestingHasItem(NSString *key);

static int failures = 0;

static void expect(BOOL ok, const char *message) {
  if (!ok) {
    fprintf(stderr, "FAIL %s\n", message);
    failures++;
  }
}

static BOOL persistent(void) {
  NSDictionary *status = [DroverKeychain status];
  return [status[@"available"] boolValue] && ![status[@"sessionOnly"] boolValue];
}

static BOOL sessionOnly(void) {
  NSDictionary *status = [DroverKeychain status];
  return ![status[@"available"] boolValue] && [status[@"sessionOnly"] boolValue];
}

static BOOL locked(void) {
  NSDictionary *status = [DroverKeychain status];
  return ![status[@"available"] boolValue] && ![status[@"sessionOnly"] boolValue];
}

int main(void) {
  @autoreleasepool {
    NSError *error = nil;
    NSString *refresh = @"drover.native.refresh:https://example.test/";
    NSString *draft = @"drover.local.v1:https%3A%2F%2Fexample.test:u:index";

    DroverKeychainTestingReset();
    expect(persistent(), "fake store starts persistent");
    expect([DroverKeychain set:refresh value:@"refresh-token" error:&error], "persistent secret write");
    expect(error == nil, "persistent secret write stays quiet");
    expect(DroverKeychainTestingHasItem(refresh), "persistent write reaches the store");
    DroverKeychainTestingRelaunch();
    expect([[DroverKeychain get:refresh error:&error] isEqualToString:@"refresh-token"], "cold restore reads the secret");

    DroverKeychainTestingReset();
    DroverKeychainTestingForceCopy(errSecItemNotFound);
    DroverKeychainTestingForceAdd(errSecMissingEntitlement);
    expect(sessionOnly(), "missing write entitlement is session-only");
    DroverKeychainTestingForceCopy(errSecSuccess);
    DroverKeychainTestingForceAdd(errSecSuccess);
    error = nil;
    expect([DroverKeychain set:refresh value:@"volatile-token" error:&error], "session-only native set keeps a process value");
    expect(!DroverKeychainTestingHasItem(refresh), "session-only set does not claim a Keychain item");
    DroverKeychainTestingRelaunch();
    DroverKeychainTestingForceCopy(errSecItemNotFound);
    DroverKeychainTestingForceAdd(errSecMissingEntitlement);
    expect([DroverKeychain get:refresh error:&error] == nil, "cold restore finds no session-only secret");

    DroverKeychainTestingReset();
    expect([DroverKeychain set:refresh value:@"kept-token" error:&error], "seed persistent secret");
    DroverKeychainTestingForceCopy(errSecInteractionNotAllowed);
    DroverKeychainTestingForceAdd(errSecInteractionNotAllowed);
    DroverKeychainTestingForceUpdate(errSecInteractionNotAllowed);
    DroverKeychainTestingForceDelete(errSecInteractionNotAllowed);
    DroverKeychainTestingRelaunch();
    expect(locked(), "transient lock is not reported as session-only");
    error = nil;
    expect([DroverKeychain get:refresh error:&error] == nil, "locked get returns no value");
    expect(error != nil, "locked get fails instead of looking empty");
    error = nil;
    expect(![DroverKeychain set:refresh value:@"locked-token" error:&error], "locked set fails");
    expect(error != nil, "locked set does not claim success");
    expect(DroverKeychainTestingHasItem(refresh), "locked set leaves the persisted secret");
    DroverKeychainTestingForceCopy(errSecSuccess);
    DroverKeychainTestingForceAdd(errSecSuccess);
    DroverKeychainTestingForceUpdate(errSecSuccess);
    DroverKeychainTestingForceDelete(errSecSuccess);
    expect(persistent(), "unlock restores persistent status");
    error = nil;
    expect([[DroverKeychain get:refresh error:&error] isEqualToString:@"kept-token"], "unlock reads the persisted secret");

    DroverKeychainTestingReset();
    expect([DroverKeychain set:refresh value:@"kept-token" error:&error], "seed before large draft");
    DroverKeychainTestingForceAdd(errSecParam);
    DroverKeychainTestingForceUpdate(errSecItemNotFound);
    error = nil;
    expect(![DroverKeychain set:draft value:@"large-draft" error:&error], "oversized draft write fails");
    expect(error != nil, "oversized draft failure is reported");
    DroverKeychainTestingForceAdd(errSecSuccess);
    DroverKeychainTestingForceUpdate(errSecSuccess);
    expect(persistent(), "oversized draft does not demote the store");
    expect([[DroverKeychain get:refresh error:&error] isEqualToString:@"kept-token"],
           "refresh token survives an oversized draft");

    DroverKeychainTestingReset();
    expect(persistent(), "probe write proves persistence");
    DroverKeychainTestingForceAdd(errSecMissingEntitlement);
    error = nil;
    expect(![DroverKeychain set:refresh value:@"claimed-token" error:&error],
           "entitlement loss during write fails");
    expect(error != nil, "entitlement loss is not reported as saved");
    expect(sessionOnly(), "entitlement loss becomes session-only");
    expect(!DroverKeychainTestingHasItem(refresh), "failed persistent write is not stored");

    if (failures) {
      fprintf(stderr, "%d Keychain policy checks failed\n", failures);
      return 1;
    }
    fprintf(stdout, "Keychain policy checks passed\n");
    return 0;
  }
}
