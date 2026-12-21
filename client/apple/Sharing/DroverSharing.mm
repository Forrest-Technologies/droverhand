// Apple share host for the shared React client. Inbound payloads stay in the
// App Group until JavaScript takes them. Outbound files use the system share sheet.

#import "DroverShareStore.h"

#import <React/RCTBridgeModule.h>
#import <React/RCTEventEmitter.h>
#import <React/RCTUtils.h>
#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

static NSString *const DroverSharingError = @"DroverSharing";
static NSString *const DroverShareEvent = @"droverShare";

@interface DroverSharing : RCTEventEmitter <RCTBridgeModule, UIAdaptivePresentationControllerDelegate>
@end

@implementation DroverSharing {
    NSMutableDictionary<NSString *, NSURL *> *held;
    DroverShareOutgoing *outgoing;
    UIActivityViewController *sheet;
    NSURL *sharingFile;
    BOOL observing;
    BOOL cancelledRead;
    BOOL cancelledShare;
    NSUInteger readSerial;
}

RCT_EXPORT_MODULE(DroverSharing);

+ (BOOL)requiresMainQueueSetup
{
    return YES;
}

- (instancetype)init
{
    self = [super init];
    if (self) {
        held = [NSMutableDictionary new];
        outgoing = [[DroverShareOutgoing alloc] initWithRoot:[self outgoingRoot]];
        [outgoing cleanExpired];
        [[self inbox] cleanExpired];
        [self sweepHeld];
    }
    return self;
}

- (dispatch_queue_t)methodQueue
{
    return dispatch_get_main_queue();
}

- (NSArray<NSString *> *)supportedEvents
{
    return @[ DroverShareEvent ];
}

- (void)startObserving
{
    observing = YES;
    [[NSNotificationCenter defaultCenter] addObserver:self
                                             selector:@selector(hostBecameActive)
                                                 name:UIApplicationDidBecomeActiveNotification
                                               object:nil];
    CFNotificationCenterAddObserver(CFNotificationCenterGetDarwinNotifyCenter(), (__bridge const void *)self,
                                    DroverShareInboxDidChange, (__bridge CFStringRef)DroverShareInboxChanged, NULL,
                                    CFNotificationSuspensionBehaviorDeliverImmediately);
    [self hostBecameActive];
}

- (void)stopObserving
{
    observing = NO;
    [[NSNotificationCenter defaultCenter] removeObserver:self];
    CFNotificationCenterRemoveObserver(CFNotificationCenterGetDarwinNotifyCenter(), (__bridge const void *)self,
                                       (__bridge CFStringRef)DroverShareInboxChanged, NULL);
}

static void DroverShareInboxDidChange(CFNotificationCenterRef center, void *observer, CFStringRef name,
                                      const void *object, CFDictionaryRef userInfo)
{
    (void)center;
    (void)name;
    (void)object;
    (void)userInfo;
    DroverSharing *module = (__bridge DroverSharing *)observer;
    dispatch_async(dispatch_get_main_queue(), ^{
        [module hostBecameActive];
    });
}

- (void)hostBecameActive
{
    if (!observing) return;
    [self sendEventWithName:DroverShareEvent body:nil];
}

- (NSURL *)groupRoot
{
    NSString *group = DroverShareAppGroup(NSBundle.mainBundle.bundleIdentifier);
    if (!group) return nil;
    return [[NSFileManager defaultManager] containerURLForSecurityApplicationGroupIdentifier:group];
}

- (DroverShareInbox *)inbox
{
    NSURL *root = [self groupRoot];
    if (!root) return nil;
    return [[DroverShareInbox alloc] initWithRoot:[root URLByAppendingPathComponent:@"drover-share" isDirectory:YES]];
}

- (NSURL *)heldRoot
{
    NSURL *folder = [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:@"drover-shares"];
    [[NSFileManager defaultManager] createDirectoryAtURL:folder withIntermediateDirectories:YES attributes:nil error:nil];
    return folder;
}

- (NSURL *)outgoingRoot
{
    return [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:@"drover-outgoing"];
}

- (void)sweepHeld
{
    NSArray *children = [[NSFileManager defaultManager] contentsOfDirectoryAtURL:[self heldRoot]
                                                  includingPropertiesForKeys:@[ NSURLContentModificationDateKey ]
                                                                     options:0
                                                                       error:nil];
    NSDate *now = [NSDate date];
    for (NSURL *child in children) {
        NSDate *modified = nil;
        [child getResourceValue:&modified forKey:NSURLContentModificationDateKey error:nil];
        if (modified && [now timeIntervalSinceDate:modified] >= DroverShareLifetime) {
            [[NSFileManager defaultManager] removeItemAtURL:child error:nil];
        }
    }
}

