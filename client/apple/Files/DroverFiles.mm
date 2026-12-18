// Apple document picker and bounded file reads for the shared React client.
// The Apple project owner adds this file to the host target. It does not speak
// HTTP, hold credentials, or register itself.

#import <React/RCTBridgeModule.h>
#import <React/RCTUtils.h>
#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <ImageIO/ImageIO.h>

static NSString *const DroverFilesError = @"DroverFiles";
static const NSUInteger DroverFilesChunk = 64 * 1024;

@interface DroverFiles : NSObject <RCTBridgeModule, UIDocumentPickerDelegate>
@end

@implementation DroverFiles {
    NSMutableDictionary<NSString *, NSURL *> *held;
    RCTPromiseResolveBlock pendingResolve;
    RCTPromiseRejectBlock pendingReject;
}

RCT_EXPORT_MODULE();

+ (BOOL)requiresMainQueueSetup
{
    return YES;
}

- (instancetype)init
{
    self = [super init];
    if (self) {
        held = [NSMutableDictionary new];
    }
    return self;
}

- (dispatch_queue_t)methodQueue
{
    return dispatch_get_main_queue();
}

RCT_EXPORT_METHOD(pick:(RCTPromiseResolveBlock)resolve reject:(RCTPromiseRejectBlock)reject)
{
    if (pendingResolve) {
        reject(DroverFilesError, @"A file choice is already open.", nil);
        return;
    }
    UIViewController *presenter = RCTPresentedViewController();
    if (!presenter) {
        reject(DroverFilesError, @"The file picker is unavailable on this device.", nil);
        return;
    }
    pendingResolve = [resolve copy];
    pendingReject = [reject copy];
    UIDocumentPickerViewController *picker =
        [[UIDocumentPickerViewController alloc] initForOpeningContentTypes:@[ UTTypeItem ] asCopy:YES];
    picker.delegate = self;
    picker.allowsMultipleSelection = NO;
    [presenter presentViewController:picker animated:YES completion:nil];
}

RCT_EXPORT_METHOD(read:(NSString *)localId
                  offset:(nonnull NSNumber *)offset
                  length:(nonnull NSNumber *)length
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    NSURL *url = held[localId];
    if (!url) {
        reject(DroverFilesError, @"The file is no longer available.", nil);
        return;
    }
    NSInteger start = offset.integerValue;
    NSInteger want = length.integerValue;
    if (start < 0 || want <= 0 || want > (NSInteger)DroverFilesChunk) {
        reject(DroverFilesError, @"The file could not be read.", nil);
        return;
    }
    NSError *error = nil;
    NSFileHandle *handle = [NSFileHandle fileHandleForReadingFromURL:url error:&error];
    if (!handle) {
        reject(DroverFilesError, @"The file could not be read.", error);
        return;
    }
    @try {
        [handle seekToFileOffset:(unsigned long long)start];
        NSData *data = [handle readDataOfLength:(NSUInteger)want];
        resolve([data base64EncodedStringWithOptions:0]);
    } @catch (NSException *exception) {
        reject(DroverFilesError, @"The file could not be read.", nil);
    } @finally {
        [handle closeFile];
    }
}

RCT_EXPORT_METHOD(release:(NSString *)localId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    NSURL *url = held[localId];
    [held removeObjectForKey:localId];
    if (url.isFileURL) {
        [[NSFileManager defaultManager] removeItemAtURL:url error:nil];
    }
    resolve(nil);
}

RCT_EXPORT_METHOD(save:(NSString *)name
                  bytesBase64:(NSString *)bytesBase64
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    NSString *safe = [self safeName:name];
    NSData *data = [[NSData alloc] initWithBase64EncodedString:bytesBase64 options:0];
    if (!data) {
        reject(DroverFilesError, @"The file could not be saved.", nil);
        return;
    }
    NSURL *folder = [self stagingFolder];
    NSURL *target = [folder URLByAppendingPathComponent:safe];
    NSError *error = nil;
    if (![data writeToURL:target options:NSDataWritingAtomic error:&error]) {
        reject(DroverFilesError, @"The file could not be saved.", error);
        return;
    }
    resolve(target.path);
}

- (void)documentPickerWasCancelled:(UIDocumentPickerViewController *)controller
{
    [self finishPick:nil];
}

- (void)documentPicker:(UIDocumentPickerViewController *)controller didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls
{
    NSURL *source = urls.firstObject;
    if (!source) {
        [self finishPick:nil];
        return;
    }
    BOOL accessed = [source startAccessingSecurityScopedResource];
    NSError *error = nil;
    NSDictionary *attrs = [[NSFileManager defaultManager] attributesOfItemAtPath:source.path error:&error];
    NSNumber *size = attrs[NSFileSize] ?: @0;
    NSString *name = source.lastPathComponent.length ? source.lastPathComponent : @"file";
    NSString *localId = [NSUUID UUID].UUIDString;
    NSURL *staged = [[self stagingFolder] URLByAppendingPathComponent:localId];
    BOOL copied = [[NSFileManager defaultManager] copyItemAtURL:source toURL:staged error:&error];
    if (accessed) [source stopAccessingSecurityScopedResource];
    if (!copied) {
        [self failPick:@"The file could not be read."];
        return;
    }
    held[localId] = staged;
    NSMutableDictionary *result = [@{
        @"localId" : localId,
        @"name" : name,
        @"size" : size,
    } mutableCopy];
    NSString *type = [self contentType:name];
    if (type) result[@"contentType"] = type;
    CGSize pixels = [self pixelSize:staged];
    if (pixels.width > 0 && pixels.height > 0) {
        result[@"width"] = @(pixels.width);
        result[@"height"] = @(pixels.height);
    }
    [self finishPick:result];
}

- (void)finishPick:(id)value
{
    RCTPromiseResolveBlock resolve = pendingResolve;
    pendingResolve = nil;
    pendingReject = nil;
    if (resolve) resolve(value);
}

- (void)failPick:(NSString *)message
{
    RCTPromiseRejectBlock reject = pendingReject;
    pendingResolve = nil;
    pendingReject = nil;
    if (reject) reject(DroverFilesError, message, nil);
}

- (NSURL *)stagingFolder
{
    NSURL *folder = [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:@"drover-files"];
    [[NSFileManager defaultManager] createDirectoryAtURL:folder withIntermediateDirectories:YES attributes:nil error:nil];
    return folder;
}

- (NSString *)safeName:(NSString *)name
{
    NSString *trimmed = [name lastPathComponent];
    if (trimmed.length == 0) return @"download";
    return trimmed;
}

- (NSString *)contentType:(NSString *)name
{
    UTType *type = [UTType typeWithFilenameExtension:name.pathExtension];
    return type.preferredMIMEType;
}

- (CGSize)pixelSize:(NSURL *)url
{
    CGImageSourceRef source = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
    if (!source) return CGSizeZero;
    NSDictionary *props = (__bridge_transfer NSDictionary *)CGImageSourceCopyPropertiesAtIndex(source, 0, NULL);
    CFRelease(source);
    NSNumber *width = props[(NSString *)kCGImagePropertyPixelWidth];
    NSNumber *height = props[(NSString *)kCGImagePropertyPixelHeight];
    if (!width || !height) return CGSizeZero;
    return CGSizeMake(width.doubleValue, height.doubleValue);
}

@end
