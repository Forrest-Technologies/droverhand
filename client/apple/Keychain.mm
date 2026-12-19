#import "Keychain.h"
#import <Security/Security.h>

static BOOL sessionOnly = NO;
static BOOL storeLocked = NO;
static BOOL probed = NO;
static NSMutableDictionary<NSString *, NSString *> *memory;
static NSLock *gate;

static NSString *Service(void) {
  NSString *bundle = NSBundle.mainBundle.bundleIdentifier;
  return bundle.length ? bundle : @"ai.droverhand.client.dev";
}

static NSString *ProbeAccount(void) {
  return @"drover.native.probe";
}

static NSError *Fail(NSString *message) {
  return [NSError errorWithDomain:@"DroverKeychain" code:1 userInfo:@{NSLocalizedDescriptionKey : message}];
}

static BOOL MissingStore(OSStatus status) {
  return status == errSecMissingEntitlement;
}

static BOOL Transient(OSStatus status) {
  return status == errSecInteractionNotAllowed || status == errSecNotAvailable;
}

static void EnsureMemory(void) {
  if (!memory) memory = [NSMutableDictionary new];
}

static void EnsureGate(void) {
  if (!gate) gate = [NSLock new];
}

static NSMutableDictionary *Query(NSString *key) {
  return [@{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : Service(),
    (__bridge id)kSecAttrAccount : key,
  } mutableCopy];
}

#if DROVER_KEYCHAIN_TESTING
static BOOL testing = NO;
static OSStatus forcedCopy = errSecSuccess;
static OSStatus forcedAdd = errSecSuccess;
static OSStatus forcedUpdate = errSecSuccess;
static OSStatus forcedDelete = errSecSuccess;
static NSMutableDictionary<NSString *, NSData *> *fakeItems;

static void EnsureFake(void) {
  if (!fakeItems) fakeItems = [NSMutableDictionary new];
}

static NSString *AccountOf(NSDictionary *query) {
  id account = query[(__bridge id)kSecAttrAccount];
  return [account isKindOfClass:NSString.class] ? account : nil;
}

static OSStatus TestCopy(NSDictionary *query, CFTypeRef *result) {
  if (forcedCopy) return forcedCopy;
  EnsureFake();
  NSString *account = AccountOf(query);
  BOOL wantData = [query[(__bridge id)kSecReturnData] boolValue];
  BOOL wantAttrs = [query[(__bridge id)kSecReturnAttributes] boolValue];
  BOOL all = [query[(__bridge id)kSecMatchLimit] isEqual:(__bridge id)kSecMatchLimitAll];
  if (account.length) {
    NSData *data = fakeItems[account];
    if (!data) return errSecItemNotFound;
    if (!result) return errSecSuccess;
    if (wantData) {
      *result = CFBridgingRetain(data);
      return errSecSuccess;
    }
    if (wantAttrs) {
      *result = CFBridgingRetain(@{(__bridge id)kSecAttrAccount : account});
      return errSecSuccess;
    }
    return errSecSuccess;
  }
  if (fakeItems.count == 0) return errSecItemNotFound;
  if (!result) return errSecSuccess;
  if (all || fakeItems.count > 1) {
    NSMutableArray *items = [NSMutableArray new];
    for (NSString *key in fakeItems) {
      if (wantData) [items addObject:fakeItems[key]];
      else [items addObject:@{(__bridge id)kSecAttrAccount : key}];
    }
    *result = CFBridgingRetain(items);
    return errSecSuccess;
  }
  NSString *only = fakeItems.allKeys.firstObject;
  if (wantData) *result = CFBridgingRetain(fakeItems[only]);
  else *result = CFBridgingRetain(@{(__bridge id)kSecAttrAccount : only});
  return errSecSuccess;
}

static OSStatus TestAdd(NSDictionary *query) {
  if (forcedAdd) return forcedAdd;
  EnsureFake();
  NSString *account = AccountOf(query);
  NSData *data = query[(__bridge id)kSecValueData];
  if (!account.length || ![data isKindOfClass:NSData.class]) return errSecParam;
  if (fakeItems[account]) return errSecDuplicateItem;
  fakeItems[account] = data;
  return errSecSuccess;
}

