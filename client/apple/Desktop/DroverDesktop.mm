// Passes the lines of the desktop helper to the shared React client. Only the Mac app has this
// module and the helper. iOS builds leave the folder out.

#import "DroverDesktopHelper.h"

#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>
#import <React/RCTUtils.h>
#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <UserNotifications/UserNotifications.h>

static NSString *const DroverDesktopError = @"DroverDesktop";
static NSString *const DroverDesktopEvent = @"droverDesktop";
static NSString *const DroverDesktopUnavailable = @"Desktop control could not start. Reinstall DroverHand.";
static NSString *const DroverDesktopClosed = @"Desktop control stopped. Try again.";

@interface DroverDesktop : RCTEventEmitter <RCTBridgeModule, UIDocumentPickerDelegate>
@end

@implementation DroverDesktop {
    DroverDesktopHelper *helper;
    RCTPromiseResolveBlock picked;
    BOOL observing;
}

RCT_EXPORT_MODULE();

+ (BOOL)requiresMainQueueSetup {
    return YES;
}

- (dispatch_queue_t)methodQueue {
    return dispatch_get_main_queue();
}

- (instancetype)init {
    self = [super init];
    if (self) {
        // With its window closed, the app no longer shows that it shares, so it must not share.
        [NSNotificationCenter.defaultCenter addObserver:self
                                               selector:@selector(end)
                                                   name:UISceneDidDisconnectNotification
                                                 object:nil];
    }
    return self;
}

- (NSArray<NSString *> *)supportedEvents {
    return @[ DroverDesktopEvent ];
}

- (void)startObserving {
    observing = YES;
}

- (void)stopObserving {
    observing = NO;
}

- (void)invalidate {
    dispatch_async(dispatch_get_main_queue(), ^{ [self end]; });
    [super invalidate];
}

- (void)dealloc {
    [helper end];
}

- (void)end {
    [helper end];
}

RCT_EXPORT_METHOD(open:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    if (!helper) {
        __weak DroverDesktop *module = self;
        NSBundle *app = NSBundle.mainBundle;
        helper = [[DroverDesktopHelper alloc]
            initWithProgram:[app.resourceURL URLByAppendingPathComponent:@"Desktop/DroverHandDesktop"]
                    version:app.infoDictionary[@"CFBundleShortVersionString"]
                   receiver:^(NSString *line) {
                       dispatch_async(dispatch_get_main_queue(), ^{ [module receive:line]; });
                   }];
    }
    if (helper) return resolve(nil);
    reject(DroverDesktopError, DroverDesktopUnavailable, nil);
}

- (void)receive:(NSString *)line {
    if (line.length == 0 || [line isEqualToString:@"busy"]) helper = nil;
    if (observing) [self sendEventWithName:DroverDesktopEvent body:line];
}

RCT_EXPORT_METHOD(send:(NSString *)command
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    if ([helper send:command]) return resolve(nil);
    reject(DroverDesktopError, DroverDesktopClosed, nil);
}

RCT_EXPORT_METHOD(pickFolder:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    UIViewController *presenter = RCTPresentedViewController();
    if (picked || !presenter) {
        reject(DroverDesktopError, @"A folder choice is already open.", nil);
        return;
    }
    picked = [resolve copy];
    // The Mac app is not sandboxed, so the path stays readable for the helper.
    UIDocumentPickerViewController *picker =
        [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[ UTTypeFolder ]];
    picker.delegate = self;
    [presenter presentViewController:picker animated:YES completion:nil];
}

- (void)finishPick:(nullable NSString *)path {
    RCTPromiseResolveBlock resolve = picked;
    picked = nil;
    if (resolve) resolve(path);
}

- (void)documentPickerWasCancelled:(UIDocumentPickerViewController *)controller {
    (void)controller;
    [self finishPick:nil];
}

- (void)documentPicker:(UIDocumentPickerViewController *)controller didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls {
    (void)controller;
    [self finishPick:urls.firstObject.path];
}

RCT_EXPORT_METHOD(notify:(NSString *)title body:(NSString *)body) {
    UNMutableNotificationContent *content = [UNMutableNotificationContent new];
    content.title = title;
    content.body = body;
    content.sound = UNNotificationSound.defaultSound;
    // Without the person's permission for notices, macOS drops it. The sharing bar still asks.
    [UNUserNotificationCenter.currentNotificationCenter
        addNotificationRequest:[UNNotificationRequest requestWithIdentifier:@"drover.desktop"
                                                                    content:content
                                                                    trigger:nil]
         withCompletionHandler:nil];
}

@end
