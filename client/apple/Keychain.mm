#import "Keychain.h"
#import <Security/Security.h>

static BOOL sessionOnly = NO;
static NSMutableDictionary<NSString *, NSString *> *memory;

static NSString *Service(void) {
  NSString *bundle = NSBundle.mainBundle.bundleIdentifier;
  return bundle.length ? bundle : @"ai.droverhand.client.dev";
}

static NSError *Fail(NSString *message) {
  return [NSError errorWithDomain:@"DroverKeychain" code:1 userInfo:@{NSLocalizedDescriptionKey : message}];
}

static BOOL Unavailable(OSStatus status) {
  return status == errSecMissingEntitlement || status == errSecNotAvailable || status == errSecInteractionNotAllowed;
}

static void Probe(void) {
  if (sessionOnly) return;
  NSDictionary *query = @{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : Service(),
    (__bridge id)kSecAttrAccount : @"drover.native.probe",
    (__bridge id)kSecMatchLimit : (__bridge id)kSecMatchLimitOne,
  };
  OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, NULL);
  if (Unavailable(status)) sessionOnly = YES;
}

static void EnsureMemory(void) {
  if (!memory) memory = [NSMutableDictionary new];
}

static NSMutableDictionary *Query(NSString *key) {
  return [@{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : Service(),
    (__bridge id)kSecAttrAccount : key,
  } mutableCopy];
}

@implementation DroverKeychain

+ (void)initialize {
  if (self == [DroverKeychain class]) EnsureMemory();
}

+ (NSDictionary *)status {
  Probe();
  return @{@"available" : @(!sessionOnly), @"sessionOnly" : @(sessionOnly)};
}

+ (nullable NSString *)get:(NSString *)key error:(NSError **)error {
  if (sessionOnly) return memory[key];
  NSMutableDictionary *query = Query(key);
  query[(__bridge id)kSecReturnData] = @YES;
  query[(__bridge id)kSecMatchLimit] = (__bridge id)kSecMatchLimitOne;
  CFTypeRef result = NULL;
  OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &result);
  if (Unavailable(status)) {
    sessionOnly = YES;
    return memory[key];
  }
  if (status == errSecItemNotFound) return nil;
  if (status != errSecSuccess || !result) {
    if (error) *error = Fail(@"Couldn’t read secure storage.");
    return nil;
  }
  NSData *data = CFBridgingRelease(result);
  return [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
}

+ (BOOL)set:(NSString *)key value:(NSString *)value error:(NSError **)error {
  if (sessionOnly) {
    memory[key] = value;
    return YES;
  }
  NSData *data = [value dataUsingEncoding:NSUTF8StringEncoding];
  NSMutableDictionary *query = Query(key);
  NSDictionary *attributes = @{
    (__bridge id)kSecValueData : data,
    (__bridge id)kSecAttrAccessible : (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
  };
  OSStatus status = SecItemUpdate((__bridge CFDictionaryRef)query, (__bridge CFDictionaryRef)attributes);
  if (status == errSecItemNotFound) {
    query[(__bridge id)kSecValueData] = data;
    query[(__bridge id)kSecAttrAccessible] = (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly;
    status = SecItemAdd((__bridge CFDictionaryRef)query, NULL);
  }
  if (Unavailable(status)) {
    sessionOnly = YES;
    memory[key] = value;
    return YES;
  }
  if (status != errSecSuccess) {
    if (error) *error = Fail(@"Couldn’t update secure storage.");
    return NO;
  }
  return YES;
}

+ (BOOL)remove:(NSString *)key error:(NSError **)error {
  [memory removeObjectForKey:key];
  if (sessionOnly) return YES;
  OSStatus status = SecItemDelete((__bridge CFDictionaryRef)Query(key));
  if (Unavailable(status)) {
    sessionOnly = YES;
    return YES;
  }
  if (status != errSecSuccess && status != errSecItemNotFound) {
    if (error) *error = Fail(@"Couldn’t clear secure storage entry.");
    return NO;
  }
  return YES;
}

+ (BOOL)clearPrefix:(NSString *)prefix error:(NSError **)error {
  for (NSString *key in memory.allKeys) {
    if ([key hasPrefix:prefix]) [memory removeObjectForKey:key];
  }
  if (sessionOnly) return YES;
  NSDictionary *query = @{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : Service(),
    (__bridge id)kSecReturnAttributes : @YES,
    (__bridge id)kSecMatchLimit : (__bridge id)kSecMatchLimitAll,
  };
  CFTypeRef result = NULL;
  OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &result);
  if (Unavailable(status)) {
    sessionOnly = YES;
    return YES;
  }
  if (status == errSecItemNotFound) return YES;
  if (status != errSecSuccess || !result) {
    if (error) *error = Fail(@"Couldn’t clear scoped secure storage.");
    return NO;
  }
  id released = CFBridgingRelease(result);
  NSArray *items = [released isKindOfClass:NSArray.class] ? released : @[ released ];
  for (NSDictionary *item in items) {
    NSString *account = item[(__bridge id)kSecAttrAccount];
    if (![account hasPrefix:prefix]) continue;
    if (![self remove:account error:error]) return NO;
  }
  return YES;
}

@end