static OSStatus TestUpdate(NSDictionary *query, NSDictionary *attributes) {
  if (forcedUpdate) return forcedUpdate;
  EnsureFake();
  NSString *account = AccountOf(query);
  NSData *data = attributes[(__bridge id)kSecValueData];
  if (!account.length || ![data isKindOfClass:NSData.class]) return errSecParam;
  if (!fakeItems[account]) return errSecItemNotFound;
  fakeItems[account] = data;
  return errSecSuccess;
}

static OSStatus TestDelete(NSDictionary *query) {
  if (forcedDelete) return forcedDelete;
  EnsureFake();
  NSString *account = AccountOf(query);
  if (account.length) {
    if (!fakeItems[account]) return errSecItemNotFound;
    [fakeItems removeObjectForKey:account];
    return errSecSuccess;
  }
  if (fakeItems.count == 0) return errSecItemNotFound;
  [fakeItems removeAllObjects];
  return errSecSuccess;
}
#endif

static OSStatus ItemCopy(NSDictionary *query, CFTypeRef *result) {
#if DROVER_KEYCHAIN_TESTING
  if (testing) return TestCopy(query, result);
#endif
  return SecItemCopyMatching((__bridge CFDictionaryRef)query, result);
}

static OSStatus ItemAdd(NSDictionary *query) {
#if DROVER_KEYCHAIN_TESTING
  if (testing) return TestAdd(query);
#endif
  return SecItemAdd((__bridge CFDictionaryRef)query, NULL);
}

static OSStatus ItemUpdate(NSDictionary *query, NSDictionary *attributes) {
#if DROVER_KEYCHAIN_TESTING
  if (testing) return TestUpdate(query, attributes);
#endif
  return SecItemUpdate((__bridge CFDictionaryRef)query, (__bridge CFDictionaryRef)attributes);
}

static OSStatus ItemDelete(NSDictionary *query) {
#if DROVER_KEYCHAIN_TESTING
  if (testing) return TestDelete(query);
#endif
  return SecItemDelete((__bridge CFDictionaryRef)query);
}

static void NoteStatus(OSStatus status) {
  if (MissingStore(status)) {
    sessionOnly = YES;
    storeLocked = NO;
    probed = YES;
    return;
  }
  if (Transient(status)) {
    storeLocked = YES;
    probed = NO;
  }
}

