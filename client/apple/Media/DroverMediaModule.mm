#import "DroverAudioGraph.h"
#import "DroverAvatar.h"
#import "DroverPcm.h"
#import "DroverSpeechDecode.h"

#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>
#import <TargetConditionals.h>
#import <UIKit/UIKit.h>

static NSString *const DroverMediaCaptureEvent = @"droverMediaCapture";
static NSString *const DroverMediaInterruptionEvent = @"droverMediaInterruption";
static NSString *const DroverMediaAvatarEvent = @"droverMediaAvatar";

@interface DroverMediaModule : RCTEventEmitter <RCTBridgeModule>
@end

@implementation DroverMediaModule {
    BOOL observing;
}

RCT_EXPORT_MODULE(DroverMedia)

+ (BOOL)requiresMainQueueSetup {
    return NO;
}

- (NSArray<NSString *> *)supportedEvents {
    return @[ DroverMediaCaptureEvent, DroverMediaInterruptionEvent, DroverMediaAvatarEvent ];
}

- (void)startObserving {
    observing = YES;
    __weak DroverMediaModule *weakSelf = self;
    DroverAudioGraph.shared.onInterruption = ^(BOOL began, BOOL canResume) {
        DroverMediaModule *strong = weakSelf;
        if (!strong->observing) return;
        [strong sendEventWithName:DroverMediaInterruptionEvent
                             body:@{@"began": @(began), @"canResume": @(canResume)}];
    };
    [[NSNotificationCenter defaultCenter] addObserver:self
                                             selector:@selector(avatarChanged:)
                                                 name:DroverAvatarDidChangeNotification
                                               object:nil];
}

- (void)stopObserving {
    observing = NO;
    DroverAudioGraph.shared.onInterruption = nil;
    DroverAudioGraph.shared.onCapture = nil;
    [[NSNotificationCenter defaultCenter] removeObserver:self name:DroverAvatarDidChangeNotification object:nil];
}

- (void)avatarChanged:(NSNotification *)note {
    (void)note;
    if (!observing) return;
    DroverAvatarStore *store = DroverAvatarStore.shared;
    NSString *face = @"still";
    if (store.face == DroverAvatarFaceLive) face = @"live";
    else if (store.face == DroverAvatarFaceStalled) face = @"stalled";
    [self sendEventWithName:DroverMediaAvatarEvent
                       body:@{
                           @"face": face,
                           @"width": @(store.width),
                           @"height": @(store.height),
                           @"generation": @(store.generation),
                           @"answer": store.answer ?: [NSNull null],
                           @"audioMs": store.audioMs ?: [NSNull null],
                       }];
}

- (NSDictionary *)layoutSnapshot {
    BOOL reducedMotion = UIAccessibilityIsReduceMotionEnabled();
    BOOL narrow = YES;
#if TARGET_OS_MACCATALYST
    narrow = NO;
    for (UIScene *scene in UIApplication.sharedApplication.connectedScenes) {
        if (![scene isKindOfClass:UIWindowScene.class]) continue;
        CGFloat width = ((UIWindowScene *)scene).coordinateSpace.bounds.size.width;
        if (width > 0 && width < 560) narrow = YES;
    }
#endif
    DroverAudioGraph *graph = DroverAudioGraph.shared;
    return @{
        @"availability": graph.captureAvailability,
        @"cancelsEcho": @(graph.cancelsEcho),
        @"reducedMotion": @(reducedMotion),
        @"narrow": @(narrow),
        @"playedMs": @(graph.playedMs),
        @"speakerOpen": @(graph.speakerOpen),
        @"microphoneOpen": @(graph.microphoneOpen),
    };
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(snapshot) {
    return [self layoutSnapshot];
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(playedMs) {
    return @(DroverAudioGraph.shared.playedMs);
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(enqueue:(NSString *)pcmBase64) {
    NSData *pcm = [[NSData alloc] initWithBase64EncodedString:pcmBase64 ?: @"" options:0];
    [DroverAudioGraph.shared enqueuePcm:pcm];
    return nil;
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(flush) {
    [DroverAudioGraph.shared flush];
    return nil;
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(closeSpeaker) {
    [DroverAudioGraph.shared closeSpeaker];
    return nil;
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(closeMicrophone) {
    [DroverAudioGraph.shared closeMicrophone];
    return nil;
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(showStill) {
    [DroverAvatarStore.shared showStill];
    return nil;
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(showStalled) {
    [DroverAvatarStore.shared showStalled];
    return nil;
}

RCT_EXPORT_BLOCKING_SYNCHRONOUS_METHOD(showLive:(NSString *)jpegBase64
                  answer:(NSNumber *_Nullable)answer
                 audioMs:(NSNumber *_Nullable)audioMs) {
    NSData *jpeg = [[NSData alloc] initWithBase64EncodedString:jpegBase64 ?: @"" options:0];
    BOOL shown = [DroverAvatarStore.shared showLiveJpeg:jpeg answer:answer audioMs:audioMs];
    return @(shown);
}

RCT_REMAP_METHOD(requestMicrophone,
                 requestMicrophoneWithResolver:(RCTPromiseResolveBlock)resolve
                 rejecter:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    [DroverAudioGraph.shared requestMicrophone:^(NSString *availability) {
        resolve(availability);
    }];
}

RCT_REMAP_METHOD(decodeSpeech,
                 decodeSpeech:(NSString *)audioBase64
                  contentType:(NSString *)contentType
                     resolver:(RCTPromiseResolveBlock)resolve
                     rejecter:(RCTPromiseRejectBlock)reject) {
    NSString *encoded = [audioBase64 copy] ?: @"";
    NSString *type = [contentType copy] ?: @"";
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSData *audio = [[NSData alloc] initWithBase64EncodedString:encoded options:0];
        NSData *pcm = DroverDecodeSpeech(audio, type);
        if (pcm.length == 0) {
            reject(@"speech", @"This audio could not be played.", nil);
            return;
        }
        resolve([pcm base64EncodedStringWithOptions:0]);
    });
}

RCT_REMAP_METHOD(openSpeaker,
                 openSpeakerWithResolver:(RCTPromiseResolveBlock)resolve
                 rejecter:(RCTPromiseRejectBlock)reject) {
    NSError *error = nil;
    if (![DroverAudioGraph.shared openSpeaker:&error]) {
        reject(@"speaker", error.localizedDescription ?: @"Apple could not open the speaker.", error);
        return;
    }
    resolve(nil);
}

RCT_REMAP_METHOD(openMicrophone,
                 openMicrophoneWithResolver:(RCTPromiseResolveBlock)resolve
                 rejecter:(RCTPromiseRejectBlock)reject) {
    (void)reject;
    __weak DroverMediaModule *weakSelf = self;
    DroverAudioGraph.shared.onCapture = ^(NSData *pcm) {
        DroverMediaModule *strong = weakSelf;
        if (!strong->observing || pcm.length == 0) return;
        [strong sendEventWithName:DroverMediaCaptureEvent body:[pcm base64EncodedStringWithOptions:0]];
    };
    NSError *error = nil;
    NSString *availability = [DroverAudioGraph.shared openMicrophone:&error];
    resolve(availability);
}

@end
