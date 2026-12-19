#import "UpgradeSession.h"
#import "Keychain.h"

NSString *const DroverUpgradeProductionIdentity = @"ai.droverhand.client";
NSString *const DroverUpgradeShippedIdentity = @"com.forresttechnologies.drover.client";
NSString *const DroverUpgradeOriginKey = @"drover.native.origin";
NSString *const DroverUpgradeLegacyPointerKey = @"drover.server";
NSString *const DroverUpgradeRefreshPrefix = @"drover.native.refresh:";
NSString *const DroverUpgradeMacDesktopKeychainService = @"Drover";

@interface DroverUpgradeHostStore : NSObject <DroverUpgradeStore>
@end

static BOOL ProductionIdentity(NSString *identity) {
  return [identity isEqualToString:DroverUpgradeProductionIdentity];
}

static BOOL LegacyUpgradeAllowed(id<DroverUpgradeStore> store) {
  return store.legacyUpgradeAllowed && ProductionIdentity(store.identity);
}

static NSString *_Nullable CanonicalLegacyOrigin(NSString *_Nullable pointer) {
  if (pointer.length == 0) return nil;
  if ([pointer rangeOfCharacterFromSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].location != NSNotFound) {
    return nil;
  }
  NSURLComponents *parts = [NSURLComponents componentsWithString:pointer];
  if (!parts || ![parts.scheme isEqualToString:@"https"]) return nil;
  if (parts.user.length || parts.password.length || parts.query.length || parts.fragment.length) return nil;
  if (![parts.path isEqualToString:@"/"]) return nil;
  NSString *host = parts.host;
  if (host.length == 0) return nil;
  if (parts.port && parts.port.integerValue == 443) return nil;
  NSURLComponents *built = [NSURLComponents new];
  built.scheme = @"https";
  built.host = host.lowercaseString;
  if (parts.port) built.port = parts.port;
  built.path = @"/";
  NSString *canonical = built.string;
  if (canonical.length == 0 || ![canonical isEqualToString:pointer]) return nil;
  return canonical;
}

static NSString *ModernOrigin(NSString *legacyOrigin) {
  return [legacyOrigin substringToIndex:legacyOrigin.length - 1];
}

static NSString *RefreshAccount(NSString *legacyOrigin) {
  return [DroverUpgradeRefreshPrefix stringByAppendingString:legacyOrigin];
}

static BOOL UsableRefresh(NSString *_Nullable value) {
  if (value.length == 0) return NO;
  return [value rangeOfCharacterFromSet:NSCharacterSet.whitespaceAndNewlineCharacterSet].location == NSNotFound;
}

static void ClearObsoletePointer(id<DroverUpgradeStore> store) {
  if (!LegacyUpgradeAllowed(store)) return;
  [store clearLegacyPointer];
}

@implementation DroverUpgradeSession

+ (nullable NSString *)originAfterReading:(nullable NSString *)modernOrigin store:(id<DroverUpgradeStore>)store {
  if (!LegacyUpgradeAllowed(store)) return modernOrigin;
  if (modernOrigin) {
    ClearObsoletePointer(store);
    return modernOrigin;
  }
  if (!store.secureStoreAvailable) return nil;
  NSString *legacy = CanonicalLegacyOrigin(store.legacyPointer);
  if (!legacy) return nil;
  BOOL unavailable = NO;
  NSString *refresh = [store secureValueForKey:RefreshAccount(legacy) unavailable:&unavailable];
  if (unavailable || !UsableRefresh(refresh)) return nil;
  NSString *modern = ModernOrigin(legacy);
  if (![store setSecureValue:modern forKey:DroverUpgradeOriginKey]) return nil;
  ClearObsoletePointer(store);
  return modern;
}

+ (void)noteSecureWrite:(NSString *)key store:(id<DroverUpgradeStore>)store {
  if ([key isEqualToString:DroverUpgradeOriginKey]) ClearObsoletePointer(store);
}

+ (void)noteSecureRemove:(NSString *)key store:(id<DroverUpgradeStore>)store {
  if ([key isEqualToString:DroverUpgradeOriginKey] || [key hasPrefix:DroverUpgradeRefreshPrefix]) {
    ClearObsoletePointer(store);
  }
}

+ (void)noteSecureClearPrefix:(NSString *)prefix store:(id<DroverUpgradeStore>)store {
  if (prefix.length == 0) return;
  if ([DroverUpgradeOriginKey hasPrefix:prefix] || [DroverUpgradeRefreshPrefix hasPrefix:prefix] ||
      [prefix hasPrefix:DroverUpgradeRefreshPrefix]) {
    ClearObsoletePointer(store);
  }
}

+ (nullable NSString *)restoredOrigin:(nullable NSString *)modernOrigin {
  return [self originAfterReading:modernOrigin store:[DroverUpgradeHostStore new]];
}

+ (void)noteModernWrite:(NSString *)key {
  [self noteSecureWrite:key store:[DroverUpgradeHostStore new]];
}

+ (void)noteModernRemove:(NSString *)key {
  [self noteSecureRemove:key store:[DroverUpgradeHostStore new]];
}

+ (void)noteModernClearPrefix:(NSString *)prefix {
  [self noteSecureClearPrefix:prefix store:[DroverUpgradeHostStore new]];
}

@end

@implementation DroverUpgradeHostStore

- (NSString *)identity {
  NSString *bundle = NSBundle.mainBundle.bundleIdentifier;
  return bundle.length ? bundle : @"";
}

- (BOOL)legacyUpgradeAllowed {
#if TARGET_OS_MACCATALYST
  return NO;
#else
  return YES;
#endif
}

- (BOOL)secureStoreAvailable {
  NSDictionary *status = [DroverKeychain status];
  return [status[@"available"] boolValue] && ![status[@"sessionOnly"] boolValue];
}

- (nullable NSString *)secureValueForKey:(NSString *)key unavailable:(BOOL *)unavailable {
  if (unavailable) *unavailable = NO;
  if (!self.secureStoreAvailable) {
    if (unavailable) *unavailable = YES;
    return nil;
  }
  NSError *error = nil;
  NSString *value = [DroverKeychain get:key error:&error];
  if (error || !self.secureStoreAvailable) {
    if (unavailable) *unavailable = YES;
    return nil;
  }
  return value;
}

- (BOOL)setSecureValue:(NSString *)value forKey:(NSString *)key {
  if (!self.secureStoreAvailable) return NO;
  NSError *error = nil;
  if (![DroverKeychain set:key value:value error:&error] || error) return NO;
  return self.secureStoreAvailable;
}

- (nullable NSString *)legacyPointer {
  if (!self.legacyUpgradeAllowed) return nil;
  id stored = [NSUserDefaults.standardUserDefaults objectForKey:DroverUpgradeLegacyPointerKey];
  return [stored isKindOfClass:NSString.class] ? stored : nil;
}

- (void)clearLegacyPointer {
  if (!self.legacyUpgradeAllowed) return;
  [NSUserDefaults.standardUserDefaults removeObjectForKey:DroverUpgradeLegacyPointerKey];
}

@end
