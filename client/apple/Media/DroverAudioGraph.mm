#import "DroverAudioGraph.h"
#import "DroverCapture.h"
#import "DroverPlayback.h"
#import "DroverPcm.h"

#import <AVFAudio/AVFAudio.h>
#import <TargetConditionals.h>

NSString *const DroverCaptureAvailabilityOk = @"ok";
NSString *const DroverCaptureAvailabilityPermission = @"permission";
NSString *const DroverCaptureAvailabilityMissing = @"missing";
NSString *const DroverCaptureAvailabilityFailed = @"failed";

static NSError *DroverAudioError(NSInteger code, NSString *message) {
    return [NSError errorWithDomain:@"DroverMedia" code:code userInfo:@{NSLocalizedDescriptionKey: message}];
}

@implementation DroverAudioGraph {
    NSLock *gate;
    DroverPlayback *playback;
    DroverCapture *capture;
    AVAudioEngine *engine;
    AVAudioSourceNode *source;
    id interruption;
    id configuration;
    BOOL speakerOpen;
    BOOL microphoneOpen;
    BOOL sessionActive;
    BOOL interrupted;
    BOOL cancelsEcho;
}

+ (DroverAudioGraph *)shared {
    static DroverAudioGraph *graph;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        graph = [DroverAudioGraph new];
    });
    return graph;
}

- (instancetype)init {
    self = [super init];
    if (!self) return nil;
    gate = [NSLock new];
    playback = [DroverPlayback new];
    cancelsEcho = YES;
    return self;
}

- (BOOL)speakerOpen {
    [gate lock];
    BOOL value = speakerOpen;
    [gate unlock];
    return value;
}

- (BOOL)microphoneOpen {
    [gate lock];
    BOOL value = microphoneOpen;
    [gate unlock];
    return value;
}

- (BOOL)cancelsEcho {
    [gate lock];
    BOOL value = cancelsEcho;
    [gate unlock];
    return value;
}

- (NSInteger)playedMs {
    return playback.playedMs;
}

- (NSString *)captureAvailability {
    if (![self inputAvailable]) return DroverCaptureAvailabilityMissing;
    AVAudioApplicationRecordPermission permission = AVAudioApplication.sharedInstance.recordPermission;
    if (permission == AVAudioApplicationRecordPermissionDenied) return DroverCaptureAvailabilityPermission;
    if (permission == AVAudioApplicationRecordPermissionGranted) return DroverCaptureAvailabilityOk;
    return DroverCaptureAvailabilityPermission;
}

- (void)requestMicrophone:(void (^)(NSString *availability))reply {
    if (![self inputAvailable]) {
        reply(DroverCaptureAvailabilityMissing);
        return;
    }
    AVAudioApplicationRecordPermission permission = AVAudioApplication.sharedInstance.recordPermission;
    if (permission == AVAudioApplicationRecordPermissionGranted) {
        reply(DroverCaptureAvailabilityOk);
        return;
    }
    if (permission == AVAudioApplicationRecordPermissionDenied) {
        reply(DroverCaptureAvailabilityPermission);
        return;
    }
    [AVAudioApplication requestRecordPermissionWithCompletionHandler:^(BOOL granted) {
        reply(granted ? DroverCaptureAvailabilityOk : DroverCaptureAvailabilityPermission);
    }];
}

- (BOOL)openSpeaker:(NSError **)error {
    [gate lock];
    @try {
        if (speakerOpen) return YES;
        if (![self startEngineRecording:NO error:error]) return NO;
        speakerOpen = YES;
        return YES;
    } @finally {
        [gate unlock];
    }
}

- (NSString *)openMicrophone:(NSError **)error {
    [gate lock];
    @try {
        if (microphoneOpen) return DroverCaptureAvailabilityOk;
        NSString *availability = [self captureAvailability];
        if (![availability isEqualToString:DroverCaptureAvailabilityOk]) return availability;
        if (![self startEngineRecording:YES error:error]) {
            return DroverCaptureAvailabilityFailed;
        }
        microphoneOpen = YES;
        speakerOpen = YES;
        return DroverCaptureAvailabilityOk;
    } @finally {
        [gate unlock];
    }
}