static BOOL WriteProbeItem(void) {
  NSData *marker = [@"probe" dataUsingEncoding:NSUTF8StringEncoding];
  NSMutableDictionary *query = Query(ProbeAccount());
  NSDictionary *attributes = @{
    (__bridge id)kSecValueData : marker,
    (__bridge id)kSecAttrAccessible : (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
  };
  OSStatus status = ItemUpdate(query, attributes);
  if (status == errSecItemNotFound) {
    query[(__bridge id)kSecValueData] = marker;
    query[(__bridge id)kSecAttrAccessible] = (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly;
    status = ItemAdd(query);
    if (status == errSecDuplicateItem) status = ItemUpdate(Query(ProbeAccount()), attributes);
  }
  if (status != errSecSuccess) {
    NoteStatus(status);
    return NO;
  }
  ItemDelete(Query(ProbeAccount()));
  storeLocked = NO;
  probed = YES;
  return YES;
}

static void Probe(void) {
  if (sessionOnly) return;
  if (probed && !storeLocked) return;
  NSDictionary *query = @{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : Service(),
    (__bridge id)kSecAttrAccount : ProbeAccount(),
    (__bridge id)kSecMatchLimit : (__bridge id)kSecMatchLimitOne,
  };
  OSStatus status = ItemCopy(query, NULL);
  if (MissingStore(status) || Transient(status)) {
    NoteStatus(status);
    return;
  }
  if (status != errSecSuccess && status != errSecItemNotFound) {
    storeLocked = YES;
    probed = NO;
    return;
  }
  WriteProbeItem();
}

static BOOL Ready(NSError **error, NSString *message) {
  Probe();
  if (sessionOnly) return YES;
  if (storeLocked || !probed) {
    if (error) *error = Fail(message);
    return NO;
  }
  return YES;
}

@interface DroverKeychain ()
+ (BOOL)getUnlocked:(NSString *)key value:(NSString **)value error:(NSError **)error;
+ (BOOL)setUnlocked:(NSString *)key value:(NSString *)value error:(NSError **)error;
+ (BOOL)removeUnlocked:(NSString *)key error:(NSError **)error;
+ (BOOL)clearPrefixUnlocked:(NSString *)prefix error:(NSError **)error;
@end

@implementation DroverKeychain

+ (void)initialize {
  if (self == [DroverKeychain class]) {
    EnsureMemory();
    EnsureGate();
  }
}

+ (NSDictionary *)status {
  [gate lock];
  Probe();
  NSDictionary *status;
  if (sessionOnly) status = @{@"available" : @NO, @"sessionOnly" : @YES};
  else if (storeLocked || !probed) status = @{@"available" : @NO, @"sessionOnly" : @NO};
  else status = @{@"available" : @YES, @"sessionOnly" : @NO};
  [gate unlock];
  return status;
}

+ (nullable NSString *)get:(NSString *)key error:(NSError **)error {
  [gate lock];
  NSString *value = nil;
  if (![self getUnlocked:key value:&value error:error]) value = nil;
  [gate unlock];
  return value;
}

+ (BOOL)getUnlocked:(NSString *)key value:(NSString **)value error:(NSError **)error {
  if (sessionOnly) {
    if (value) *value = memory[key];
    return YES;
  }
  if (!Ready(error, @"Couldn’t read secure storage.")) return NO;
  if (sessionOnly) {
    if (value) *value = memory[key];
    return YES;
  }
  NSMutableDictionary *query = Query(key);
  query[(__bridge id)kSecReturnData] = @YES;
  query[(__bridge id)kSecMatchLimit] = (__bridge id)kSecMatchLimitOne;
  CFTypeRef result = NULL;
  OSStatus status = ItemCopy(query, &result);
  if (MissingStore(status)) {
    if (result) CFRelease(result);
    NoteStatus(status);
    if (value) *value = memory[key];
    return YES;
  }
  if (Transient(status)) {
    if (result) CFRelease(result);
    NoteStatus(status);
    if (error) *error = Fail(@"Couldn’t read secure storage.");
    return NO;
  }
  if (status == errSecItemNotFound) {
    if (value) *value = nil;
    return YES;
  }
  if (status != errSecSuccess || !result) {
    if (result) CFRelease(result);
    if (error) *error = Fail(@"Couldn’t read secure storage.");
    return NO;
  }
  NSData *data = CFBridgingRelease(result);
  NSString *decoded = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
  if (!decoded) {
    if (error) *error = Fail(@"Couldn’t read secure storage.");
    return NO;
  }
  if (value) *value = decoded;
  return YES;
}

+ (BOOL)set:(NSString *)key value:(NSString *)value error:(NSError **)error {
  [gate lock];
  BOOL ok = [self setUnlocked:key value:value error:error];
  [gate unlock];
  return ok;
}

+ (BOOL)setUnlocked:(NSString *)key value:(NSString *)value error:(NSError **)error {
  if (sessionOnly) {
    memory[key] = value;
    return YES;
  }
  if (!Ready(error, @"Couldn’t update secure storage.")) return NO;
  if (sessionOnly) {
    memory[key] = value;
    return YES;
  }
  NSData *data = [value dataUsingEncoding:NSUTF8StringEncoding];
  if (!data) {
    if (error) *error = Fail(@"Couldn’t update secure storage.");
    return NO;
  }
  NSMutableDictionary *query = Query(key);
  NSDictionary *attributes = @{
    (__bridge id)kSecValueData : data,
    (__bridge id)kSecAttrAccessible : (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
  };
  OSStatus status = ItemUpdate(query, attributes);
  if (status == errSecItemNotFound) {
    query[(__bridge id)kSecValueData] = data;
    query[(__bridge id)kSecAttrAccessible] = (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly;
    status = ItemAdd(query);
    if (status == errSecDuplicateItem) status = ItemUpdate(Query(key), attributes);
  }
  if (MissingStore(status)) {
    NoteStatus(status);
    memory[key] = value;
    if (error) *error = Fail(@"Couldn’t update secure storage.");
    return NO;
  }
  if (Transient(status)) {
    NoteStatus(status);
    if (error) *error = Fail(@"Couldn’t update secure storage.");
    return NO;
  }
  if (status != errSecSuccess) {
    if (error) *error = Fail(@"Couldn’t update secure storage.");
    return NO;
  }
  return YES;
}

+ (BOOL)remove:(NSString *)key error:(NSError **)error {
  [gate lock];
  BOOL ok = [self removeUnlocked:key error:error];
  [gate unlock];
  return ok;
}

+ (BOOL)removeUnlocked:(NSString *)key error:(NSError **)error {
  [memory removeObjectForKey:key];
  if (sessionOnly) return YES;
  if (!Ready(error, @"Couldn’t clear secure storage entry.")) return NO;
  if (sessionOnly) return YES;
  OSStatus status = ItemDelete(Query(key));
  if (MissingStore(status)) {
    NoteStatus(status);
    return YES;
  }
  if (Transient(status)) {
    NoteStatus(status);
    if (error) *error = Fail(@"Couldn’t clear secure storage entry.");
    return NO;
  }
  if (status != errSecSuccess && status != errSecItemNotFound) {
    if (error) *error = Fail(@"Couldn’t clear secure storage entry.");
    return NO;
  }
  return YES;
}

+ (BOOL)clearPrefix:(NSString *)prefix error:(NSError **)error {
  [gate lock];
  BOOL ok = [self clearPrefixUnlocked:prefix error:error];
  [gate unlock];
  return ok;
}

+ (BOOL)clearPrefixUnlocked:(NSString *)prefix error:(NSError **)error {
  for (NSString *key in memory.allKeys) {
    if ([key hasPrefix:prefix]) [memory removeObjectForKey:key];
  }
  if (sessionOnly) return YES;
  if (!Ready(error, @"Couldn’t clear scoped secure storage.")) return NO;
  if (sessionOnly) return YES;
  NSDictionary *query = @{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : Service(),
    (__bridge id)kSecReturnAttributes : @YES,
    (__bridge id)kSecMatchLimit : (__bridge id)kSecMatchLimitAll,
  };
  CFTypeRef result = NULL;
  OSStatus status = ItemCopy(query, &result);
  if (MissingStore(status)) {
    if (result) CFRelease(result);
    NoteStatus(status);
    return YES;
  }
  if (Transient(status)) {
    if (result) CFRelease(result);
    NoteStatus(status);
    if (error) *error = Fail(@"Couldn’t clear scoped secure storage.");
    return NO;
  }
  if (status == errSecItemNotFound) return YES;
  if (status != errSecSuccess || !result) {
    if (result) CFRelease(result);
    if (error) *error = Fail(@"Couldn’t clear scoped secure storage.");
    return NO;
  }
  id released = CFBridgingRelease(result);
  NSArray *items = [released isKindOfClass:NSArray.class] ? released : @[ released ];
  for (NSDictionary *item in items) {
    NSString *account = item[(__bridge id)kSecAttrAccount];
    if (![account hasPrefix:prefix]) continue;
    if (![self removeUnlocked:account error:error]) return NO;
  }
  return YES;
}

@end

#if DROVER_KEYCHAIN_TESTING
void DroverKeychainTestingReset(void) {
  EnsureMemory();
  EnsureGate();
  EnsureFake();
  [gate lock];
  sessionOnly = NO;
  storeLocked = NO;
  probed = NO;
  testing = YES;
  forcedCopy = errSecSuccess;
  forcedAdd = errSecSuccess;
  forcedUpdate = errSecSuccess;
  forcedDelete = errSecSuccess;
  [memory removeAllObjects];
  [fakeItems removeAllObjects];
  [gate unlock];
}

void DroverKeychainTestingRelaunch(void) {
  EnsureMemory();
  EnsureGate();
  [gate lock];
  sessionOnly = NO;
  storeLocked = NO;
  probed = NO;
  [memory removeAllObjects];
  [gate unlock];
}

void DroverKeychainTestingForceCopy(OSStatus status) {
  forcedCopy = status;
}

void DroverKeychainTestingForceAdd(OSStatus status) {
  forcedAdd = status;
}

void DroverKeychainTestingForceUpdate(OSStatus status) {
  forcedUpdate = status;
}

void DroverKeychainTestingForceDelete(OSStatus status) {
  forcedDelete = status;
}

BOOL DroverKeychainTestingHasItem(NSString *key) {
  EnsureFake();
  return fakeItems[key] != nil;
}
#endif
