#import "UpgradeSession.h"
#include <stdio.h>

static int failures = 0;

static void expect(BOOL ok, const char *message) {
  if (!ok) {
    fprintf(stderr, "FAIL %s\n", message);
    failures++;
  }
}

@interface FakeUpgradeStore : NSObject <DroverUpgradeStore>
@property(nonatomic, copy) NSString *identity;
@property(nonatomic) BOOL available;
@property(nonatomic) BOOL persistFails;
@property(nonatomic, copy, nullable) NSString *pointer;
@property(nonatomic, strong) NSMutableDictionary<NSString *, NSString *> *secure;
@property(nonatomic) NSInteger writes;
@property(nonatomic) NSInteger clears;
@end

@implementation FakeUpgradeStore
- (instancetype)init {
  self = [super init];
  if (self) {
    _identity = DroverUpgradeProductionIdentity;
    _available = YES;
    _secure = [NSMutableDictionary new];
  }
  return self;
}
- (BOOL)secureStoreAvailable { return self.available; }
- (nullable NSString *)secureValueForKey:(NSString *)key unavailable:(BOOL *)unavailable {
  if (unavailable) *unavailable = !self.available;
  if (!self.available) return nil;
  return self.secure[key];
}
- (BOOL)setSecureValue:(NSString *)value forKey:(NSString *)key {
  self.writes++;
  if (self.persistFails || !self.available) return NO;
  self.secure[key] = value;
  return YES;
}
- (nullable NSString *)legacyPointer { return self.pointer; }
- (void)clearLegacyPointer {
  self.clears++;
  self.pointer = nil;
}
@end

static NSString *RefreshKey(NSString *legacy) {
  return [DroverUpgradeRefreshPrefix stringByAppendingString:legacy];
}

static FakeUpgradeStore *SignedInUpgrade(void) {
  FakeUpgradeStore *store = [FakeUpgradeStore new];
  store.pointer = @"https://signed-in.example.test/";
  store.secure[RefreshKey(store.pointer)] = @"upgrade-refresh";
  return store;
}

