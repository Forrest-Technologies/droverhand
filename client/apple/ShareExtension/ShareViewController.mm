// Nonvisual share extension. It copies bounded text and files into the App Group
// and completes. Review happens in the host after the person opens DroverHand.

#import "../Sharing/DroverShareStore.h"

#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

@interface ShareViewController : UIViewController
@end

@implementation ShareViewController {
    BOOL finished;
    NSMutableArray<NSURL *> *scratch;
}

- (void)viewDidAppear:(BOOL)animated
{
    [super viewDidAppear:animated];
    if (finished) return;
    finished = YES;
    scratch = [NSMutableArray array];
    [self ingest];
}

- (void)ingest
{
    NSString *group = DroverShareAppGroup(NSBundle.mainBundle.bundleIdentifier);
    NSURL *container = group ? [[NSFileManager defaultManager] containerURLForSecurityApplicationGroupIdentifier:group] : nil;
    if (!container) {
        [self fail];
        return;
    }
    DroverShareInbox *inbox =
        [[DroverShareInbox alloc] initWithRoot:[container URLByAppendingPathComponent:@"drover-share" isDirectory:YES]];
    [inbox cleanExpired];

    NSMutableString *text = [NSMutableString string];
    NSMutableArray<DroverShareItem *> *files = [NSMutableArray array];
    dispatch_group_t wait = dispatch_group_create();
    __block BOOL failed = NO;
    NSUInteger attachments = 0;

    for (NSExtensionItem *item in self.extensionContext.inputItems) {
        if (item.attachments.count == 0 && item.attributedContentText.string.length && text.length == 0) {
            [text appendString:item.attributedContentText.string];
        }
        for (NSItemProvider *provider in item.attachments) {
            attachments += 1;
            if (attachments > DroverShareMaxFiles + 4) {
                failed = YES;
                break;
            }
            dispatch_group_enter(wait);
            [self loadProvider:provider text:text files:files done:^(BOOL ok) {
                if (!ok) failed = YES;
                dispatch_group_leave(wait);
            }];
        }
    }

    dispatch_group_notify(wait, dispatch_get_main_queue(), ^{
        if (failed || text.length > DroverShareMaxText || files.count > DroverShareMaxFiles ||
            (text.length == 0 && files.count == 0)) {
            [self cleanupScratch];
            [self fail];
            return;
        }
        NSError *error = nil;
        BOOL published = [inbox publishText:text files:files error:&error];
        [self cleanupScratch];
        if (!published) {
            [self fail];
            return;
        }
        [self.extensionContext completeRequestReturningItems:@[] completionHandler:nil];
    });
}

- (void)loadProvider:(NSItemProvider *)provider
                text:(NSMutableString *)text
               files:(NSMutableArray<DroverShareItem *> *)files
                done:(void (^)(BOOL ok))done
{
    BOOL isFile = [provider hasItemConformingToTypeIdentifier:UTTypeFileURL.identifier] ||
                  [provider hasItemConformingToTypeIdentifier:UTTypeImage.identifier] ||
                  [provider hasItemConformingToTypeIdentifier:UTTypeMovie.identifier] ||
                  [provider hasItemConformingToTypeIdentifier:UTTypePDF.identifier] ||
                  ([provider hasItemConformingToTypeIdentifier:UTTypeData.identifier] &&
                   ![provider hasItemConformingToTypeIdentifier:UTTypeURL.identifier] &&
                   ![provider hasItemConformingToTypeIdentifier:UTTypeText.identifier]);
    if (isFile) {
        NSString *type = UTTypeData.identifier;
        if ([provider hasItemConformingToTypeIdentifier:UTTypeImage.identifier]) type = UTTypeImage.identifier;
        else if ([provider hasItemConformingToTypeIdentifier:UTTypePDF.identifier]) type = UTTypePDF.identifier;
        else if ([provider hasItemConformingToTypeIdentifier:UTTypeMovie.identifier]) type = UTTypeMovie.identifier;
        else if ([provider hasItemConformingToTypeIdentifier:UTTypeFileURL.identifier]) type = UTTypeFileURL.identifier;
        [provider loadFileRepresentationForTypeIdentifier:type
                                        completionHandler:^(NSURL *url, NSError *error) {
                                            if (!url || error) {
                                                [self loadData:provider type:type files:files done:done];
                                                return;
                                            }
                                            done([self stageURL:url provider:provider files:files]);
                                        }];
        return;
    }
    if ([provider hasItemConformingToTypeIdentifier:UTTypeURL.identifier]) {
        [provider loadItemForTypeIdentifier:UTTypeURL.identifier
                                    options:nil
                          completionHandler:^(id item, NSError *error) {
                              NSURL *url = [item isKindOfClass:[NSURL class]] ? item : nil;
                              if (!url || error) {
                                  done(NO);
                                  return;
                              }
                              // Shared addresses are text. The extension never fetches them.
                              if (url.isFileURL) {
                                  done([self stageURL:url provider:provider files:files]);
                                  return;
                              }
                              @synchronized(text) {
                                  if (text.length) [text appendString:@"\n"];
                                  [text appendString:url.absoluteString ?: @""];
                              }
                              done(YES);
                          }];
        return;
    }
    if ([provider hasItemConformingToTypeIdentifier:UTTypePlainText.identifier] ||
        [provider hasItemConformingToTypeIdentifier:UTTypeText.identifier]) {
        NSString *type = [provider hasItemConformingToTypeIdentifier:UTTypePlainText.identifier]
                             ? UTTypePlainText.identifier
                             : UTTypeText.identifier;
        [provider loadItemForTypeIdentifier:type
                                    options:nil
                          completionHandler:^(id item, NSError *error) {
                              NSString *value = nil;
                              if ([item isKindOfClass:[NSString class]]) value = item;
                              else if ([item isKindOfClass:[NSAttributedString class]]) value = [item string];
                              else if ([item isKindOfClass:[NSData class]])
                                  value = [[NSString alloc] initWithData:item encoding:NSUTF8StringEncoding];
                              if (!value || error) {
                                  done(NO);
                                  return;
                              }
                              @synchronized(text) {
                                  if (text.length) [text appendString:@"\n"];
                                  [text appendString:value];
                              }
                              done(YES);
                          }];
        return;
    }
    if ([provider hasItemConformingToTypeIdentifier:UTTypeItem.identifier]) {
        [provider loadFileRepresentationForTypeIdentifier:UTTypeItem.identifier
                                        completionHandler:^(NSURL *url, NSError *error) {
                                            if (!url || error) {
                                                done(NO);
                                                return;
                                            }
                                            done([self stageURL:url provider:provider files:files]);
                                        }];
        return;
    }
    done(YES);
}

