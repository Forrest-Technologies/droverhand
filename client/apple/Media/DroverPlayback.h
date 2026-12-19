#pragma once

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// Queues 16-bit little-endian mono PCM at 24 kHz and renders float samples.
/// `playedMs` counts samples that have left the loudspeaker, delayed by the
/// output route's presentation latency. Silence never advances the clock.
@interface DroverPlayback : NSObject

@property (nonatomic, readonly) NSInteger playedMs;
@property (nonatomic, readonly) BOOL playing;

- (void)setLatencySeconds:(NSTimeInterval)seconds;
- (void)enqueuePcm:(NSData *)pcm;
- (BOOL)render:(float *)destination frames:(NSUInteger)frames;
- (void)flush;

@end

NS_ASSUME_NONNULL_END
