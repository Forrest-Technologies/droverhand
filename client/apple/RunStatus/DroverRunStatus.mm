#import <React/RCTBridgeModule.h>
#import "DroverRun-Swift.h"

@interface DroverRunStatus : NSObject <RCTBridgeModule>
@end

@implementation DroverRunStatus

RCT_EXPORT_MODULE(DroverRunStatus)

+ (BOOL)requiresMainQueueSetup { return NO; }
- (dispatch_queue_t)methodQueue { return dispatch_get_main_queue(); }

RCT_EXPORT_METHOD(show:(NSString *)runId
                  state:(NSString *)state
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    [DroverRunController.shared show:runId state:state completion:^{ resolve(nil); }];
}

RCT_EXPORT_METHOD(end:(NSString *)runId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    [DroverRunController.shared end:runId completion:^{ resolve(nil); }];
}

RCT_EXPORT_METHOD(clear:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    [DroverRunController.shared clear:^{ resolve(nil); }];
}

@end
