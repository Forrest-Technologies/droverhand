#pragma once

#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSNotificationName const DroverAvatarDidChangeNotification;

enum {
    DroverAvatarMaxLongEdge = 1280,
    DroverAvatarMaxPixels = 1280 * 720,
};

typedef NS_ENUM(NSInteger, DroverAvatarFace) {
    DroverAvatarFaceStill = 0,
    DroverAvatarFaceLive = 1,
    DroverAvatarFaceStalled = 2,
};

/// Decodes JPEG avatar pictures with ImageIO and keeps the latest displayable frame.
@interface DroverAvatarStore : NSObject

@property (class, nonatomic, readonly) DroverAvatarStore *shared;
@property (nonatomic, readonly) DroverAvatarFace face;
@property (nonatomic, readonly, nullable) CGImageRef image;
@property (nonatomic, readonly) NSInteger width;
@property (nonatomic, readonly) NSInteger height;
@property (nonatomic, readonly) NSInteger generation;
@property (nonatomic, readonly, nullable) NSNumber *answer;
@property (nonatomic, readonly, nullable) NSNumber *audioMs;

+ (nullable CGImageRef)copyImageFromJpeg:(NSData *)jpeg
                                   width:(NSInteger *_Nullable)width
                                  height:(NSInteger *_Nullable)height CF_RETURNS_RETAINED;
- (BOOL)showLiveJpeg:(NSData *)jpeg answer:(NSNumber *_Nullable)answer audioMs:(NSNumber *_Nullable)audioMs;
- (void)showStill;
- (void)showStalled;

@end

NS_ASSUME_NONNULL_END