- (void)releaseHeld
{
    for (NSURL *url in held.allValues) {
        [[NSFileManager defaultManager] removeItemAtURL:url error:nil];
    }
    [held removeAllObjects];
}

RCT_EXPORT_METHOD(takeShare:(BOOL)accept
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    DroverShareInbox *inbox = [self inbox];
    [inbox cleanExpired];
    if (!inbox) {
        resolve(nil);
        return;
    }
    NSError *error = nil;
    NSDictionary *payload = [inbox take:&error];
    if (error) {
        [inbox discard];
        reject(DroverSharingError, @"Couldn’t read this share. Share it again.", error);
        return;
    }
    if (!payload) {
        resolve(nil);
        return;
    }
    if (!accept) {
        [inbox discard];
        resolve(@{});
        return;
    }
    NSUInteger serial = ++readSerial;
    cancelledRead = NO;
    NSString *text = payload[@"text"] ?: @"";
    NSArray *incoming = payload[@"files"] ?: @[];
    NSURL *heldRoot = [self heldRoot];
    NSURL *work = [inbox.root URLByAppendingPathComponent:[NSUUID UUID].UUIDString isDirectory:YES];
    NSURL *pending = [inbox.root URLByAppendingPathComponent:@"pending" isDirectory:YES];
    if (![[NSFileManager defaultManager] moveItemAtURL:pending toURL:work error:&error]) {
        [inbox discard];
        reject(DroverSharingError, @"Couldn’t read this share. Share it again.", error);
        return;
    }
    NSMutableArray *claimed = [NSMutableArray array];
    for (NSDictionary *file in incoming) {
        NSMutableDictionary *row = [file mutableCopy];
        NSString *ident = file[@"id"];
        if (ident.length) {
            row[@"path"] = [[work URLByAppendingPathComponent:@"files"] URLByAppendingPathComponent:ident].path;
        }
        [claimed addObject:row];
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSMutableArray *files = [NSMutableArray array];
        NSMutableArray<NSURL *> *staged = [NSMutableArray array];
        NSMutableArray<NSString *> *ids = [NSMutableArray array];
        NSError *copyError = nil;
        BOOL failed = NO;
        for (NSDictionary *file in claimed) {
            if (self->cancelledRead || serial != self->readSerial) {
                failed = YES;
                break;
            }
            NSString *localId = [NSUUID UUID].UUIDString;
            NSURL *source = [NSURL fileURLWithPath:file[@"path"]];
            NSURL *target = [heldRoot URLByAppendingPathComponent:localId];
            unsigned long long size = 0;
            if (!DroverShareCopyFile(source, target, DroverShareMaxFileBytes, &size, ^BOOL {
                    return self->cancelledRead || serial != self->readSerial;
                }, &copyError)) {
                failed = YES;
                break;
            }
            [staged addObject:target];
            [ids addObject:localId];
            NSMutableDictionary *row = [@{
                @"localId" : localId,
                @"name" : file[@"name"] ?: @"Shared file",
                @"size" : @(size),
            } mutableCopy];
            if (file[@"contentType"]) row[@"contentType"] = file[@"contentType"];
            [files addObject:row];
        }
        [[NSFileManager defaultManager] removeItemAtURL:work error:nil];
        dispatch_async(dispatch_get_main_queue(), ^{
            if (failed || self->cancelledRead || serial != self->readSerial) {
                for (NSURL *url in staged) {
                    [[NSFileManager defaultManager] removeItemAtURL:url error:nil];
                }
                if (self->cancelledRead || serial != self->readSerial) resolve(nil);
                else reject(DroverSharingError, @"Couldn’t read this share. Share it again.", copyError);
                return;
            }
            for (NSUInteger index = 0; index < ids.count; index++) {
                self->held[ids[index]] = staged[index];
            }
            resolve(@{ @"text" : text, @"files" : files });
        });
    });
}

RCT_EXPORT_METHOD(cancelShareRead)
{
    cancelledRead = YES;
    readSerial += 1;
}

RCT_EXPORT_METHOD(resetShares)
{
    cancelledRead = YES;
    readSerial += 1;
    [[self inbox] discard];
    [self releaseHeld];
    [self cancelShare];
}

