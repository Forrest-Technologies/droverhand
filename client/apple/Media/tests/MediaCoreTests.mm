#import "../DroverAvatar.h"
#import "../DroverCapture.h"
#import "../DroverPlayback.h"
#import "../DroverPcm.h"

#import <AVFAudio/AVFAudio.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>

#include <cmath>
#include <cstdio>
#include <vector>

static int failures = 0;

static void expect(BOOL condition, const char *message) {
    if (condition) return;
    failures += 1;
    std::fprintf(stderr, "FAIL %s\n", message);
}

static NSData *pcmTone(NSUInteger samples, int16_t amplitude) {
    std::vector<uint8_t> bytes(samples * DroverPcmBytesPerSample);
    for (NSUInteger i = 0; i < samples; i++) {
        bytes[2 * i] = (uint8_t)(amplitude & 0xff);
        bytes[2 * i + 1] = (uint8_t)((amplitude >> 8) & 0xff);
    }
    return [NSData dataWithBytes:bytes.data() length:bytes.size()];
}

static NSData *jpegPicture(NSInteger width, NSInteger height) {
    CGColorSpaceRef space = CGColorSpaceCreateDeviceRGB();
    CGContextRef context = CGBitmapContextCreate(NULL, (size_t)width, (size_t)height, 8, 0, space,
                                                 kCGImageAlphaPremultipliedLast);
    CGColorSpaceRelease(space);
    CGContextSetRGBFillColor(context, 0.2, 0.4, 0.8, 1);
    CGContextFillRect(context, CGRectMake(0, 0, width, height));
    CGImageRef image = CGBitmapContextCreateImage(context);
    CGContextRelease(context);
    NSMutableData *data = [NSMutableData data];
    CGImageDestinationRef destination =
        CGImageDestinationCreateWithData((__bridge CFMutableDataRef)data, CFSTR("public.jpeg"), 1, NULL);
    CGImageDestinationAddImage(destination, image, NULL);
    CGImageDestinationFinalize(destination);
    CFRelease(destination);
    CGImageRelease(image);
    return data;
}

static void testPlaybackClock() {
    DroverPlayback *playback = [DroverPlayback new];
    [playback enqueuePcm:pcmTone(2400, 1200)];
    std::vector<float> block(480);
    NSInteger renders = 0;
    while (playback.playing && renders < 20) {
        [playback render:block.data() frames:block.size()];
        renders += 1;
    }
    expect(playback.playedMs == 100, "one hundred milliseconds of tone should leave the speaker");
    expect(!playback.playing, "the queue should drain");
    NSInteger beforeSilence = playback.playedMs;
    [playback render:block.data() frames:block.size()];
    expect(playback.playedMs == beforeSilence, "silence must not advance playedMs");
}

static void testLatencyAndFlush() {
    DroverPlayback *playback = [DroverPlayback new];
    [playback setLatencySeconds:0.02];
    [playback enqueuePcm:pcmTone(480, 800)];
    std::vector<float> block(480);
    [playback render:block.data() frames:block.size()];
    expect(playback.playedMs == 0, "presentation latency holds the speech clock");
    [playback enqueuePcm:pcmTone(480, 800)];
    [playback render:block.data() frames:block.size()];
    expect(playback.playedMs == 20, "the delayed samples count after the latency window");
    [playback flush];
    expect(!playback.playing, "flush drops queued bot audio");
    NSInteger heard = playback.playedMs;
    [playback render:block.data() frames:block.size()];
    expect(playback.playedMs == heard, "flush keeps audio that already left the speaker");
}

static void testJpegDecode() {
    NSData *jpeg = jpegPicture(32, 24);
    NSInteger width = 0;
    NSInteger height = 0;
    CGImageRef image = [DroverAvatarStore copyImageFromJpeg:jpeg width:&width height:&height];
    expect(image != NULL, "a JPEG picture should decode");
    expect(width == 32 && height == 24, "decoded size should match the JPEG");
    if (image) CGImageRelease(image);

    CGImageRef rejected = [DroverAvatarStore copyImageFromJpeg:[@"not-a-jpeg" dataUsingEncoding:NSUTF8StringEncoding]
                                                         width:nil
                                                        height:nil];
    expect(rejected == NULL, "non-JPEG bytes are not shown");

    DroverAvatarStore *store = [DroverAvatarStore new];
    expect([store showLiveJpeg:jpeg answer:@1 audioMs:@40], "showLive keeps a decoded picture");
    expect(store.face == DroverAvatarFaceLive, "live face after a decoded picture");
    expect(store.width == 32, "store records the decoded width");
    [store showStalled];
    expect(store.face == DroverAvatarFaceStalled, "stall clears the live picture");
    expect(store.image == NULL, "stalled face has no live image");
    [store showStill];
    expect(store.face == DroverAvatarFaceStill, "still face after the call surface asks for it");
}

static void testCaptureConvert() {
    AVAudioFormat *source = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:48000 channels:1];
    AVAudioPCMBuffer *buffer = [[AVAudioPCMBuffer alloc] initWithPCMFormat:source frameCapacity:960];
    buffer.frameLength = 960;
    float *channel = buffer.floatChannelData[0];
    for (AVAudioFrameCount i = 0; i < buffer.frameLength; i++) {
        channel[i] = 0.25f * sinf((float)i / 12.f);
    }
    DroverCapture *capture = [[DroverCapture alloc] initWithHandler:^(NSData *pcm) {
        (void)pcm;
    }];
    NSData *pcm = [capture convertBuffer:buffer];
    expect(pcm.length > 0, "capture converts a tap buffer");
    expect(pcm.length % DroverPcmBytesPerSample == 0, "converted PCM stays 16-bit aligned");
    NSUInteger samples = pcm.length / DroverPcmBytesPerSample;
    expect(samples >= 400 && samples <= 560, "48 kHz input becomes about 24 kHz samples");
    [capture stop];
}

int main(int argc, const char *argv[]) {
    (void)argc;
    (void)argv;
    @autoreleasepool {
        testPlaybackClock();
        testLatencyAndFlush();
        testJpegDecode();
        testCaptureConvert();
        if (failures == 0) {
            std::printf("MediaCoreTests passed\n");
            return 0;
        }
        std::fprintf(stderr, "%d checks failed\n", failures);
        return 1;
    }
}
