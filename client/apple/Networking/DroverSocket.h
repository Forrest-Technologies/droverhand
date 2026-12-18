#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSString *const DroverSocketErrorDomain;
FOUNDATION_EXPORT NSString *const DroverSocketOpenFailedMessage;
FOUNDATION_EXPORT NSString *const DroverSocketReadFailedMessage;
FOUNDATION_EXPORT NSString *const DroverSocketSendFailedMessage;
FOUNDATION_EXPORT NSString *const DroverSocketCancelledMessage;
FOUNDATION_EXPORT NSString *const DroverSocketConnectFailedMessage;
/// Matches the voice contract: an inbound frame larger than this ends the call.
FOUNDATION_EXPORT const NSUInteger DroverSocketMaxFrameBytes;

/// One received WebSocket message. `text` is set for a text frame; otherwise `data` holds binary.
@interface DroverSocketMessage : NSObject
@property(nonatomic, readonly) BOOL text;
@property(nonatomic, readonly, nullable) NSString *string;
@property(nonatomic, readonly, nullable) NSData *data;
@end

/// URLSession WebSocket with no cookie jar, no redirects, no Origin header, and bounded frames.
@interface DroverSocketSessions : NSObject
- (instancetype)init;
- (BOOL)open:(NSString *)socketId
         url:(NSString *)url
     headers:(NSDictionary<NSString *, NSString *> *)headers
       error:(NSError *_Nullable *_Nullable)error;
- (BOOL)send:(NSString *)socketId text:(nullable NSString *)text data:(nullable NSData *)data error:(NSError *_Nullable *_Nullable)error;
/// Returns the next message, or nil with a nil error when the socket has closed.
- (nullable DroverSocketMessage *)receive:(NSString *)socketId error:(NSError *_Nullable *_Nullable)error;
- (void)close:(NSString *)socketId;
- (void)closeAll;
@end

NS_ASSUME_NONNULL_END
