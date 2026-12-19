#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

@interface DroverKeychain : NSObject
+ (NSDictionary *)status;
+ (nullable NSString *)get:(NSString *)key error:(NSError **)error;
+ (BOOL)set:(NSString *)key value:(NSString *)value error:(NSError **)error;
+ (BOOL)remove:(NSString *)key error:(NSError **)error;
+ (BOOL)clearPrefix:(NSString *)prefix error:(NSError **)error;
@end

NS_ASSUME_NONNULL_END
