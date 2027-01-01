// Apple document picker and bounded file reads for the shared React client.
// The host compiles this module alongside the networking and media modules.

#import <React/RCTBridgeModule.h>
#import <React/RCTUtils.h>
#import <React/RCTEventEmitter.h>
#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import <ImageIO/ImageIO.h>

static NSString *const DroverFilesError = @"DroverFiles";
static const NSUInteger DroverFilesChunk = 64 * 1024;

extern "C" UITextView *DroverComposerField(UIView *root, BOOL focused);

@interface DroverFiles : RCTEventEmitter <UIDocumentPickerDelegate, UITextPasteDelegate>
@end

@implementation DroverFiles {
    NSMutableDictionary<NSString *, NSURL *> *held;
    NSNumber *pasteSession;
    __weak id<UITextPasteDelegate> priorDelegate;
    UIPasteConfiguration *priorConfiguration;
    BOOL priorEditingAttributes;
    NSUInteger pasteTicket;
    NSItemProvider *pasteProvider;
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
        [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(editing:)
            name:UITextViewTextDidBeginEditingNotification object:nil];
        [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(endedEditing:)
            name:UITextViewTextDidEndEditingNotification object:nil];
    }
    return self;
}

- (dispatch_queue_t)methodQueue
{
    return dispatch_get_main_queue();
}

- (NSArray<NSString *> *)supportedEvents
{
    return @[ @"composerPaste" ];
}

RCT_EXPORT_METHOD(setPasteSession:(nonnull NSNumber *)session)
{
    pasteSession = session;
    pasteProvider = nil;
}

- (void)editing:(NSNotification *)notification
{
    UITextView *field = notification.object;
    if (!DroverComposerField(field, NO) || field.pasteDelegate == self) return;
    priorDelegate = field.pasteDelegate;
    priorConfiguration = field.pasteConfiguration;
    priorEditingAttributes = field.allowsEditingTextAttributes;
    // Keyboard suggestions target the text view directly, bypassing the window's Paste action.
    // Accept image content here and consume it in the delegate before it enters the text.
    field.allowsEditingTextAttributes = YES;
    UIPasteConfiguration *configuration = [[UIPasteConfiguration alloc] initWithTypeIdentifiersForAcceptingClass:NSString.class];
    [configuration addAcceptableTypeIdentifiers:@[ UTTypeImage.identifier ]];
    field.pasteConfiguration = configuration;
    field.pasteDelegate = self;
    [field reloadInputViews];
}

- (void)endedEditing:(NSNotification *)notification
{
    UITextView *field = notification.object;
    // React Native may recycle this view for a plain text field.
    if (field.pasteDelegate != self) return;
    field.pasteDelegate = priorDelegate;
    field.allowsEditingTextAttributes = priorEditingAttributes;
    field.pasteConfiguration = priorConfiguration;
    priorConfiguration = nil;
}

- (void)textPasteConfigurationSupporting:(id<UITextPasteConfigurationSupporting>)target
                      transformPasteItem:(id<UITextPasteItem>)item
{
    NSItemProvider *provider = item.itemProvider;
    if (![provider hasItemConformingToTypeIdentifier:UTTypeImage.identifier]) {
        [item setDefaultResult];
        return;
    }
    [item setNoResult];
    if (!pasteSession.integerValue || !DroverComposerField((UITextView *)target, YES)) return;
    if (pasteProvider) {
        [self sendEventWithName:@"composerPaste" body:@{ @"session": pasteSession,
            @"problem": @"Paste one image at a time." }];
        return;
    }
    // Keep only the provider until the active composer accepts the transfer.
    pasteProvider = provider;
    NSUInteger ticket = ++pasteTicket;
    [self sendEventWithName:@"composerPaste" body:@{ @"session": pasteSession, @"ticket": @(ticket) }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        if (ticket == self->pasteTicket) self->pasteProvider = nil;
    });
}

// Downsample on the provider queue. Never send the full picture through the event bridge.
static NSString *PasteThumbnail(NSURL *url)
{
    CGImageSourceRef source = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
    if (!source) return nil;
    NSDictionary *options = @{
        (NSString *)kCGImageSourceCreateThumbnailFromImageAlways: @YES,
        (NSString *)kCGImageSourceCreateThumbnailWithTransform: @YES,
        (NSString *)kCGImageSourceThumbnailMaxPixelSize: @144
    };
    CGImageRef thumbnail = CGImageSourceCreateThumbnailAtIndex(source, 0, (__bridge CFDictionaryRef)options);
    CFRelease(source);
    if (!thumbnail) return nil;
    NSData *png = UIImagePNGRepresentation([UIImage imageWithCGImage:thumbnail]);
    CGImageRelease(thumbnail);
    return png ? [@"data:image/png;base64," stringByAppendingString:[png base64EncodedStringWithOptions:0]] : nil;
}

RCT_EXPORT_METHOD(takePaste:(nonnull NSNumber *)ticket
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    if (ticket.unsignedIntegerValue != pasteTicket || !pasteProvider) {
        reject(DroverFilesError, @"Paste the image again.", nil);
        return;
    }
    NSItemProvider *provider = pasteProvider;
    pasteProvider = nil;
    NSNumber *session = pasteSession;
    UTType *format = nil;
    for (UTType *type in @[ UTTypePNG, UTTypeJPEG, UTTypeGIF, UTTypeWebP ]) {
        if ([provider hasItemConformingToTypeIdentifier:type.identifier]) {
            format = type;
            break;
        }
    }
    if (!format) {
        reject(DroverFilesError, @"Paste a PNG, JPEG, GIF or WebP image.", nil);
        return;
    }
    [provider loadFileRepresentationForTypeIdentifier:format.identifier completionHandler:^(NSURL *url, NSError *error) {
        // The provider removes its temporary file when this block returns.
        NSString *localId = NSUUID.UUID.UUIDString;
        NSURL *staged = [[self stagingFolder] URLByAppendingPathComponent:localId];
        NSNumber *size = nil;
        NSNumber *regular = nil;
        [url getResourceValue:&regular forKey:NSURLIsRegularFileKey error:nil];
        [url getResourceValue:&size forKey:NSURLFileSizeKey error:nil];
        CGSize pixels = !error && regular.boolValue && size.longLongValue > 0 ? [self pixelSize:url] : CGSizeZero;
        // Match the shared attachment limit before copying or decoding a local preview.
        BOOL oversized = pixels.width * pixels.height > 32000000;
        BOOL copied = !oversized && pixels.width > 0 && pixels.height > 0 &&
            [NSFileManager.defaultManager copyItemAtURL:url toURL:staged error:nil];
        NSString *preview = copied ? PasteThumbnail(staged) : nil;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!copied || ![session isEqual:self->pasteSession]) {
                [NSFileManager.defaultManager removeItemAtURL:staged error:nil];
                if (![session isEqual:self->pasteSession]) resolve(nil);
                else if (oversized) reject(DroverFilesError, @"This picture has more than 32 million pixels.", nil);
                else reject(DroverFilesError, @"The pasted image could not be read.", nil);
                return;
            }
            NSString *name = [@"Pasted image" stringByAppendingPathExtension:format.preferredFilenameExtension];
            self->held[localId] = staged;
            resolve(@{ @"localId": localId, @"name": name, @"thumbnail": preview ?: @"",
                       @"contentType": format.preferredMIMEType, @"size": size,
                       @"width": @(pixels.width), @"height": @(pixels.height) });
        });
    }];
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
