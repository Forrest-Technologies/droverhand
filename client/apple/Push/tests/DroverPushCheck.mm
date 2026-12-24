#import "DroverPush.h"
#import "RunStatus/DroverRunStatusNotice.h"

#import <Foundation/Foundation.h>
#import <UserNotifications/UserNotifications.h>

#include <stdio.h>

static int failures = 0;

static void expect(bool ok, const char *message) {
    if (!ok) {
        fprintf(stderr, "FAIL %s\n", message);
        failures++;
    }
}

int main(void) {
    @autoreleasepool {
        id<UNUserNotificationCenterDelegate> delegate = [NSClassFromString(@"DroverPushDelegate") new];
        __block NSUInteger calls = 0;
        [delegate userNotificationCenter:(UNUserNotificationCenter *)[NSObject new]
                 willPresentNotification:(UNNotification *)[NSObject new]
                   withCompletionHandler:^(UNNotificationPresentationOptions options) {
                       calls++;
                       expect(options == 0, "foreground delivery stays silent");
                   }];
        expect(calls == 1, "foreground delivery completes once");

        unsigned char bytes[] = {0x0a, 0x1b, 0xff};
        NSData *token = [NSData dataWithBytes:bytes length:sizeof(bytes)];
        expect([DroverPushHexToken(token) isEqualToString:@"0a1bff"], "hex token");
        expect(DroverPushHexToken(nil).length == 0, "empty token");
        expect(DroverPushHexToken([NSData data]).length == 0, "zero token");

        expect([DroverPushPermissionName(UNAuthorizationStatusNotDetermined) isEqualToString:@"undetermined"],
               "undetermined");
        expect([DroverPushPermissionName(UNAuthorizationStatusDenied) isEqualToString:@"denied"], "denied");
        expect([DroverPushPermissionName(UNAuthorizationStatusAuthorized) isEqualToString:@"granted"], "authorized");
        expect([DroverPushPermissionName(UNAuthorizationStatusProvisional) isEqualToString:@"granted"], "provisional");
#if TARGET_OS_IPHONE
        expect([DroverPushPermissionName(UNAuthorizationStatusEphemeral) isEqualToString:@"granted"], "ephemeral");
#endif

        expect(DroverPushProjectIdValid(@"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"), "uuid project");
        expect(!DroverPushProjectIdValid(@""), "empty project");
        expect(!DroverPushProjectIdValid(@"not-a-project"), "malformed project");
        expect(!DroverPushProjectIdValid(nil), "nil project");

        NSDictionary *wake = DroverPushWakeData(@{
            @"kind" : @"wake",
            @"url" : @"https://evil.example/phish",
            @"thread" : @"thread-1",
            @"data" : @{@"kind" : @"wake", @"url" : @"https://evil.example/phish"},
        });
        expect([wake[@"kind"] isEqualToString:@"wake"], "wake kind");
        NSDictionary *rich = DroverPushWakeData(@{@"body" : @{@"kind" : @"wake", @"reference" : @"opaque", @"thread" : @"ignored"}});
        expect([rich[@"reference"] isEqual:@"opaque"] && rich.count == 2, "only keep wake and reference");
        expect(wake[@"url"] == nil, "wake drops url");
        expect(wake[@"thread"] == nil, "wake drops thread");
        expect(DroverPushWakeData(@{@"url" : @"https://evil.example"}).count == 0, "url only is ignored");
        expect(DroverPushWakeData(@{}).count == 0, "empty run-status tap is not a wake");
        expect([DroverRunStatusNoticeId isEqualToString:@"drover.run-status"], "run-status notice id");
        [[DroverPushCenter shared] didReceiveWake:@{@"data" : @{@"kind" : @"wake", @"url" : @"https://evil.example"}}];
        NSDictionary *pending = [[DroverPushCenter shared] pendingWake];
        expect([pending[@"kind"] isEqualToString:@"wake"], "pending wake");
        expect(pending[@"url"] == nil, "pending wake drops url");
        [[DroverPushCenter shared] clearPendingWake];
        expect([[DroverPushCenter shared] pendingWake].count == 0, "cleared wake");

        NSDictionary *entitlements = @{@"aps-environment" : @"development", @"keychain-access-groups" : @[ @"ai.droverhand.client.dev" ]};
        expect([DroverPushApsEnvironmentFromEntitlements(entitlements) isEqualToString:@"development"], "aps entitlement");
        expect(DroverPushApsEnvironmentFromEntitlements(@{@"keychain-access-groups" : @[ @"ai.droverhand.client.dev" ]}) == nil,
               "keychain only");
        expect(DroverPushApsEnvironmentFromEntitlements(@{@"aps-environment" : @"staging"}) == nil, "unknown aps");

        NSString *profile = @"binary-prefix<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
                             "<plist version=\"1.0\"><dict><key>Entitlements</key><dict>"
                             "<key>aps-environment</key><string>production</string>"
                             "</dict></dict></plist>binary-suffix";
        NSData *profileData = [profile dataUsingEncoding:NSISOLatin1StringEncoding];
        expect([DroverPushApsEnvironmentFromProfile(profileData) isEqualToString:@"production"], "profile aps");
        expect(DroverPushApsEnvironmentFromProfile([@"no-plist" dataUsingEncoding:NSUTF8StringEncoding]) == nil, "bad profile");

        NSMutableDictionary *info = [@{@"CFBundleIdentifier" : @"ai.droverhand.client"} mutableCopy];
        expect(DroverPushIOSEnvironment(nil, nil, info) == nil, "no project without profile");
        info[@"DroverExpoProjectId"] = @"invalid";
        expect(DroverPushIOSEnvironment(nil, nil, info) == nil, "malformed release project");
        info[@"DroverExpoProjectId"] = NSUUID.UUID.UUIDString;
        expect([DroverPushIOSEnvironment(nil, nil, info) isEqual:@"production"], "profile-free TestFlight install");
        expect(DroverPushIOSEnvironment(NSData.data, nil, info) == nil, "unreadable profile stays off");
        expect(DroverPushIOSEnvironment(nil, @{}, info) == nil, "explicitly missing entitlement stays off");
        expect([DroverPushIOSEnvironment(nil, entitlements, info) isEqual:@"development"], "development takes precedence");
        info[@"CFBundleIdentifier"] = @"ai.droverhand.client.dev";
        expect(DroverPushIOSEnvironment(nil, nil, info) == nil, "development bundle stays off");

        NSDictionary *status = [[DroverPushCenter shared] status];
        expect([status[@"available"] boolValue] == NO, "unsigned check has no push entitlement");
        expect([status[@"permission"] isEqualToString:@"undetermined"], "status does not invent a grant");
        expect([status[@"reason"] isEqualToString:DroverPushUnavailableMessage], "unavailable reason");

        if (failures == 0) {
            printf("DroverPushCheck passed\n");
        }
        return failures == 0 ? 0 : 1;
    }
}
