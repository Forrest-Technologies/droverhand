#import "Keychain.h"
#import <Security/Security.h>

static BOOL sessionOnly = NO;
static BOOL storeLocked = NO;
static BOOL probed = NO;
static NSMutableDictionary<NSString *, NSString *> *memory;
static NSMutableDictionary<NSString *, NSString *> *nativeMemory;
static NSLock *gate;

static NSString *Service(void) {
  NSString *bundle = NSBundle.mainBundle.bundleIdentifier;
  return bundle.length ? bundle : @"ai.droverhand.client.dev";
}

static NSString *NativeService(void) {
  return [Service() stringByAppendingString:@".native"];
}

static NSMutableDictionary<NSString *, NSString *> *MemoryOf(NSString *service) {
  return [service isEqualToString:NativeService()] ? nativeMemory : memory;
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
  if (!nativeMemory) nativeMemory = [NSMutableDictionary new];
}

static void EnsureGate(void) {
  if (!gate) gate = [NSLock new];
}

static NSMutableDictionary *Query(NSString *service, NSString *key) {
  return [@{
    (__bridge id)kSecClass : (__bridge id)kSecClassGenericPassword,
    (__bridge id)kSecAttrService : service,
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

static NSString *FakePrefix(NSString *service) {
  return [service stringByAppendingString:@"\n"];
}

/// The name of the item in the stand-in, which keeps the services apart as the Keychain does.
static NSString *AccountOf(NSDictionary *query) {
  id account = query[(__bridge id)kSecAttrAccount];
  if (![account isKindOfClass:NSString.class]) return nil;
  return [FakePrefix(query[(__bridge id)kSecAttrService]) stringByAppendingString:account];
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
  NSString *prefix = FakePrefix(query[(__bridge id)kSecAttrService]);
  NSMutableArray *items = [NSMutableArray new];
  for (NSString *key in fakeItems) {
    if (![key hasPrefix:prefix]) continue;
    if (wantData) [items addObject:fakeItems[key]];
    else [items addObject:@{(__bridge id)kSecAttrAccount : [key substringFromIndex:prefix.length]}];
  }
  if (items.count == 0) return errSecItemNotFound;
  if (result) *result = CFBridgingRetain(all || items.count > 1 ? items : items.firstObject);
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
  NSMutableDictionary *query = Query(Service(), ProbeAccount());
  NSDictionary *attributes = @{
    (__bridge id)kSecValueData : marker,
    (__bridge id)kSecAttrAccessible : (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
  };
  OSStatus status = ItemUpdate(query, attributes);
  if (status == errSecItemNotFound) {
    query[(__bridge id)kSecValueData] = marker;
    query[(__bridge id)kSecAttrAccessible] = (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly;
    status = ItemAdd(query);
    if (status == errSecDuplicateItem) status = ItemUpdate(Query(Service(), ProbeAccount()), attributes);
  }
  if (status != errSecSuccess) {
    NoteStatus(status);
    return NO;
  }
  ItemDelete(Query(Service(), ProbeAccount()));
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
+ (BOOL)getUnlocked:(NSString *)key service:(NSString *)service value:(NSString **)value error:(NSError **)error;
+ (BOOL)setUnlocked:(NSString *)key service:(NSString *)service value:(NSString *)value error:(NSError **)error;
+ (BOOL)removeUnlocked:(NSString *)key service:(NSString *)service error:(NSError **)error;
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
  return [self get:key service:Service() error:error];
}

+ (nullable NSString *)getNative:(NSString *)key error:(NSError **)error {
  return [self get:key service:NativeService() error:error];
}

+ (nullable NSString *)get:(NSString *)key service:(NSString *)service error:(NSError **)error {
  [gate lock];
  NSString *value = nil;
  if (![self getUnlocked:key service:service value:&value error:error]) value = nil;
  [gate unlock];
  return value;
}

+ (BOOL)getUnlocked:(NSString *)key service:(NSString *)service value:(NSString **)value error:(NSError **)error {
  if (sessionOnly) {
    if (value) *value = MemoryOf(service)[key];
    return YES;
  }
  if (!Ready(error, @"Couldn’t read secure storage.")) return NO;
  if (sessionOnly) {
    if (value) *value = MemoryOf(service)[key];
    return YES;
  }
  NSMutableDictionary *query = Query(service, key);
  query[(__bridge id)kSecReturnData] = @YES;
  query[(__bridge id)kSecMatchLimit] = (__bridge id)kSecMatchLimitOne;
  CFTypeRef result = NULL;
  OSStatus status = ItemCopy(query, &result);
  if (MissingStore(status)) {
    if (result) CFRelease(result);
    NoteStatus(status);
    if (value) *value = MemoryOf(service)[key];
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
  return [self set:key service:Service() value:value error:error];
}

+ (BOOL)setNative:(NSString *)key value:(NSString *)value error:(NSError **)error {
  return [self set:key service:NativeService() value:value error:error];
}

+ (BOOL)set:(NSString *)key service:(NSString *)service value:(NSString *)value error:(NSError **)error {
  [gate lock];
  BOOL ok = [self setUnlocked:key service:service value:value error:error];
  [gate unlock];
  return ok;
}

+ (BOOL)setUnlocked:(NSString *)key service:(NSString *)service value:(NSString *)value error:(NSError **)error {
  if (sessionOnly) {
    MemoryOf(service)[key] = value;
    return YES;
  }
  if (!Ready(error, @"Couldn’t update secure storage.")) return NO;
  if (sessionOnly) {
    MemoryOf(service)[key] = value;
    return YES;
  }
  NSData *data = [value dataUsingEncoding:NSUTF8StringEncoding];
  if (!data) {
    if (error) *error = Fail(@"Couldn’t update secure storage.");
    return NO;
  }
  NSMutableDictionary *query = Query(service, key);
  NSDictionary *attributes = @{
    (__bridge id)kSecValueData : data,
    (__bridge id)kSecAttrAccessible : (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
  };
  OSStatus status = ItemUpdate(query, attributes);
  if (status == errSecItemNotFound) {
    query[(__bridge id)kSecValueData] = data;
    query[(__bridge id)kSecAttrAccessible] = (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly;
    status = ItemAdd(query);
    if (status == errSecDuplicateItem) status = ItemUpdate(Query(service, key), attributes);
  }
  if (MissingStore(status)) {
    NoteStatus(status);
    MemoryOf(service)[key] = value;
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
  return [self remove:key service:Service() error:error];
}

+ (BOOL)removeNative:(NSString *)key error:(NSError **)error {
  return [self remove:key service:NativeService() error:error];
}

+ (BOOL)remove:(NSString *)key service:(NSString *)service error:(NSError **)error {
  [gate lock];
  BOOL ok = [self removeUnlocked:key service:service error:error];
  [gate unlock];
  return ok;
}

+ (BOOL)removeUnlocked:(NSString *)key service:(NSString *)service error:(NSError **)error {
  [MemoryOf(service) removeObjectForKey:key];
  if (sessionOnly) return YES;
  if (!Ready(error, @"Couldn’t clear secure storage entry.")) return NO;
  if (sessionOnly) return YES;
  OSStatus status = ItemDelete(Query(service, key));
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
    if (![self removeUnlocked:account service:Service() error:error]) return NO;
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
  [nativeMemory removeAllObjects];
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
  [nativeMemory removeAllObjects];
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
  return fakeItems[[FakePrefix(Service()) stringByAppendingString:key]] != nil;
}
#endif