int main(void) {
  @autoreleasepool {
    FakeUpgradeStore *upgrade = SignedInUpgrade();
    NSString *migrated = [DroverUpgradeSession originAfterReading:nil store:upgrade];
    expect([migrated isEqualToString:@"https://signed-in.example.test"], "signed-in upgrade returns the modern origin");
    expect([upgrade.secure[DroverUpgradeOriginKey] isEqualToString:@"https://signed-in.example.test"],
           "signed-in upgrade writes the modern origin");
    expect(upgrade.pointer == nil && upgrade.clears == 1, "signed-in upgrade clears the obsolete pointer");
    expect([upgrade.secure[RefreshKey(@"https://signed-in.example.test/")] isEqualToString:@"upgrade-refresh"],
           "signed-in upgrade leaves the matching refresh credential");

    FakeUpgradeStore *signedOut = [FakeUpgradeStore new];
    signedOut.secure[RefreshKey(@"https://signed-out.example.test/")] = @"stale-refresh";
    expect([DroverUpgradeSession originAfterReading:nil store:signedOut] == nil, "sign-out without a pointer stays signed out");
    expect(signedOut.secure[DroverUpgradeOriginKey] == nil && signedOut.writes == 0, "sign-out does not write a modern origin");

    FakeUpgradeStore *reinstall = [FakeUpgradeStore new];
    reinstall.secure[RefreshKey(@"https://reinstall.example.test/")] = @"leftover-refresh";
    expect([DroverUpgradeSession originAfterReading:nil store:reinstall] == nil, "reinstall without UserDefaults stays signed out");
    expect(reinstall.writes == 0, "reinstall does not adopt a leftover refresh credential");

    FakeUpgradeStore *stale = [FakeUpgradeStore new];
    stale.pointer = @"https://stale.example.test/";
    expect([DroverUpgradeSession originAfterReading:nil store:stale] == nil, "pointer without a matching credential stays signed out");
    expect([stale.pointer isEqualToString:@"https://stale.example.test/"] && stale.writes == 0,
           "stale pointer is left unused");

    NSArray<NSString *> *malformed = @[
      @"https://malformed.example.test",
      @"http://malformed.example.test/",
      @"https://malformed.example.test/path",
      @"https://malformed.example.test/?q=1",
      @"https://malformed.example.test/#x",
      @"https://user@malformed.example.test/",
      @"https://Malformed.example.test/",
      @"https://malformed.example.test:443/",
      @" https://malformed.example.test/",
      @"https://malformed.example.test/ ",
      @"",
    ];
    for (NSString *pointer in malformed) {
      FakeUpgradeStore *bad = [FakeUpgradeStore new];
      bad.pointer = pointer;
      bad.secure[RefreshKey(@"https://malformed.example.test/")] = @"malformed-refresh";
      expect([DroverUpgradeSession originAfterReading:nil store:bad] == nil, "malformed pointer is refused");
      expect(bad.writes == 0 && bad.clears == 0, "malformed pointer is left unchanged");
    }

    FakeUpgradeStore *mismatch = [FakeUpgradeStore new];
    mismatch.pointer = @"https://one.example.test/";
    mismatch.secure[RefreshKey(@"https://two.example.test/")] = @"other-refresh";
    mismatch.secure[RefreshKey(@"https://one.example.test")] = @"slashless-refresh";
    expect([DroverUpgradeSession originAfterReading:nil store:mismatch] == nil, "mismatched credential is refused");
    expect(mismatch.writes == 0 && [mismatch.pointer isEqualToString:@"https://one.example.test/"],
           "mismatch leaves the pointer unused");

    FakeUpgradeStore *blank = SignedInUpgrade();
    blank.secure[RefreshKey(blank.pointer)] = @"   ";
    expect([DroverUpgradeSession originAfterReading:nil store:blank] == nil, "blank credential is refused");

    FakeUpgradeStore *unavailable = SignedInUpgrade();
    unavailable.available = NO;
    expect([DroverUpgradeSession originAfterReading:nil store:unavailable] == nil, "unavailable store does not migrate");
    expect(unavailable.writes == 0 && [unavailable.pointer isEqualToString:@"https://signed-in.example.test/"],
           "unavailable store keeps the pointer for a later launch");

    FakeUpgradeStore *persist = SignedInUpgrade();
    persist.persistFails = YES;
    expect([DroverUpgradeSession originAfterReading:nil store:persist] == nil, "failed persist does not restore");
    expect([persist.pointer isEqualToString:@"https://signed-in.example.test/"], "failed persist keeps the pointer");

    FakeUpgradeStore *modern = SignedInUpgrade();
    modern.secure[DroverUpgradeOriginKey] = @"https://modern.example.test";
    NSString *kept = [DroverUpgradeSession originAfterReading:@"https://modern.example.test" store:modern];
    expect([kept isEqualToString:@"https://modern.example.test"], "existing modern origin wins");
    expect(modern.writes == 0 && modern.pointer == nil, "existing modern origin clears the obsolete pointer");

    FakeUpgradeStore *dev = SignedInUpgrade();
    dev.identity = @"ai.droverhand.client.dev";
    expect([DroverUpgradeSession originAfterReading:nil store:dev] == nil, "development identity never migrates");
    expect(dev.writes == 0 && dev.clears == 0 && [dev.pointer isEqualToString:@"https://signed-in.example.test/"],
           "development identity leaves legacy state untouched");
    [DroverUpgradeSession noteSecureWrite:DroverUpgradeOriginKey store:dev];
    [DroverUpgradeSession noteSecureRemove:DroverUpgradeOriginKey store:dev];
    expect(dev.clears == 0, "development identity never clears the production pointer");

    FakeUpgradeStore *save = SignedInUpgrade();
    [DroverUpgradeSession noteSecureWrite:DroverUpgradeOriginKey store:save];
    expect(save.pointer == nil && save.clears == 1, "modern origin save clears the obsolete pointer");

    FakeUpgradeStore *logout = SignedInUpgrade();
    [DroverUpgradeSession noteSecureRemove:RefreshKey(logout.pointer) store:logout];
    expect(logout.pointer == nil, "logout refresh removal clears the obsolete pointer");

    FakeUpgradeStore *prefix = SignedInUpgrade();
    [DroverUpgradeSession noteSecureClearPrefix:@"drover.native." store:prefix];
    expect(prefix.pointer == nil, "scoped secure clear removes the obsolete pointer");

    FakeUpgradeStore *port = [FakeUpgradeStore new];
    port.pointer = @"https://signed-in.example.test:8443/";
    port.secure[RefreshKey(port.pointer)] = @"port-refresh";
    expect([[DroverUpgradeSession originAfterReading:nil store:port] isEqualToString:@"https://signed-in.example.test:8443"],
           "canonical HTTPS origin with a port migrates");

    if (failures) {
      fprintf(stderr, "%d upgrade session checks failed\n", failures);
      return 1;
    }
    fprintf(stdout, "Upgrade session checks passed\n");
    return 0;
  }
}
