#import "DroverPush.h"

#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>
#import <UserNotifications/UserNotifications.h>

static NSString *const DroverPushWakeEvent = @"droverPushWake";
static NSString *const DroverPushRotateEvent = @"droverPushRotated";

@interface DroverPushModule : RCTEventEmitter <RCTBridgeModule>
@end

@implementation DroverPushModule {
    BOOL observing;
}

RCT_EXPORT_MODULE(DroverPush)

+ (BOOL)requiresMainQueueSetup {
    return NO;
}

- (NSDictionary *)constantsToExport {
    NSString *projectId = [NSBundle.mainBundle objectForInfoDictionaryKey:@"DroverExpoProjectId"];
    if (![projectId isKindOfClass:[NSString class]] || !DroverPushProjectIdValid(projectId)) {
        projectId = @"";
    }
    return @{@"projectId" : projectId};
}

- (NSArray<NSString *> *)supportedEvents {
    return @[ DroverPushWakeEvent, DroverPushRotateEvent ];
}

- (void)startObserving {
    observing = YES;
    __weak DroverPushModule *weakSelf = self;
    [DroverPushCenter shared].onWake = ^(NSDictionary *data) {
        DroverPushModule *strong = weakSelf;
        if (!strong->observing) {
            return;
        }
        [strong sendEventWithName:DroverPushWakeEvent body:data ?: @{}];
    };
    [DroverPushCenter shared].onRotate = ^{
        DroverPushModule *strong = weakSelf;
        if (!strong->observing) {
            return;
        }
        [strong sendEventWithName:DroverPushRotateEvent body:@{}];
    };
}

- (void)stopObserving {
    observing = NO;
    [DroverPushCenter shared].onWake = nil;
    [DroverPushCenter shared].onRotate = nil;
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

RCT_EXPORT_METHOD(pendingWake:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    resolve([[DroverPushCenter shared] pendingWake]);
}

RCT_EXPORT_METHOD(clearPendingWake:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    [[DroverPushCenter shared] clearPendingWake];
    resolve(nil);
}

@end
