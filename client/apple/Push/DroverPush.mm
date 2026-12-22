#import "DroverPush.h"
#import "RunStatus/DroverRunStatusNotice.h"

#import <TargetConditionals.h>
#if TARGET_OS_MACCATALYST
#import <Security/SecTask.h>
#endif
#import <UserNotifications/UserNotifications.h>
#import <mach-o/dyld.h>
#import <mach-o/getsect.h>
#import <mach-o/loader.h>
#if TARGET_OS_IPHONE
#import <UIKit/UIKit.h>
#endif

NSString *const DroverPushErrorDomain = @"DroverPush";
NSString *const DroverPushUnavailableMessage = @"Push is not available on this development host.";
NSString *const DroverPushPermissionNeededMessage = @"Allow notifications before registering this device.";
NSString *const DroverPushDeniedMessage = @"Notifications are off for DroverHand.";
NSString *const DroverPushRegisterFailedMessage = @"This device could not register for notifications.";

static NSError *DroverPushError(NSInteger code, NSString *message) {
    return [NSError errorWithDomain:DroverPushErrorDomain code:code userInfo:@{NSLocalizedDescriptionKey : message}];
}

NSString *DroverPushHexToken(NSData *token) {
    if (token.length == 0) {
        return @"";
    }
    const unsigned char *bytes = (const unsigned char *)token.bytes;
    NSMutableString *hex = [NSMutableString stringWithCapacity:token.length * 2];
    for (NSUInteger i = 0; i < token.length; i++) {
        [hex appendFormat:@"%02x", bytes[i]];
    }
    return hex;
}

NSString *DroverPushPermissionName(NSInteger status) {
    switch (status) {
        case UNAuthorizationStatusNotDetermined:
            return @"undetermined";
        case UNAuthorizationStatusDenied:
            return @"denied";
        case UNAuthorizationStatusAuthorized:
        case UNAuthorizationStatusProvisional:
#if TARGET_OS_IPHONE
        case UNAuthorizationStatusEphemeral:
#endif
            return @"granted";
        default:
            return @"unavailable";
    }
}

NSString *DroverPushApsEnvironmentFromEntitlements(NSDictionary *entitlements) {
    id value = entitlements[@"aps-environment"];
    if (![value isKindOfClass:[NSString class]]) {
        return nil;
    }
    NSString *environment = [(NSString *)value lowercaseString];
    if ([environment isEqualToString:@"development"] || [environment isEqualToString:@"production"]) {
        return environment;
    }
    return nil;
}

NSString *DroverPushApsEnvironmentFromProfile(NSData *profile) {
    if (profile.length == 0) {
        return nil;
    }
    NSString *text = [[NSString alloc] initWithData:profile encoding:NSISOLatin1StringEncoding];
    NSRange start = [text rangeOfString:@"<?xml"];
    NSRange end = [text rangeOfString:@"</plist>"];
    if (start.location == NSNotFound || end.location == NSNotFound || end.location < start.location) {
        return nil;
    }
    NSRange xmlRange = NSMakeRange(start.location, NSMaxRange(end) - start.location);
    NSData *xml = [[text substringWithRange:xmlRange] dataUsingEncoding:NSISOLatin1StringEncoding];
    id plist = [NSPropertyListSerialization propertyListWithData:xml options:0 format:NULL error:NULL];
    if (![plist isKindOfClass:[NSDictionary class]]) {
        return nil;
    }
    return DroverPushApsEnvironmentFromEntitlements(plist[@"Entitlements"]);
}

BOOL DroverPushProjectIdValid(NSString *projectId) {
    if (projectId.length != 36) {
        return NO;
    }
    static NSRegularExpression *pattern;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        pattern = [NSRegularExpression regularExpressionWithPattern:@"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
                                                           options:0
                                                             error:NULL];
    });
    return [pattern numberOfMatchesInString:projectId options:0 range:NSMakeRange(0, projectId.length)] == 1;
}

