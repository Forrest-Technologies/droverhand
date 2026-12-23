#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

@interface DroverKeychain : NSObject
+ (NSDictionary *)status;
+ (nullable NSString *)get:(NSString *)key error:(NSError **)error;
+ (BOOL)set:(NSString *)key value:(NSString *)value error:(NSError **)error;
+ (BOOL)remove:(NSString *)key error:(NSError **)error;
+ (BOOL)clearPrefix:(NSString *)prefix error:(NSError **)error;

/// Items of the native code alone. The methods above, which the bridge offers to JavaScript, cannot
/// name, change or clear them.
+ (nullable NSString *)getNative:(NSString *)key error:(NSError **)error;
+ (BOOL)setNative:(NSString *)key value:(NSString *)value error:(NSError **)error;
+ (BOOL)removeNative:(NSString *)key error:(NSError **)error;
@end

NS_ASSUME_NONNULL_END