- (void)enqueuePcm:(NSData *)pcm {
    if (!speakerOpen || pcm.length == 0 || pcm.length > DroverPcmMaxFrameBytes) return;
    [playback enqueuePcm:pcm];
}

- (void)flush {
    [playback flush];
}

- (void)closeMicrophone {
    [gate lock];
    @try {
        if (!microphoneOpen) return;
        [capture stop];
        capture = nil;
        microphoneOpen = NO;
        self.onCapture = nil;
        if (speakerOpen) {
            NSError *error = nil;
            [self startEngineRecording:NO error:&error];
        } else {
            [self stopEngine];
        }
    } @finally {
        [gate unlock];
    }
}

- (void)closeSpeaker {
    [gate lock];
    @try {
        [self closeSpeakerLocked];
    } @finally {
        [gate unlock];
    }
}

- (void)closeAll {
    [gate lock];
    @try {
        [capture stop];
        capture = nil;
        microphoneOpen = NO;
        self.onCapture = nil;
        [self closeSpeakerLocked];
    } @finally {
        [gate unlock];
    }
}

- (void)closeSpeakerLocked {
    speakerOpen = NO;
    [playback flush];
    if (!microphoneOpen) [self stopEngine];
}

- (BOOL)inputAvailable {
#if TARGET_OS_OSX && !TARGET_OS_MACCATALYST
    return YES;
#else
    return AVAudioSession.sharedInstance.inputAvailable;
#endif
}

- (BOOL)activateSessionRecording:(BOOL)recording error:(NSError **)error {
    AVAudioSession *session = AVAudioSession.sharedInstance;
    AVAudioSessionCategory category = recording ? AVAudioSessionCategoryPlayAndRecord : AVAudioSessionCategoryPlayback;
    AVAudioSessionMode mode = recording ? AVAudioSessionModeVoiceChat : AVAudioSessionModeDefault;
    AVAudioSessionCategoryOptions options = recording ? AVAudioSessionCategoryOptionDefaultToSpeaker : 0;
    NSError *sessionError = nil;
    if (![session setCategory:category mode:mode options:options error:&sessionError] ||
        ![session setActive:YES error:&sessionError]) {
        if (error) *error = sessionError ?: DroverAudioError(3, @"Apple could not activate the audio session.");
        return NO;
    }
    sessionActive = YES;
    return YES;
}

- (BOOL)startEngineRecording:(BOOL)recording error:(NSError **)error {
    [self stopEngineKeepingSession:YES];
    if (![self activateSessionRecording:recording error:error]) return NO;

    engine = [AVAudioEngine new];
    if (recording) {
        if (![self inputAvailable]) {
            if (error) *error = DroverAudioError(2, @"This device has no microphone DroverHand can use.");
            [self stopEngineKeepingSession:YES];
            return NO;
        }
        NSError *voiceError = nil;
        if (![engine.inputNode setVoiceProcessingEnabled:YES error:&voiceError]) {
            cancelsEcho = NO;
            if (error) *error = voiceError ?: DroverAudioError(4, @"Apple could not start echo control.");
            [self stopEngineKeepingSession:YES];
            return NO;
        }
        cancelsEcho = YES;
        __weak DroverAudioGraph *weakSelf = self;
        capture = [[DroverCapture alloc] initWithHandler:^(NSData *pcm) {
            DroverAudioGraph *strong = weakSelf;
            void (^handler)(NSData *) = strong.onCapture;
            if (handler) handler(pcm);
        }];
        if (![capture startOnInput:engine.inputNode error:error]) {
            [self stopEngineKeepingSession:YES];
            return NO;
        }
    }

    __weak DroverAudioGraph *weakSelf = self;
    AVAudioFormat *format = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:DroverPcmSampleRate channels:1];
    source = [[AVAudioSourceNode alloc] initWithFormat:format
                                           renderBlock:^OSStatus(BOOL *silence,
                                                                 const AudioTimeStamp *timestamp,
                                                                 AVAudioFrameCount frames,
                                                                 AudioBufferList *output) {
        (void)timestamp;
        DroverAudioGraph *strong = weakSelf;
        if (!strong || output->mNumberBuffers < 1 || output->mBuffers[0].mData == NULL) return -50;
        float *samples = (float *)output->mBuffers[0].mData;
        if (output->mBuffers[0].mDataByteSize < frames * sizeof(float)) return -50;
        *silence = NO;
        [strong->playback render:samples frames:frames];
        return noErr;
    }];
    [engine attachNode:source];
    NSError *connectError = nil;
    if (@available(iOS 27.0, macOS 27.0, *)) {
        if (![engine connect:source to:engine.mainMixerNode format:format error:&connectError]) {
            if (error) *error = connectError ?: DroverAudioError(5, @"Apple could not connect the speaker.");
            [self stopEngineKeepingSession:YES];
            return NO;
        }
    } else {
        [engine connect:source to:engine.mainMixerNode format:format];
    }
    [engine prepare];
    NSTimeInterval latency = MAX(source.outputPresentationLatency, AVAudioSession.sharedInstance.outputLatency);
    [playback setLatencySeconds:latency];
    NSError *startError = nil;
    if (![engine startAndReturnError:&startError]) {
        if (error) *error = startError ?: DroverAudioError(6, @"Apple could not start sound.");
        [self stopEngineKeepingSession:YES];
        return NO;
    }
    [self observeSession];
    interrupted = NO;
    return YES;
}