NSString *DroverPushIOSEnvironment(NSData *_Nullable profile, NSDictionary *_Nullable entitlements,
                                              NSDictionary *_Nullable releaseInfo) {
    if (profile || entitlements) {
        return DroverPushApsEnvironmentFromProfile(profile) ?: DroverPushApsEnvironmentFromEntitlements(entitlements);
    }
    // Release packaging pairs this UUID with production APNs. The signing
    // job verifies both. APNs still has to issue a real device token.
    id project = releaseInfo[@"DroverExpoProjectId"];
    if (![releaseInfo[@"CFBundleIdentifier"] isEqual:@"ai.droverhand.client"] ||
        ![project isKindOfClass:[NSString class]] || !DroverPushProjectIdValid(project)) {
        return nil;
    }
    return @"production";
}

NSDictionary *DroverPushWakeData(NSDictionary *userInfo) {
    if (![userInfo isKindOfClass:[NSDictionary class]]) {
        return @{};
    }
    id data = userInfo[@"data"];
    NSDictionary *payload = [data isKindOfClass:[NSDictionary class]] ? data : userInfo;
    id kind = payload[@"kind"];
    if (![kind isKindOfClass:[NSString class]] || [(NSString *)kind length] == 0) {
        return @{};
    }
    return @{@"kind" : kind};
}

@interface DroverPushDelegate : NSObject <UNUserNotificationCenterDelegate>
@end

@implementation DroverPushDelegate
- (void)userNotificationCenter:(UNUserNotificationCenter *)center
       willPresentNotification:(UNNotification *)notification
         withCompletionHandler:(void (^)(UNNotificationPresentationOptions options))completionHandler {
    (void)center;
    if ([notification.request.identifier isEqualToString:DroverRunStatusNoticeId]) {
        completionHandler(UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionList);
        return;
    }
    completionHandler(UNNotificationPresentationOptionBanner | UNNotificationPresentationOptionSound |
                      UNNotificationPresentationOptionList);
}

- (void)userNotificationCenter:(UNUserNotificationCenter *)center
    didReceiveNotificationResponse:(UNNotificationResponse *)response
             withCompletionHandler:(void (^)(void))completionHandler {
    (void)center;
    // A run-status tap opens the app. It is not a wake and carries no route.
    if (![response.notification.request.identifier isEqualToString:DroverRunStatusNoticeId]) {
        DroverPushDidReceive(response.notification.request.content.userInfo);
    }
    completionHandler();
}
@end

#if !TARGET_OS_MACCATALYST
static NSDictionary *DroverPushExecutableEntitlements(void) {
    const struct mach_header *header = _dyld_get_image_header(0);
    if (header == NULL) {
        return nil;
    }
    unsigned long size = 0;
    const uint8_t *bytes = NULL;
    if (header->magic == MH_MAGIC_64 || header->magic == MH_CIGAM_64) {
        bytes = getsectiondata((const struct mach_header_64 *)header, "__TEXT", "__entitlements", &size);
    }
    if (bytes == NULL || size == 0) {
        return nil;
    }
    NSData *data = [NSData dataWithBytes:bytes length:size];
    id plist = [NSPropertyListSerialization propertyListWithData:data options:0 format:NULL error:NULL];
    return [plist isKindOfClass:[NSDictionary class]] ? plist : nil;
}

#endif
static NSString *DroverPushCurrentApsEnvironment(void) {
#if TARGET_OS_MACCATALYST
    // The profile authorizes capabilities the signed app may have omitted.
    // Read the actual signature so a push-disabled build never prompts.
    SecTaskRef task = SecTaskCreateFromSelf(NULL);
    if (!task) return nil;
    id value = CFBridgingRelease(SecTaskCopyValueForEntitlement(
        task, CFSTR("com.apple.developer.aps-environment"), NULL));
    CFRelease(task);
    return [value isEqual:@"production"] ? @"production" : nil;
#else
    NSString *profilePath = [NSBundle.mainBundle pathForResource:@"embedded" ofType:@"mobileprovision"];
    NSData *profile = profilePath ? ([NSData dataWithContentsOfFile:profilePath] ?: NSData.data) : nil;
    NSDictionary *releaseInfo = nil;
#if TARGET_OS_IOS && !TARGET_OS_SIMULATOR
    releaseInfo = NSBundle.mainBundle.infoDictionary;
#endif
    return DroverPushIOSEnvironment(profile, DroverPushExecutableEntitlements(), releaseInfo);
#endif
}

