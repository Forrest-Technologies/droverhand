#import "DroverAvatar.h"

#import <ImageIO/ImageIO.h>

NSNotificationName const DroverAvatarDidChangeNotification = @"DroverAvatarDidChangeNotification";

static BOOL DroverJpegMagic(NSData *jpeg) {
    if (jpeg.length < 3) return NO;
    const auto *bytes = static_cast<const uint8_t *>(jpeg.bytes);
    return bytes[0] == 0xff && bytes[1] == 0xd8 && bytes[2] == 0xff;
}

@implementation DroverAvatarStore {
    NSLock *gate;
    CGImageRef image;
    DroverAvatarFace face;
    NSInteger width;
    NSInteger height;
    NSInteger generation;
    NSNumber *answer;
    NSNumber *audioMs;
}

+ (DroverAvatarStore *)shared {
    static DroverAvatarStore *store;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        store = [DroverAvatarStore new];
    });
    return store;
}

- (instancetype)init {
    self = [super init];
    if (!self) return nil;
    gate = [NSLock new];
    face = DroverAvatarFaceStill;
    return self;
}

- (void)dealloc {
    if (image) CGImageRelease(image);
}

- (DroverAvatarFace)face {
    [gate lock];
    DroverAvatarFace value = face;
    [gate unlock];
    return value;
}

- (CGImageRef)image {
    [gate lock];
    CGImageRef value = image;
    if (value) CGImageRetain(value);
    [gate unlock];
    return value ? (CGImageRef)CFAutorelease(value) : NULL;
}

- (NSInteger)width {
    [gate lock];
    NSInteger value = width;
    [gate unlock];
    return value;
}

- (NSInteger)height {
    [gate lock];
    NSInteger value = height;
    [gate unlock];
    return value;
}

- (NSInteger)generation {
    [gate lock];
    NSInteger value = generation;
    [gate unlock];
    return value;
}

- (NSNumber *)answer {
    [gate lock];
    NSNumber *value = answer;
    [gate unlock];
    return value;
}

- (NSNumber *)audioMs {
    [gate lock];
    NSNumber *value = audioMs;
    [gate unlock];
    return value;
}

+ (CGImageRef)copyImageFromJpeg:(NSData *)jpeg width:(NSInteger *)width height:(NSInteger *)height {
    if (!DroverJpegMagic(jpeg)) return NULL;
    CGImageSourceRef source = CGImageSourceCreateWithData((__bridge CFDataRef)jpeg, NULL);
    if (!source) return NULL;
    CGImageRef decoded = NULL;
    @try {
        NSDictionary *properties = CFBridgingRelease(CGImageSourceCopyPropertiesAtIndex(source, 0, NULL));
        NSInteger pixelWidth = [properties[(NSString *)kCGImagePropertyPixelWidth] integerValue];
        NSInteger pixelHeight = [properties[(NSString *)kCGImagePropertyPixelHeight] integerValue];
        if (pixelWidth <= 0 || pixelHeight <= 0) return NULL;
        NSInteger longEdge = pixelWidth > pixelHeight ? pixelWidth : pixelHeight;
        if (longEdge > DroverAvatarMaxLongEdge) return NULL;
        if (pixelWidth * pixelHeight > DroverAvatarMaxPixels) return NULL;
        NSDictionary *options = @{
            (NSString *)kCGImageSourceShouldCache: @YES,
            (NSString *)kCGImageSourceShouldAllowFloat: @NO,
        };
        decoded = CGImageSourceCreateImageAtIndex(source, 0, (__bridge CFDictionaryRef)options);
        if (!decoded) return NULL;
        if (width) *width = (NSInteger)CGImageGetWidth(decoded);
        if (height) *height = (NSInteger)CGImageGetHeight(decoded);
        return decoded;
    } @finally {
        CFRelease(source);
    }
}

- (void)publish {
    dispatch_async(dispatch_get_main_queue(), ^{
        [[NSNotificationCenter defaultCenter] postNotificationName:DroverAvatarDidChangeNotification object:self];
    });
}

- (BOOL)showLiveJpeg:(NSData *)jpeg answer:(NSNumber *)nextAnswer audioMs:(NSNumber *)nextAudioMs {
    NSInteger decodedWidth = 0;
    NSInteger decodedHeight = 0;
    CGImageRef decoded = [DroverAvatarStore copyImageFromJpeg:jpeg width:&decodedWidth height:&decodedHeight];
    if (!decoded) return NO;
    [gate lock];
    if (image) CGImageRelease(image);
    image = decoded;
    width = decodedWidth;
    height = decodedHeight;
    face = DroverAvatarFaceLive;
    answer = nextAnswer;
    audioMs = nextAudioMs;
    generation += 1;
    [gate unlock];
    [self publish];
    return YES;
}

- (void)clearLive:(DroverAvatarFace)next {
    [gate lock];
    if (image) {
        CGImageRelease(image);
        image = NULL;
    }
    width = 0;
    height = 0;
    face = next;
    answer = nil;
    audioMs = nil;
    generation += 1;
    [gate unlock];
    [self publish];
}

- (void)showStill {
    [self clearLive:DroverAvatarFaceStill];
}

- (void)showStalled {
    [self clearLive:DroverAvatarFaceStalled];
}

@end
