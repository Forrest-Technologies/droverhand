#import "DroverPush.h"

#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>
#import <UIKit/UIKit.h>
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
    NSURL *extension = [NSBundle.mainBundle.builtInPlugInsURL URLByAppendingPathComponent:@"NotificationService.appex"];
    BOOL previews = extension && [NSFileManager.defaultManager fileExistsAtPath:extension.path];
    return @{@"projectId" : projectId, @"previews" : @(previews)};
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

RCT_EXPORT_METHOD(createInstallationId:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    resolve(NSUUID.UUID.UUIDString.lowercaseString);
}

// The system prompt is one-shot. Resume this explicit opt-in only after the app becomes active again.
RCT_EXPORT_METHOD(openNotificationSettings:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    dispatch_async(dispatch_get_main_queue(), ^{
        NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
        __block id observer;
        void (^finish)(BOOL) = ^(BOOL success) {
            if (observer == nil) return;
            [center removeObserver:observer];
            observer = nil;
            if (success) resolve(nil);
            else reject(@"PUSH_SETTINGS", @"Could not confirm notification settings.", nil);
        };
        observer = [center addObserverForName:UIApplicationDidBecomeActiveNotification
                                       object:nil
                                        queue:NSOperationQueue.mainQueue
                                   usingBlock:^(NSNotification *note) {
                                       (void)note;
                                       finish(YES);
                                   }];
        NSURL *settings = [NSURL URLWithString:UIApplicationOpenNotificationSettingsURLString];
        [UIApplication.sharedApplication openURL:settings options:@{} completionHandler:^(BOOL opened) {
            if (opened || observer == nil) return;
            NSURL *appSettings = [NSURL URLWithString:UIApplicationOpenSettingsURLString];
            [UIApplication.sharedApplication openURL:appSettings options:@{} completionHandler:^(BOOL fallback) {
                if (!fallback) finish(NO);
            }];
        }];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 120 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
            finish(NO);
        });
    });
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