@implementation DroverPushCenter {
    NSString *deviceToken;
    NSError *registerError;
    NSMutableArray *waiters;
    NSDictionary *pendingWake;
    BOOL registering;
}

+ (instancetype)shared {
    static DroverPushCenter *center;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        center = [DroverPushCenter new];
    });
    return center;
}

- (instancetype)init {
    self = [super init];
    if (self) {
        waiters = [NSMutableArray new];
    }
    return self;
}

- (NSDictionary *)status {
    NSString *environment = DroverPushCurrentApsEnvironment();
    BOOL entitled = environment.length > 0;
    NSString *applicationId = NSBundle.mainBundle.bundleIdentifier ?: @"";
    NSString *deviceId = @"";
#if TARGET_OS_IPHONE
    deviceId = UIDevice.currentDevice.identifierForVendor.UUIDString.lowercaseString ?: @"";
#endif
    return @{
        @"available" : @(entitled),
        @"permission" : @"undetermined",
        @"apsEnvironment" : environment ?: @"",
        @"applicationId" : applicationId,
        @"deviceId" : deviceId,
        @"development" : @(![environment isEqualToString:@"production"]),
        @"deviceToken" : deviceToken ?: @"",
        @"reason" : entitled ? @"" : DroverPushUnavailableMessage,
    };
}

- (void)readPermission:(void (^)(NSString *permission))done {
    [[UNUserNotificationCenter currentNotificationCenter]
        getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *settings) {
            done(DroverPushPermissionName(settings.authorizationStatus));
        }];
}

- (void)requestPermission:(void (^)(NSDictionary *_Nullable, NSError *_Nullable))done {
    NSDictionary *current = [self status];
    if (![current[@"available"] boolValue]) {
        done(nil, DroverPushError(1, DroverPushUnavailableMessage));
        return;
    }
    UNAuthorizationOptions options = UNAuthorizationOptionAlert | UNAuthorizationOptionSound | UNAuthorizationOptionBadge;
    [[UNUserNotificationCenter currentNotificationCenter]
        requestAuthorizationWithOptions:options
                      completionHandler:^(BOOL granted, NSError *error) {
                          if (error != nil) {
                              done(nil, DroverPushError(2, DroverPushRegisterFailedMessage));
                              return;
                          }
                          [self readPermission:^(NSString *permission) {
                              NSMutableDictionary *result = [[self status] mutableCopy];
                              result[@"permission"] = permission;
                              result[@"granted"] = @(granted && [permission isEqualToString:@"granted"]);
                              if ([permission isEqualToString:@"granted"]) {
                                  [self startRemoteRegistration];
                              }
                              done(result, nil);
                          }];
                      }];
}

- (void)finishWaiters:(NSDictionary *_Nullable)result error:(NSError *_Nullable)error {
    NSArray *pending = [waiters copy];
    [waiters removeAllObjects];
    registering = NO;
    if (pending.count == 0) {
        return;
    }
    // React Native resolves promises on the main queue. The timeout below does not.
    dispatch_async(dispatch_get_main_queue(), ^{
        for (void (^waiter)(NSDictionary *, NSError *) in pending) {
            waiter(result, error);
        }
    });
}

- (void)startRemoteRegistration {
    @synchronized(self) {
        if (deviceToken.length > 0 || registering) {
            return;
        }
        registering = YES;
        registerError = nil;
    }
    dispatch_async(dispatch_get_main_queue(), ^{
#if TARGET_OS_IPHONE
        [[UIApplication sharedApplication] registerForRemoteNotifications];
#else
        [self didFail:DroverPushError(5, DroverPushRegisterFailedMessage)];
#endif
    });
}