- (void)observeSession {
    [self stopObserving];
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    __weak DroverAudioGraph *weakSelf = self;
    interruption = [center addObserverForName:AVAudioSessionInterruptionNotification
                                       object:AVAudioSession.sharedInstance
                                        queue:nil
                                   usingBlock:^(NSNotification *note) {
        DroverAudioGraph *strong = weakSelf;
        if (!strong) return;
        AVAudioSessionInterruptionType type =
            (AVAudioSessionInterruptionType)[note.userInfo[AVAudioSessionInterruptionTypeKey] unsignedIntegerValue];
        BOOL began = type == AVAudioSessionInterruptionTypeBegan;
        BOOL canResume = NO;
        if (!began) {
            AVAudioSessionInterruptionOptions options =
                (AVAudioSessionInterruptionOptions)[note.userInfo[AVAudioSessionInterruptionOptionKey] unsignedIntegerValue];
            canResume = (options & AVAudioSessionInterruptionOptionShouldResume) != 0;
        }
        strong->interrupted = began;
        void (^handler)(BOOL, BOOL) = strong.onInterruption;
        if (handler) handler(began, canResume);
        if (!began && canResume) {
            dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
                [strong resumeAfterInterruption];
            });
        }
    }];
    configuration = [center addObserverForName:AVAudioEngineConfigurationChangeNotification
                                        object:engine
                                         queue:nil
                                    usingBlock:^(NSNotification *note) {
        (void)note;
        DroverAudioGraph *strong = weakSelf;
        if (!strong) return;
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            [strong resumeAfterInterruption];
        });
    }];
}

- (void)resumeAfterInterruption {
    [gate lock];
    @try {
        if (!speakerOpen && !microphoneOpen) return;
        if (interrupted) return;
        if (engine.running) return;
        NSError *error = nil;
        [AVAudioSession.sharedInstance setActive:YES error:&error];
        [engine startAndReturnError:&error];
    } @finally {
        [gate unlock];
    }
}

- (void)stopObserving {
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    if (interruption) {
        [center removeObserver:interruption];
        interruption = nil;
    }
    if (configuration) {
        [center removeObserver:configuration];
        configuration = nil;
    }
}

- (void)stopEngineKeepingSession:(BOOL)keepSession {
    [self stopObserving];
    [capture stop];
    capture = nil;
    [engine stop];
    engine = nil;
    source = nil;
    if (!keepSession && sessionActive) {
        [AVAudioSession.sharedInstance setActive:NO
                                     withOptions:AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation
                                           error:nil];
        sessionActive = NO;
    }
}

- (void)stopEngine {
    [self stopEngineKeepingSession:NO];
}

@end
