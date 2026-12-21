#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

FOUNDATION_EXPORT NSString *const DroverShareErrorDomain;
FOUNDATION_EXPORT NSString *const DroverShareInboxChanged;
FOUNDATION_EXPORT const NSUInteger DroverShareMaxFiles;
FOUNDATION_EXPORT const NSUInteger DroverShareMaxText;
FOUNDATION_EXPORT const unsigned long long DroverShareMaxFileBytes;
FOUNDATION_EXPORT const unsigned long long DroverShareMaxBytes;
FOUNDATION_EXPORT const NSTimeInterval DroverShareLifetime;
FOUNDATION_EXPORT const NSUInteger DroverShareChunkBytes;

/// Last path segment only. Format and control characters are removed. Empty names become "Shared file".
NSString *DroverShareSafeName(NSString *_Nullable name);

/// Development and production hosts use distinct App Groups. Unknown identifiers return nil.
NSString *_Nullable DroverShareAppGroup(NSString *_Nullable bundleId);

/// True when `name` is a single path segment that cannot escape its folder.
BOOL DroverShareHeldName(NSString *_Nullable name);

@interface DroverShareItem : NSObject
@property(nonatomic, copy) NSString *name;
@property(nonatomic, copy, nullable) NSString *contentType;
@property(nonatomic, strong) NSURL *source;
@end

/// App Group inbox. One pending share. A later publish replaces the previous payload.
@interface DroverShareInbox : NSObject
- (instancetype)initWithRoot:(NSURL *)root;
- (BOOL)publishText:(NSString *_Nullable)text
              files:(NSArray<DroverShareItem *> *)files
              error:(NSError *_Nullable *_Nullable)error;
/// Reads and removes the pending share. Returns nil when nothing is waiting.
- (nullable NSDictionary *)take:(NSError *_Nullable *_Nullable)error;
- (void)discard;
- (void)cleanExpired;
@property(nonatomic, readonly) NSURL *root;
@end

/// Unique outgoing copies. Reusing a display name never changes an earlier grant.
@interface DroverShareOutgoing : NSObject
- (instancetype)initWithRoot:(NSURL *)root;
- (BOOL)beginName:(NSString *_Nullable)name error:(NSError *_Nullable *_Nullable)error;
- (BOOL)append:(NSData *)chunk error:(NSError *_Nullable *_Nullable)error;
- (nullable NSURL *)finish:(NSError *_Nullable *_Nullable)error;
- (void)cancel;
- (void)cleanExpired;
@end

/// Copies a regular file with a byte bound. Directories, symbolic links, and oversized files fail.
BOOL DroverShareCopyFile(NSURL *source,
                         NSURL *destination,
                         unsigned long long limit,
                         unsigned long long *_Nullable written,
                         BOOL (^_Nullable cancelled)(void),
                         NSError *_Nullable *_Nullable error);

NS_ASSUME_NONNULL_END