RCT_EXPORT_METHOD(read:(NSString *)localId
                  offset:(nonnull NSNumber *)offset
                  length:(nonnull NSNumber *)length
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    if (!DroverShareHeldName(localId)) {
        reject(DroverSharingError, @"The file is no longer available.", nil);
        return;
    }
    NSURL *url = held[localId];
    if (!url) {
        reject(DroverSharingError, @"The file is no longer available.", nil);
        return;
    }
    NSInteger start = offset.integerValue;
    NSInteger want = length.integerValue;
    if (start < 0 || want <= 0 || want > (NSInteger)DroverShareChunkBytes) {
        reject(DroverSharingError, @"The file could not be read.", nil);
        return;
    }
    NSError *error = nil;
    NSFileHandle *handle = [NSFileHandle fileHandleForReadingFromURL:url error:&error];
    if (!handle) {
        reject(DroverSharingError, @"The file could not be read.", error);
        return;
    }
    @try {
        [handle seekToFileOffset:(unsigned long long)start];
        NSData *data = [handle readDataOfLength:(NSUInteger)want];
        resolve([data base64EncodedStringWithOptions:0]);
    } @catch (NSException *exception) {
        (void)exception;
        reject(DroverSharingError, @"The file could not be read.", nil);
    } @finally {
        [handle closeFile];
    }
}

RCT_EXPORT_METHOD(release:(NSString *)localId
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    (void)reject;
    NSURL *url = held[localId];
    [held removeObjectForKey:localId];
    if (url.isFileURL) {
        [[NSFileManager defaultManager] removeItemAtURL:url error:nil];
    }
    resolve(nil);
}

RCT_EXPORT_METHOD(writeShare:(NSString *)name
                  chunk:(NSString *)chunk
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    if (name.length) cancelledShare = NO;
    if (cancelledShare) {
        [outgoing cancel];
        reject(DroverSharingError, @"Couldn’t prepare this file.", nil);
        return;
    }
    NSError *error = nil;
    if (name.length && ![outgoing beginName:name error:&error]) {
        reject(DroverSharingError, @"Couldn’t prepare this file.", error);
        return;
    }
    NSData *data = [[NSData alloc] initWithBase64EncodedString:chunk options:0];
    if (!data || ![outgoing append:data error:&error] || cancelledShare) {
        [outgoing cancel];
        reject(DroverSharingError, @"Couldn’t prepare this file.", error);
        return;
    }
    resolve(nil);
}

RCT_EXPORT_METHOD(showShare:(NSString *)type
                  resolve:(RCTPromiseResolveBlock)resolve
                  reject:(RCTPromiseRejectBlock)reject)
{
    (void)type;
    if (cancelledShare) {
        [outgoing cancel];
        reject(DroverSharingError, @"Couldn’t open the share sheet.", nil);
        return;
    }
    NSError *error = nil;
    NSURL *file = [outgoing finish:&error];
    UIViewController *presenter = RCTPresentedViewController();
    if (!file || !presenter || presenter.isBeingDismissed) {
        if (file) [[NSFileManager defaultManager] removeItemAtURL:file.URLByDeletingLastPathComponent error:nil];
        reject(DroverSharingError, @"Couldn’t open the share sheet.", error);
        return;
    }
    sharingFile = file;
    UIActivityViewController *activity = [[UIActivityViewController alloc] initWithActivityItems:@[ file ]
                                                                       applicationActivities:nil];
    activity.completionWithItemsHandler = ^(UIActivityType activityType, BOOL completed, NSArray *items, NSError *activityError) {
        (void)activityType;
        (void)completed;
        (void)items;
        (void)activityError;
        [self cleanupShare];
    };
    UIPopoverPresentationController *popover = activity.popoverPresentationController;
    if (popover) {
        popover.sourceView = presenter.view;
        popover.sourceRect = CGRectMake(CGRectGetMidX(presenter.view.bounds), CGRectGetMidY(presenter.view.bounds), 1, 1);
        popover.permittedArrowDirections = 0;
    }
    sheet = activity;
    [presenter presentViewController:activity animated:YES completion:nil];
    resolve(nil);
}

RCT_EXPORT_METHOD(cancelShare)
{
    cancelledShare = YES;
    [outgoing cancel];
    if (sheet.presentingViewController) {
        [sheet dismissViewControllerAnimated:YES completion:^{
            [self cleanupShare];
        }];
        return;
    }
    [self cleanupShare];
}

- (void)cleanupShare
{
    sheet = nil;
    if (sharingFile) {
        [[NSFileManager defaultManager] removeItemAtURL:sharingFile.URLByDeletingLastPathComponent error:nil];
        sharingFile = nil;
    }
    [outgoing cleanExpired];
}

@end