- (void)registerRemote:(void (^)(NSDictionary *_Nullable, NSError *_Nullable))done {
    NSDictionary *current = [self status];
    if (![current[@"available"] boolValue]) {
        done(nil, DroverPushError(1, DroverPushUnavailableMessage));
        return;
    }
    [self readPermission:^(NSString *permission) {
        if ([permission isEqualToString:@"undetermined"]) {
            done(nil, DroverPushError(3, DroverPushPermissionNeededMessage));
            return;
        }
        if (![permission isEqualToString:@"granted"]) {
            done(nil, DroverPushError(4, DroverPushDeniedMessage));
            return;
        }
        if (self->deviceToken.length > 0) {
            NSMutableDictionary *result = [[self status] mutableCopy];
            result[@"permission"] = permission;
            result[@"deviceToken"] = self->deviceToken;
            result[@"type"] = @"ios";
            done(result, nil);
            return;
        }
        @synchronized(self) {
            [self->waiters addObject:[done copy]];
        }
        [self startRemoteRegistration];
        // Apple can take longer than a round trip to issue a device token.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(45 * NSEC_PER_SEC)), dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
            @synchronized(self) {
                if (self->waiters.count == 0) {
                    return;
                }
                if (self->deviceToken.length > 0) {
                    NSMutableDictionary *result = [[self status] mutableCopy];
                    result[@"permission"] = permission;
                    result[@"deviceToken"] = self->deviceToken;
                    result[@"type"] = @"ios";
                    [self finishWaiters:result error:nil];
                    return;
                }
                [self finishWaiters:nil error:DroverPushError(5, DroverPushRegisterFailedMessage)];
            }
        });
    }];
}

- (void)didRegister:(NSData *)token {
    NSString *hex = DroverPushHexToken(token);
    BOOL rotated = NO;
    @synchronized(self) {
        rotated = deviceToken.length > 0 && hex.length > 0 && ![deviceToken isEqualToString:hex];
        deviceToken = hex;
        registerError = nil;
        NSMutableDictionary *result = [[self status] mutableCopy];
        result[@"deviceToken"] = hex;
        result[@"type"] = @"ios";
        result[@"permission"] = @"granted";
        [self finishWaiters:hex.length > 0 ? result : nil
                      error:hex.length > 0 ? nil : DroverPushError(5, DroverPushRegisterFailedMessage)];
    }
    if (rotated && self.onRotate) {
        self.onRotate();
    }
}

- (void)didReceiveWake:(NSDictionary *)userInfo {
    NSDictionary *data = DroverPushWakeData(userInfo);
    @synchronized(self) {
        pendingWake = data;
    }
    if (self.onWake) {
        self.onWake(data);
    }
}

- (NSDictionary *)pendingWake {
    @synchronized(self) {
        return pendingWake ?: @{};
    }
}

- (void)clearPendingWake {
    @synchronized(self) {
        pendingWake = nil;
    }
}

- (void)didFail:(NSError *)error {
    (void)error;
    @synchronized(self) {
        registerError = DroverPushError(5, DroverPushRegisterFailedMessage);
        [self finishWaiters:nil error:registerError];
    }
}

@end

void DroverPushDidRegister(NSData *token) {
    [[DroverPushCenter shared] didRegister:token];
}

void DroverPushDidFail(NSError *error) {
    [[DroverPushCenter shared] didFail:error];
}

void DroverPushDidReceive(NSDictionary *userInfo) {
    [[DroverPushCenter shared] didReceiveWake:userInfo];
}

void DroverPushInstallNotificationDelegate(void) {
    static DroverPushDelegate *delegate;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        delegate = [DroverPushDelegate new];
        [UNUserNotificationCenter currentNotificationCenter].delegate = delegate;
    });
}
