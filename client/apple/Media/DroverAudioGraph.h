#pragma once

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSString *const DroverCaptureAvailabilityOk;
FOUNDATION_EXPORT NSString *const DroverCaptureAvailabilityPermission;
FOUNDATION_EXPORT NSString *const DroverCaptureAvailabilityMissing;
FOUNDATION_EXPORT NSString *const DroverCaptureAvailabilityFailed;

/// One Apple audio graph for a live call. Playback can start before the microphone.
/// Voice processing stays on while capturing so the speaker reference can cancel echo.
@interface DroverAudioGraph : NSObject

@property (class, nonatomic, readonly) DroverAudioGraph *shared;
@property (nonatomic, readonly) BOOL speakerOpen;
@property (nonatomic, readonly) BOOL microphoneOpen;
@property (nonatomic, readonly) BOOL cancelsEcho;
@property (nonatomic, readonly) NSInteger playedMs;
@property (nonatomic, copy, nullable) void (^onCapture)(NSData *pcm);
@property (nonatomic, copy, nullable) void (^onInterruption)(BOOL began, BOOL canResume);

- (NSString *)captureAvailability;
- (void)requestMicrophone:(void (^)(NSString *availability))reply;
- (BOOL)openSpeaker:(NSError *_Nullable *_Nullable)error;
- (NSString *)openMicrophone:(NSError *_Nullable *_Nullable)error;
- (void)enqueuePcm:(NSData *)pcm;
- (void)flush;
- (void)closeMicrophone;
- (void)closeSpeaker;
- (void)closeAll;

@end

NS_ASSUME_NONNULL_END
