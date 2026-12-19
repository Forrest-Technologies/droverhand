#import "DroverPush.h"

#import <React/RCTBridgeModule.h>
#import <UserNotifications/UserNotifications.h>

@interface DroverPushModule : NSObject <RCTBridgeModule>
@end

@implementation DroverPushModule

RCT_EXPORT_MODULE(DroverPush)

+ (BOOL)requiresMainQueueSetup {
    return NO;
}

RCT_EXPORT_METHOD(status:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    NSMutableDictionary *result = [[[DroverPushCenter shared] status] mutableCopy];
    [[UNUserNotificationCenter currentNotificationCenter]
        getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *settings) {
            result[@"permission"] = DroverPushPermissionName(settings.authorizationStatus);
            resolve(result);
        }];
}

RCT_EXPORT_METHOD(requestPermission:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    [[DroverPushCenter shared] requestPermission:^(NSDictionary *result, NSError *error) {
        if (error != nil) {
            reject(@"PUSH_UNAVAILABLE", error.localizedDescription, error);
            return;
        }
        resolve(result);
    }];
}

RCT_EXPORT_METHOD(registerRemote:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    [[DroverPushCenter shared] registerRemote:^(NSDictionary *result, NSError *error) {
        if (error != nil) {
            reject(@"PUSH_REGISTER_FAILED", error.localizedDescription, error);
            return;
        }
        resolve(result);
    }];
}

@end
