#import "DroverShareStore.h"

NSString *const DroverShareErrorDomain = @"DroverShare";
NSString *const DroverShareInboxChanged = @"ai.droverhand.share.inbox";
const NSUInteger DroverShareMaxFiles = 10;
const NSUInteger DroverShareMaxText = 32768;
const unsigned long long DroverShareMaxFileBytes = 10ULL * 1024ULL * 1024ULL;
const unsigned long long DroverShareMaxBytes = 32ULL * 1024ULL * 1024ULL;
const NSTimeInterval DroverShareLifetime = 15 * 60;
const NSUInteger DroverShareChunkBytes = 64 * 1024;

static NSError *DroverShareError(NSString *message)
{
    return [NSError errorWithDomain:DroverShareErrorDomain code:1 userInfo:@{ NSLocalizedDescriptionKey : message }];
}

static BOOL DroverShareFail(NSError **error, NSString *message)
{
    if (error) *error = DroverShareError(message);
    return NO;
}

NSString *DroverShareSafeName(NSString *name)
{
    NSString *trimmed = name.lastPathComponent ?: @"";
    NSMutableString *clean = [NSMutableString string];
    NSCharacterSet *format = [NSCharacterSet controlCharacterSet];
    NSCharacterSet *invisibles = [NSCharacterSet characterSetWithCharactersInString:
        @"\u200B\u200C\u200D\u200E\u200F\u202A\u202B\u202C\u202D\u202E\u2060\u2066\u2067\u2068\u2069\uFEFF"];
    for (NSUInteger index = 0; index < trimmed.length;) {
        NSRange range = [trimmed rangeOfComposedCharacterSequenceAtIndex:index];
        NSString *piece = [trimmed substringWithRange:range];
        unichar first = [piece characterAtIndex:0];
        if (![format characterIsMember:first] && ![invisibles characterIsMember:first] && first != '/' && first != ':') {
            [clean appendString:piece];
        }
        index = NSMaxRange(range);
    }
    NSString *safe = [clean stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if (safe.length == 0 || [safe isEqualToString:@"."] || [safe isEqualToString:@".."]) return @"Shared file";
    if (safe.length > 200) safe = [safe substringToIndex:200];
    return safe;
}

NSString *DroverShareAppGroup(NSString *bundleId)
{
    if ([bundleId isEqualToString:@"ai.droverhand.client.dev"] ||
        [bundleId hasPrefix:@"ai.droverhand.client.dev."]) {
        return @"group.ai.droverhand.client.dev";
    }
    if ([bundleId isEqualToString:@"ai.droverhand.client"] ||
        [bundleId hasPrefix:@"ai.droverhand.client."]) {
        return @"group.ai.droverhand.client";
    }
    return nil;
}

BOOL DroverShareHeldName(NSString *name)
{
    if (name.length == 0 || name.length > 80) return NO;
    NSCharacterSet *allowed =
        [NSCharacterSet characterSetWithCharactersInString:@"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"];
    return [name rangeOfCharacterFromSet:allowed.invertedSet].location == NSNotFound;
}

BOOL DroverShareCopyFile(NSURL *source,
                         NSURL *destination,
                         unsigned long long limit,
                         unsigned long long *written,
                         BOOL (^cancelled)(void),
                         NSError **error)
{
    if (written) *written = 0;
    if (!source.isFileURL || !destination.isFileURL) return DroverShareFail(error, @"The file could not be read.");
    NSNumber *symlink = nil;
    [source getResourceValue:&symlink forKey:NSURLIsSymbolicLinkKey error:nil];
    if (symlink.boolValue) return DroverShareFail(error, @"The file could not be read.");
    NSNumber *directory = nil;
    [source getResourceValue:&directory forKey:NSURLIsDirectoryKey error:nil];
    if (directory.boolValue) return DroverShareFail(error, @"The file could not be read.");
    NSFileHandle *input = [NSFileHandle fileHandleForReadingFromURL:source error:error];
    if (!input) return NO;
    [[NSFileManager defaultManager] createFileAtPath:destination.path contents:nil attributes:nil];
    NSFileHandle *output = [NSFileHandle fileHandleForWritingToURL:destination error:error];
    if (!output) {
        [input closeFile];
        [[NSFileManager defaultManager] removeItemAtURL:destination error:nil];
        return NO;
    }
    unsigned long long total = 0;
    BOOL ok = YES;
    @try {
        while (YES) {
            if (cancelled && cancelled()) {
                ok = DroverShareFail(error, @"The share was cancelled.");
                break;
            }
            NSData *chunk = [input readDataOfLength:DroverShareChunkBytes];
            if (chunk.length == 0) break;
            total += chunk.length;
            if (total > limit) {
                ok = DroverShareFail(error, @"The file could not be read.");
                break;
            }
            [output writeData:chunk];
        }
    } @catch (NSException *exception) {
        (void)exception;
        ok = DroverShareFail(error, @"The file could not be read.");
    }
    [input closeFile];
    [output closeFile];
    if (!ok) {
        [[NSFileManager defaultManager] removeItemAtURL:destination error:nil];
        return NO;
    }
    if (written) *written = total;
    return YES;
}

@implementation DroverShareItem
@end

@implementation DroverShareInbox {
    NSURL *_pending;
    NSURL *_files;
    NSURL *_meta;
}

- (instancetype)initWithRoot:(NSURL *)root
{
    self = [super init];
    if (self) {
        _root = root;
        _pending = [root URLByAppendingPathComponent:@"pending" isDirectory:YES];
        _files = [_pending URLByAppendingPathComponent:@"files" isDirectory:YES];
        _meta = [_pending URLByAppendingPathComponent:@"meta.json"];
        [[NSFileManager defaultManager] createDirectoryAtURL:root withIntermediateDirectories:YES attributes:nil error:nil];
    }
    return self;
}

- (BOOL)publishText:(NSString *)text files:(NSArray<DroverShareItem *> *)files error:(NSError **)error
{
    NSString *body = text ?: @"";
    if (body.length > DroverShareMaxText) return DroverShareFail(error, @"The share could not be read.");
    if (files.count > DroverShareMaxFiles) return DroverShareFail(error, @"The share could not be read.");
    if (body.length == 0 && files.count == 0) return DroverShareFail(error, @"The share could not be read.");

    NSFileManager *manager = [NSFileManager defaultManager];
    NSURL *staging = [_root URLByAppendingPathComponent:[NSUUID UUID].UUIDString isDirectory:YES];
    NSURL *stagedFiles = [staging URLByAppendingPathComponent:@"files" isDirectory:YES];
    if (![manager createDirectoryAtURL:stagedFiles withIntermediateDirectories:YES attributes:nil error:error]) {
        return NO;
    }

    NSMutableArray *listed = [NSMutableArray array];
    unsigned long long remaining = DroverShareMaxBytes;
    for (DroverShareItem *item in files) {
        NSString *held = [NSUUID UUID].UUIDString;
        NSURL *target = [stagedFiles URLByAppendingPathComponent:held];
        unsigned long long size = 0;
        unsigned long long limit = MIN(DroverShareMaxFileBytes, remaining);
        if (!DroverShareCopyFile(item.source, target, limit, &size, nil, error)) {
            [manager removeItemAtURL:staging error:nil];
            return NO;
        }
        remaining -= size;
        NSMutableDictionary *row = [@{
            @"id" : held,
            @"name" : DroverShareSafeName(item.name),
            @"size" : @(size),
        } mutableCopy];
        if (item.contentType.length) row[@"contentType"] = item.contentType;
        [listed addObject:row];
    }

    NSDictionary *meta = @{ @"text" : body, @"files" : listed, @"created" : @([[NSDate date] timeIntervalSince1970]) };
    NSData *encoded = [NSJSONSerialization dataWithJSONObject:meta options:0 error:error];
    if (!encoded || ![encoded writeToURL:[staging URLByAppendingPathComponent:@"meta.json"] options:NSDataWritingAtomic error:error]) {
        [manager removeItemAtURL:staging error:nil];
        return NO;
    }

    [manager removeItemAtURL:_pending error:nil];
    if (![manager moveItemAtURL:staging toURL:_pending error:error]) {
        [manager removeItemAtURL:staging error:nil];
        return NO;
    }
    CFNotificationCenterPostNotification(CFNotificationCenterGetDarwinNotifyCenter(),
                                         (__bridge CFStringRef)DroverShareInboxChanged, NULL, NULL, YES);
    return YES;
}

- (NSDictionary *)take:(NSError **)error
{
    NSFileManager *manager = [NSFileManager defaultManager];
    if (![manager fileExistsAtPath:_meta.path]) return nil;
    NSData *encoded = [NSData dataWithContentsOfURL:_meta options:0 error:error];
    if (!encoded) {
        [self discard];
        return nil;
    }
    id parsed = [NSJSONSerialization JSONObjectWithData:encoded options:0 error:error];
    if (![parsed isKindOfClass:[NSDictionary class]]) {
        [self discard];
        DroverShareFail(error, @"The share could not be read.");
        return nil;
    }
    NSDictionary *meta = parsed;
    NSString *text = [meta[@"text"] isKindOfClass:[NSString class]] ? meta[@"text"] : @"";
    NSArray *files = [meta[@"files"] isKindOfClass:[NSArray class]] ? meta[@"files"] : @[];
    if (text.length > DroverShareMaxText || files.count > DroverShareMaxFiles) {
        [self discard];
        DroverShareFail(error, @"The share could not be read.");
        return nil;
    }
    NSMutableArray *held = [NSMutableArray array];
    unsigned long long total = 0;
    for (id row in files) {
        if (![row isKindOfClass:[NSDictionary class]]) {
            [self discard];
            DroverShareFail(error, @"The share could not be read.");
            return nil;
        }
        NSString *ident = row[@"id"];
        NSString *name = row[@"name"];
        if (![ident isKindOfClass:[NSString class]] || !DroverShareHeldName(ident) ||
            ![name isKindOfClass:[NSString class]]) {
            [self discard];
            DroverShareFail(error, @"The share could not be read.");
            return nil;
        }
        NSURL *path = [_files URLByAppendingPathComponent:ident];
        NSDictionary *attrs = [manager attributesOfItemAtPath:path.path error:nil];
        unsigned long long size = [attrs[NSFileSize] unsignedLongLongValue];
        if (!attrs || size > DroverShareMaxFileBytes || total + size > DroverShareMaxBytes) {
            [self discard];
            DroverShareFail(error, @"The share could not be read.");
            return nil;
        }
        total += size;
        NSMutableDictionary *file = [@{
            @"id" : ident,
            @"name" : DroverShareSafeName(name),
            @"size" : @(size),
            @"path" : path.path,
        } mutableCopy];
        if ([row[@"contentType"] isKindOfClass:[NSString class]]) file[@"contentType"] = row[@"contentType"];
        [held addObject:file];
    }
    NSDictionary *payload = @{ @"text" : text, @"files" : held, @"folder" : _pending.path };
    // The caller copies files out, then discard removes the inbox folder.
    return payload;
}

- (void)discard
{
    [[NSFileManager defaultManager] removeItemAtURL:_pending error:nil];
}

- (void)cleanExpired
{
    NSDictionary *attrs = [[NSFileManager defaultManager] attributesOfItemAtPath:_pending.path error:nil];
    NSDate *modified = attrs[NSFileModificationDate];
    if (modified && [[NSDate date] timeIntervalSinceDate:modified] >= DroverShareLifetime) {
        [self discard];
    }
    NSArray *children = [[NSFileManager defaultManager] contentsOfDirectoryAtURL:_root
                                                  includingPropertiesForKeys:@[ NSURLContentModificationDateKey ]
                                                                     options:0
                                                                       error:nil];
    for (NSURL *child in children) {
        if ([child.lastPathComponent isEqualToString:@"pending"]) continue;
        NSDate *modifiedChild = nil;
        [child getResourceValue:&modifiedChild forKey:NSURLContentModificationDateKey error:nil];
        if (modifiedChild && [[NSDate date] timeIntervalSinceDate:modifiedChild] >= DroverShareLifetime) {
            [[NSFileManager defaultManager] removeItemAtURL:child error:nil];
        }
    }
}

@end

@implementation DroverShareOutgoing {
    NSURL *_root;
    NSURL *_writing;
    unsigned long long _written;
}

- (instancetype)initWithRoot:(NSURL *)root
{
    self = [super init];
    if (self) {
        _root = root;
        [[NSFileManager defaultManager] createDirectoryAtURL:root withIntermediateDirectories:YES attributes:nil error:nil];
    }
    return self;
}

- (BOOL)beginName:(NSString *)name error:(NSError **)error
{
    [self cancel];
    NSString *safe = DroverShareSafeName(name);
    if ([safe lengthOfBytesUsingEncoding:NSUTF8StringEncoding] > 255) {
        return DroverShareFail(error, @"The file could not be shared.");
    }
    NSURL *folder = [_root URLByAppendingPathComponent:[NSUUID UUID].UUIDString isDirectory:YES];
    if (![[NSFileManager defaultManager] createDirectoryAtURL:folder withIntermediateDirectories:YES attributes:nil error:error]) {
        return NO;
    }
    _writing = [folder URLByAppendingPathComponent:safe];
    _written = 0;
    if (![[NSFileManager defaultManager] createFileAtPath:_writing.path contents:nil attributes:nil]) {
        [self cancel];
        return DroverShareFail(error, @"The file could not be shared.");
    }
    return YES;
}

- (BOOL)append:(NSData *)chunk error:(NSError **)error
{
    if (!_writing) return DroverShareFail(error, @"The file could not be shared.");
    if (chunk.length > DroverShareChunkBytes) {
        [self cancel];
        return DroverShareFail(error, @"The file could not be shared.");
    }
    if (_written + chunk.length > DroverShareMaxBytes) {
        [self cancel];
        return DroverShareFail(error, @"The file could not be shared.");
    }
    NSFileHandle *handle = [NSFileHandle fileHandleForWritingToURL:_writing error:error];
    if (!handle) {
        [self cancel];
        return NO;
    }
    @try {
        [handle seekToEndOfFile];
        [handle writeData:chunk];
    } @catch (NSException *exception) {
        (void)exception;
        [handle closeFile];
        [self cancel];
        return DroverShareFail(error, @"The file could not be shared.");
    }
    [handle closeFile];
    _written += chunk.length;
    return YES;
}

- (NSURL *)finish:(NSError **)error
{
    NSURL *file = _writing;
    _writing = nil;
    _written = 0;
    if (!file || ![[NSFileManager defaultManager] fileExistsAtPath:file.path]) {
        DroverShareFail(error, @"The file could not be shared.");
        return nil;
    }
    return file;
}

- (void)cancel
{
    if (_writing) {
        [[NSFileManager defaultManager] removeItemAtURL:_writing.URLByDeletingLastPathComponent error:nil];
    }
    _writing = nil;
    _written = 0;
}

- (void)cleanExpired
{
    NSArray *children = [[NSFileManager defaultManager] contentsOfDirectoryAtURL:_root
                                                  includingPropertiesForKeys:@[ NSURLContentModificationDateKey ]
                                                                     options:0
                                                                       error:nil];
    NSDate *now = [NSDate date];
    for (NSURL *child in children) {
        if (_writing && [child.path isEqualToString:_writing.URLByDeletingLastPathComponent.path]) continue;
        NSDate *modified = nil;
        [child getResourceValue:&modified forKey:NSURLContentModificationDateKey error:nil];
        if (modified && [now timeIntervalSinceDate:modified] >= DroverShareLifetime) {
            [[NSFileManager defaultManager] removeItemAtURL:child error:nil];
        }
    }
}

@end
