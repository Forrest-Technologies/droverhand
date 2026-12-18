#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSString *const DroverHttpErrorDomain;
FOUNDATION_EXPORT NSString *const DroverHttpOpenFailedMessage;
FOUNDATION_EXPORT NSString *const DroverHttpReadFailedMessage;
FOUNDATION_EXPORT NSString *const DroverHttpCancelledMessage;
FOUNDATION_EXPORT NSString *const DroverHttpConnectFailedMessage;
/// Hard ceiling for a request body. Attachment uploads stay inside this bound.
FOUNDATION_EXPORT const NSUInteger DroverHttpMaxBodyBytes;

/// Splits a combined Set-Cookie header without breaking Expires dates.
NSArray<NSString *> *DroverSplitSetCookieHeader(NSString *_Nullable value);
/// Decodes a standard Base64 body. Returns nil when the text is not exact Base64 or exceeds the bound.
NSData *_Nullable DroverHttpDecodeBodyBase64(NSString *_Nullable value);

@interface DroverHttpHead : NSObject
@property(nonatomic, readonly) NSInteger status;
@property(nonatomic, readonly) NSDictionary<NSString *, NSString *> *headers;
@property(nonatomic, readonly) NSArray<NSString *> *setCookies;
@end

/// URLSession streaming with no cookie jar, no redirects, bounded buffers, and cancel.
@interface DroverHttpSessions : NSObject
- (instancetype)init;
- (instancetype)initWithMaxChunkBytes:(NSUInteger)maxChunkBytes maxQueuedBytes:(NSUInteger)maxQueuedBytes;
- (nullable DroverHttpHead *)open:(NSString *)requestId
                              url:(NSString *)url
                           method:(NSString *)method
                          headers:(NSDictionary<NSString *, NSString *> *)headers
                             body:(nullable NSData *)body
                            error:(NSError *_Nullable *_Nullable)error;
/// Returns the next chunk, or nil with a nil error when the body is exhausted.
- (nullable NSData *)read:(NSString *)requestId error:(NSError *_Nullable *_Nullable)error;
- (void)cancel:(NSString *)requestId;
- (void)close;
@end

NS_ASSUME_NONNULL_END
