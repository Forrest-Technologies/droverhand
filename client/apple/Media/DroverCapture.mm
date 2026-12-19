#import "DroverCapture.h"
#import "DroverPcm.h"

@implementation DroverCapture {
    NSLock *gate;
    void (^handler)(NSData *pcm);
    AVAudioFormat *target;
    AVAudioConverter *converter;
    AVAudioPCMBuffer *converted;
    AVAudioInputNode *tapped;
    BOOL stopped;
}

- (instancetype)initWithHandler:(void (^)(NSData *pcm))next {
    self = [super init];
    if (!self) return nil;
    gate = [NSLock new];
    handler = [next copy];
    target = [[AVAudioFormat alloc] initWithCommonFormat:AVAudioPCMFormatInt16
                                              sampleRate:DroverPcmSampleRate
                                                channels:DroverPcmChannels
                                             interleaved:NO];
    stopped = NO;
    return self;
}

- (BOOL)startOnInput:(AVAudioInputNode *)input error:(NSError **)error {
    AVAudioFormat *format = [input outputFormatForBus:0];
    if (format.sampleRate <= 0 || format.channelCount == 0) {
        if (error) {
            *error = [NSError errorWithDomain:@"DroverMedia" code:2 userInfo:@{
                NSLocalizedDescriptionKey: @"This device has no microphone DroverHand can use.",
            }];
        }
        return NO;
    }
    AVAudioFrameCount frames = (AVAudioFrameCount)(format.sampleRate / 50.0);
    __weak DroverCapture *weakSelf = self;
    AVAudioNodeTapBlock tap = ^(AVAudioPCMBuffer *buffer, AVAudioTime *when) {
        (void)when;
        DroverCapture *strong = weakSelf;
        NSData *pcm = [strong convertBuffer:buffer];
        if (pcm.length > 0 && strong->handler) strong->handler(pcm);
    };
    if (@available(iOS 27.0, macOS 27.0, *)) {
        if (![input installTapOnBus:0 bufferSize:frames format:nil error:error block:tap]) {
            return NO;
        }
    } else {
        [input installTapOnBus:0 bufferSize:frames format:nil block:tap];
    }
    tapped = input;
    return YES;
}

- (NSData *)convertBuffer:(AVAudioPCMBuffer *)buffer {
    [gate lock];
    NSData *pcm = nil;
    @try {
        if (stopped || buffer.frameLength == 0) return nil;
        AVAudioFormat *format = buffer.format;
        if (!converter || ![converter.inputFormat isEqual:format]) {
            converter = [[AVAudioConverter alloc] initFromFormat:format toFormat:target];
        }
        if (!converter) return nil;
        AVAudioFrameCount capacity =
            (AVAudioFrameCount)ceil(buffer.frameLength * target.sampleRate / format.sampleRate) + 32;
        if (!converted || converted.frameCapacity < capacity) {
            converted = [[AVAudioPCMBuffer alloc] initWithPCMFormat:target frameCapacity:capacity];
        }
        converted.frameLength = 0;
        __block BOOL supplied = NO;
        NSError *convertError = nil;
        AVAudioConverterOutputStatus status = [converter convertToBuffer:converted
                                                                  error:&convertError
                                                     withInputFromBlock:^AVAudioBuffer *(AVAudioPacketCount packets,
                                                                                         AVAudioConverterInputStatus *outStatus) {
            (void)packets;
            if (supplied) {
                *outStatus = AVAudioConverterInputStatus_NoDataNow;
                return nil;
            }
            supplied = YES;
            *outStatus = AVAudioConverterInputStatus_HaveData;
            return buffer;
        }];
        if (status == AVAudioConverterOutputStatus_Error || converted.frameLength == 0) return nil;
        const int16_t *channel = converted.int16ChannelData[0];
        if (!channel) return nil;
        pcm = [NSData dataWithBytes:channel length:converted.frameLength * DroverPcmBytesPerSample];
    } @finally {
        [gate unlock];
    }
    return pcm;
}

- (void)stop {
    [tapped removeTapOnBus:0];
    tapped = nil;
    [gate lock];
    stopped = YES;
    converter = nil;
    converted = nil;
    [gate unlock];
}

@end
