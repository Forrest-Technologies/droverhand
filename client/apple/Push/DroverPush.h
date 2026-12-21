#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSString *const DroverPushErrorDomain;
FOUNDATION_EXPORT NSString *const DroverPushUnavailableMessage;
FOUNDATION_EXPORT NSString *const DroverPushPermissionNeededMessage;
FOUNDATION_EXPORT NSString *const DroverPushDeniedMessage;
FOUNDATION_EXPORT NSString *const DroverPushRegisterFailedMessage;

/// Lowercase hex of an APNs device token. Empty data returns an empty string.
NSString *DroverPushHexToken(NSData *_Nullable token);

/// Maps `UNAuthorizationStatus` to undetermined, denied, granted, or unavailable.
NSString *DroverPushPermissionName(NSInteger status);

/// Reads `aps-environment` from a CMS provisioning profile blob.
NSString *_Nullable DroverPushApsEnvironmentFromProfile(NSData *_Nullable profile);

/// Reads `aps-environment` from an entitlements dictionary.
NSString *_Nullable DroverPushApsEnvironmentFromEntitlements(NSDictionary *_Nullable entitlements);

/// Distribution can remove the provisioning profile after signing.
NSString *_Nullable DroverPushIOSEnvironment(NSData *_Nullable profile, NSDictionary *_Nullable entitlements,
                                              NSDictionary *_Nullable releaseInfo);

/// UUID project identifiers only. Empty or malformed values are unconfigured.
BOOL DroverPushProjectIdValid(NSString *_Nullable projectId);

/// Copies only a notification data dictionary. URLs and other targets are dropped.
NSDictionary *DroverPushWakeData(NSDictionary *_Nullable userInfo);

/// Process-wide Apple push registration. Status never prompts.
@interface DroverPushCenter : NSObject
+ (instancetype)shared;
- (NSDictionary *)status;
- (void)requestPermission:(void (^)(NSDictionary *_Nullable result, NSError *_Nullable error))done;
- (void)registerRemote:(void (^)(NSDictionary *_Nullable result, NSError *_Nullable error))done;
- (void)didRegister:(NSData *)token;
- (void)didFail:(NSError *)error;
- (void)didReceiveWake:(NSDictionary *_Nullable)userInfo;
- (NSDictionary *)pendingWake;
- (void)clearPendingWake;
@property(nonatomic, copy, nullable) void (^onWake)(NSDictionary *data);
@property(nonatomic, copy, nullable) void (^onRotate)(void);
@end

void DroverPushDidRegister(NSData *token);
void DroverPushDidFail(NSError *error);
void DroverPushDidReceive(NSDictionary *_Nullable userInfo);
void DroverPushInstallNotificationDelegate(void);

NS_ASSUME_NONNULL_END
