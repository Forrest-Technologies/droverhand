#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSString *const DroverUpgradeProductionIdentity;
FOUNDATION_EXPORT NSString *const DroverUpgradeShippedIdentity;
FOUNDATION_EXPORT NSString *const DroverUpgradeOriginKey;
FOUNDATION_EXPORT NSString *const DroverUpgradeLegacyPointerKey;
FOUNDATION_EXPORT NSString *const DroverUpgradeRefreshPrefix;
FOUNDATION_EXPORT NSString *const DroverUpgradeMacDesktopKeychainService;

@protocol DroverUpgradeStore <NSObject>
- (NSString *)identity;
- (BOOL)legacyUpgradeAllowed;
- (BOOL)secureStoreAvailable;
- (nullable NSString *)secureValueForKey:(NSString *)key unavailable:(BOOL *)unavailable;
- (BOOL)setSecureValue:(NSString *)value forKey:(NSString *)key;
- (nullable NSString *)legacyPointer;
- (void)clearLegacyPointer;
@end

@interface DroverUpgradeSession : NSObject
+ (nullable NSString *)originAfterReading:(nullable NSString *)modernOrigin store:(id<DroverUpgradeStore>)store;
+ (void)noteSecureWrite:(NSString *)key store:(id<DroverUpgradeStore>)store;
+ (void)noteSecureRemove:(NSString *)key store:(id<DroverUpgradeStore>)store;
+ (void)noteSecureClearPrefix:(NSString *)prefix store:(id<DroverUpgradeStore>)store;
+ (nullable NSString *)restoredOrigin:(nullable NSString *)modernOrigin;
+ (void)noteModernWrite:(NSString *)key;
+ (void)noteModernRemove:(NSString *)key;
+ (void)noteModernClearPrefix:(NSString *)prefix;
@end

NS_ASSUME_NONNULL_END
