#import "DroverPlayback.h"
#import "DroverPcm.h"

#include <algorithm>
#include <vector>

@implementation DroverPlayback {
    NSLock *gate;
    std::vector<std::vector<float>> chunks;
    NSUInteger offset;
    int64_t played;
    NSInteger pending;
    std::vector<uint8_t> inFlight;
    NSUInteger cursor;
}

- (instancetype)init {
    self = [super init];
    if (!self) return nil;
    gate = [NSLock new];
    offset = 0;
    played = 0;
    pending = 0;
    cursor = 0;
    return self;
}

- (NSInteger)playedMs {
    return DroverPcmMilliseconds(played);
}

- (BOOL)playing {
    return pending > 0;
}

- (void)setLatencySeconds:(NSTimeInterval)seconds {
    NSTimeInterval clamped = seconds;
    if (clamped < 0) clamped = 0;
    if (clamped > 2) clamped = 2;
    NSUInteger delay = (NSUInteger)llround(clamped * DroverPcmSampleRate);
    [gate lock];
    inFlight.assign(delay, 0);
    cursor = 0;
    [gate unlock];
}

- (void)enqueuePcm:(NSData *)pcm {
    if (pcm.length < DroverPcmBytesPerSample) return;
    NSUInteger count = pcm.length / DroverPcmBytesPerSample;
    std::vector<float> samples(count);
    const auto *bytes = static_cast<const uint8_t *>(pcm.bytes);
    for (NSUInteger i = 0; i < count; i++) {
        int16_t value = (int16_t)(bytes[2 * i] | (bytes[2 * i + 1] << 8));
        samples[i] = (float)value / 32768.f;
    }
    [gate lock];
    chunks.push_back(std::move(samples));
    pending += (NSInteger)count;
    [gate unlock];
}

- (BOOL)render:(float *)destination frames:(NSUInteger)frames {
    if (!destination || frames == 0) return NO;
    std::fill(destination, destination + frames, 0.f);
    if (![gate tryLock]) return NO;
    BOOL drained = NO;
    @try {
        if (pending == 0) return NO;
        NSUInteger written = 0;
        while (written < frames && !chunks.empty()) {
            auto &chunk = chunks.front();
            NSUInteger count = std::min(chunk.size() - offset, frames - written);
            memcpy(destination + written, chunk.data() + offset, count * sizeof(float));
            written += count;
            offset += count;
            if (offset == chunk.size()) {
                chunks.erase(chunks.begin());
                offset = 0;
            }
        }
        NSInteger audible = (NSInteger)written;
        if (!inFlight.empty()) {
            audible = 0;
            for (NSUInteger i = 0; i < frames; i++) {
                audible += inFlight[cursor] ? 1 : 0;
                inFlight[cursor] = i < written ? 1 : 0;
                cursor += 1;
                if (cursor == inFlight.size()) cursor = 0;
            }
        }
        played += audible;
        pending -= audible;
        if (pending < 0) pending = 0;
        drained = pending == 0;
    } @finally {
        [gate unlock];
    }
    return drained;
}

- (void)flush {
    [gate lock];
    chunks.clear();
    offset = 0;
    pending = 0;
    std::fill(inFlight.begin(), inFlight.end(), 0);
    cursor = 0;
    [gate unlock];
}

@end
