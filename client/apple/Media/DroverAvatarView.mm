#import "DroverAvatar.h"

#import <React/RCTViewManager.h>
#import <UIKit/UIKit.h>

@interface DroverAvatarSurface : UIImageView
@end

@implementation DroverAvatarSurface

- (instancetype)initWithFrame:(CGRect)frame {
    self = [super initWithFrame:frame];
    if (!self) return nil;
    self.contentMode = UIViewContentModeScaleAspectFit;
    self.clipsToBounds = YES;
    self.isAccessibilityElement = YES;
    self.accessibilityTraits = UIAccessibilityTraitImage;
    self.accessibilityLabel = @"Live avatar";
    [[NSNotificationCenter defaultCenter] addObserver:self
                                             selector:@selector(avatarChanged:)
                                                 name:DroverAvatarDidChangeNotification
                                               object:nil];
    [self applyStore];
    return self;
}

- (void)dealloc {
    [[NSNotificationCenter defaultCenter] removeObserver:self];
}

- (void)avatarChanged:(NSNotification *)note {
    (void)note;
    [self applyStore];
}

- (void)applyStore {
    DroverAvatarStore *store = DroverAvatarStore.shared;
    CGImageRef image = store.image;
    if (store.face == DroverAvatarFaceLive && image) {
        self.image = [UIImage imageWithCGImage:image];
        self.hidden = NO;
        self.accessibilityLabel = @"Live avatar";
    } else {
        self.image = nil;
        self.hidden = YES;
        self.accessibilityLabel = store.face == DroverAvatarFaceStalled ? @"Live avatar stalled" : @"Live avatar";
    }
}

@end

@interface DroverAvatarView : RCTViewManager
@end

@implementation DroverAvatarView

RCT_EXPORT_MODULE(DroverAvatarView)

+ (BOOL)requiresMainQueueSetup {
    return YES;
}

- (UIView *)view {
    return [DroverAvatarSurface new];
}

@end