- (void)loadData:(NSItemProvider *)provider
            type:(NSString *)type
           files:(NSMutableArray<DroverShareItem *> *)files
            done:(void (^)(BOOL ok))done
{
    [provider loadDataRepresentationForTypeIdentifier:type
                                    completionHandler:^(NSData *data, NSError *error) {
                                        if (!data || error || data.length > DroverShareMaxFileBytes) {
                                            done(NO);
                                            return;
                                        }
                                        NSURL *temp = [[NSURL fileURLWithPath:NSTemporaryDirectory()]
                                            URLByAppendingPathComponent:[NSUUID UUID].UUIDString];
                                        if (![data writeToURL:temp options:NSDataWritingAtomic error:nil]) {
                                            done(NO);
                                            return;
                                        }
                                        @synchronized(self->scratch) {
                                            [self->scratch addObject:temp];
                                        }
                                        done([self stageURL:temp provider:provider files:files]);
                                    }];
}

- (BOOL)stageURL:(NSURL *)url provider:(NSItemProvider *)provider files:(NSMutableArray<DroverShareItem *> *)files
{
    // Copy immediately. A provider URL is valid only inside this callback.
    NSURL *copy = [[NSURL fileURLWithPath:NSTemporaryDirectory()] URLByAppendingPathComponent:[NSUUID UUID].UUIDString];
    unsigned long long size = 0;
    if (!DroverShareCopyFile(url, copy, DroverShareMaxFileBytes, &size, nil, nil)) return NO;
    DroverShareItem *item = [DroverShareItem new];
    NSString *suggested = provider.suggestedName.length ? provider.suggestedName : url.lastPathComponent;
    item.name = DroverShareSafeName(suggested);
    item.source = copy;
    UTType *type = [UTType typeWithFilenameExtension:item.name.pathExtension];
    item.contentType = type.preferredMIMEType;
    @synchronized(files) {
        if (files.count >= DroverShareMaxFiles) {
            [[NSFileManager defaultManager] removeItemAtURL:copy error:nil];
            return NO;
        }
        [files addObject:item];
    }
    @synchronized(scratch) {
        [scratch addObject:copy];
    }
    return YES;
}

- (void)cleanupScratch
{
    NSArray<NSURL *> *urls;
    @synchronized(scratch) {
        urls = [scratch copy];
        [scratch removeAllObjects];
    }
    for (NSURL *url in urls) {
        [[NSFileManager defaultManager] removeItemAtURL:url error:nil];
    }
}

- (void)fail
{
    NSError *error = [NSError errorWithDomain:@"DroverShare" code:1 userInfo:nil];
    [self.extensionContext cancelRequestWithError:error];
}

@end
