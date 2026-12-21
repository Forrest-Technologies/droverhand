#import "DroverShareStore.h"

#import <Foundation/Foundation.h>

#include <stdio.h>

static int failures = 0;

static void expect(bool ok, const char *message)
{
    if (!ok) {
        fprintf(stderr, "FAIL %s\n", message);
        failures++;
    }
}

static NSURL *tempRoot(void)
{
    NSURL *root = [[NSURL fileURLWithPath:NSTemporaryDirectory()]
        URLByAppendingPathComponent:[NSString stringWithFormat:@"drover-share-check-%@", [NSUUID UUID].UUIDString]
                        isDirectory:YES];
    [[NSFileManager defaultManager] createDirectoryAtURL:root withIntermediateDirectories:YES attributes:nil error:nil];
    return root;
}

static NSURL *writeFile(NSURL *folder, NSString *name, NSData *bytes)
{
    NSURL *url = [folder URLByAppendingPathComponent:name];
    [bytes writeToURL:url atomically:YES];
    return url;
}

int main(void)
{
    @autoreleasepool {
        expect([DroverShareSafeName(@"../secret.txt") isEqualToString:@"secret.txt"], "strips directories");
        expect([DroverShareSafeName(@"note\u202Etxt") isEqualToString:@"notetxt"], "strips format characters");
        expect([DroverShareSafeName(@"") isEqualToString:@"Shared file"], "empty name");
        expect([DroverShareSafeName(@"..") isEqualToString:@"Shared file"], "dot dot");
        expect([DroverShareAppGroup(@"ai.droverhand.client.dev") isEqualToString:@"group.ai.droverhand.client.dev"],
               "dev group");
        expect([DroverShareAppGroup(@"ai.droverhand.client.dev.Share") isEqualToString:@"group.ai.droverhand.client.dev"],
               "dev extension group");
        expect([DroverShareAppGroup(@"ai.droverhand.client") isEqualToString:@"group.ai.droverhand.client"],
               "production group");
        expect(DroverShareAppGroup(@"other.app") == nil, "unknown group");
        expect(DroverShareHeldName(@"A1B2C3D4-E5F6-7890-ABCD-EF1234567890"), "uuid held name");
        expect(!DroverShareHeldName(@"../escape"), "rejects traversal");
        expect(!DroverShareHeldName(@"a/b"), "rejects slash");

        NSURL *root = tempRoot();
        NSURL *sourceDir = [root URLByAppendingPathComponent:@"src" isDirectory:YES];
        [[NSFileManager defaultManager] createDirectoryAtURL:sourceDir withIntermediateDirectories:YES attributes:nil error:nil];
        NSURL *inboxRoot = [root URLByAppendingPathComponent:@"inbox" isDirectory:YES];
        DroverShareInbox *inbox = [[DroverShareInbox alloc] initWithRoot:inboxRoot];

        NSData *bytes = [@"abc" dataUsingEncoding:NSUTF8StringEncoding];
        NSURL *sample = writeFile(sourceDir, @"Sample.txt", bytes);
        DroverShareItem *item = [DroverShareItem new];
        item.name = @"../Sample.txt";
        item.contentType = @"text/plain";
        item.source = sample;
        NSError *error = nil;
        expect([inbox publishText:@"Sample note" files:@[ item ] error:&error], "publish");
        NSDictionary *taken = [inbox take:&error];
        expect(taken != nil, "take");
        expect([taken[@"text"] isEqualToString:@"Sample note"], "take text");
        expect([taken[@"files"] count] == 1, "take files");
        expect([taken[@"files"][0][@"name"] isEqualToString:@"Sample.txt"], "safe stored name");
        NSString *path = taken[@"files"][0][@"path"];
        expect([[NSData dataWithContentsOfFile:path] isEqualToData:bytes], "copied bytes");
        [inbox discard];
        expect([inbox take:&error] == nil, "discard removes payload");

        NSMutableArray *tooMany = [NSMutableArray array];
        for (NSUInteger index = 0; index < DroverShareMaxFiles + 1; index++) {
            DroverShareItem *extra = [DroverShareItem new];
            extra.name = @"Sample.txt";
            extra.source = sample;
            [tooMany addObject:extra];
        }
        expect(![inbox publishText:@"" files:tooMany error:&error], "rejects too many files");

        NSString *longText = [@"" stringByPaddingToLength:DroverShareMaxText + 1 withString:@"a" startingAtIndex:0];
        expect(![inbox publishText:longText files:@[] error:&error], "rejects long text");
        expect(![inbox publishText:@"" files:@[] error:&error], "rejects empty share");

        NSMutableData *big = [NSMutableData dataWithLength:(NSUInteger)DroverShareMaxFileBytes + 1];
        NSURL *huge = writeFile(sourceDir, @"huge.bin", big);
        DroverShareItem *oversize = [DroverShareItem new];
        oversize.name = @"huge.bin";
        oversize.source = huge;
        expect(![inbox publishText:@"" files:@[ oversize ] error:&error], "rejects oversized file");
        expect([inbox take:&error] == nil, "failed publish leaves no inbox");

        NSURL *link = [sourceDir URLByAppendingPathComponent:@"link.txt"];
        [[NSFileManager defaultManager] createSymbolicLinkAtURL:link withDestinationURL:sample error:nil];
        DroverShareItem *symlink = [DroverShareItem new];
        symlink.name = @"link.txt";
        symlink.source = link;
        expect(![inbox publishText:@"" files:@[ symlink ] error:&error], "rejects symlink");

        NSURL *folder = [sourceDir URLByAppendingPathComponent:@"folder" isDirectory:YES];
        [[NSFileManager defaultManager] createDirectoryAtURL:folder withIntermediateDirectories:YES attributes:nil error:nil];
        DroverShareItem *directory = [DroverShareItem new];
        directory.name = @"folder";
        directory.source = folder;
        expect(![inbox publishText:@"" files:@[ directory ] error:&error], "rejects directory");

        expect([inbox publishText:@"first" files:@[] error:&error], "first text");
        expect([inbox publishText:@"second" files:@[] error:&error], "replace");
        taken = [inbox take:&error];
        expect([taken[@"text"] isEqualToString:@"second"], "later share replaces");
        [inbox discard];

        NSURL *outRoot = [root URLByAppendingPathComponent:@"out" isDirectory:YES];
        DroverShareOutgoing *outgoing = [[DroverShareOutgoing alloc] initWithRoot:outRoot];
        expect([outgoing beginName:@"../Sample.txt" error:&error], "begin");
        expect([outgoing append:[@"ab" dataUsingEncoding:NSUTF8StringEncoding] error:&error], "append");
        NSURL *first = [outgoing finish:&error];
        expect([first.lastPathComponent isEqualToString:@"Sample.txt"], "outgoing safe name");
        expect([[[NSString alloc] initWithData:[NSData dataWithContentsOfURL:first] encoding:NSUTF8StringEncoding]
                   isEqualToString:@"ab"],
               "outgoing bytes");
        expect([outgoing beginName:@"Sample.txt" error:&error], "second begin");
        expect([outgoing append:[@"c" dataUsingEncoding:NSUTF8StringEncoding] error:&error], "second append");
        NSURL *second = [outgoing finish:&error];
        expect(![first.path isEqualToString:second.path], "unique copies");
        expect([[[NSString alloc] initWithData:[NSData dataWithContentsOfURL:first] encoding:NSUTF8StringEncoding]
                   isEqualToString:@"ab"],
               "first copy unchanged");
        expect([outgoing beginName:@"partial" error:&error], "partial begin");
        NSMutableData *chunk = [NSMutableData dataWithLength:DroverShareChunkBytes + 1];
        expect(![outgoing append:chunk error:&error], "rejects oversized chunk");
        expect([outgoing beginName:@"cancel" error:&error], "cancel begin");
        [outgoing cancel];
        expect([outgoing finish:&error] == nil, "cancel clears writing");

        [[NSFileManager defaultManager] removeItemAtURL:root error:nil];
        if (failures) {
            fprintf(stderr, "%d checks failed\n", failures);
            return 1;
        }
        printf("DroverShareStore checks passed\n");
        return 0;
    }
}
