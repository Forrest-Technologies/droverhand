#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// Desktop control in the Mac app: one running helper from client/desktop.
///
/// The helper is a child of this app on purpose. macOS then asks for screen recording and keyboard
/// access in the name of DroverHand. It ends when its input closes, so sharing stops however this
/// app ends.
@interface DroverDesktopHelper : NSObject
/// Starts the program. Nil when it cannot start.
/// The receiver gets each line, and at last an empty line, or "busy" when another program already
/// controls this Mac. It runs on a background queue.
- (nullable instancetype)initWithProgram:(NSURL *)program
                                 version:(NSString *)version
                                receiver:(void (^)(NSString *line))receive;
/// False when the helper has ended.
- (BOOL)send:(NSString *)line;
/// Stops sharing. A helper that does not end by itself is ended after a few seconds.
- (void)end;
@end

NS_ASSUME_NONNULL_END
