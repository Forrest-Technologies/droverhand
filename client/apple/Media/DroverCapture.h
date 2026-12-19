#pragma once

#import <AVFAudio/AVFAudio.h>
#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// Converts microphone tap buffers to 16-bit little-endian mono PCM at 24 kHz.
@interface DroverCapture : NSObject

- (instancetype)initWithHandler:(void (^)(NSData *pcm))handler;
- (BOOL)startOnInput:(AVAudioInputNode *)input error:(NSError *_Nullable *_Nullable)error;
- (nullable NSData *)convertBuffer:(AVAudioPCMBuffer *)buffer;
- (void)stop;

@end

NS_ASSUME_NONNULL_END
