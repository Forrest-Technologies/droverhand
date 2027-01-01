// Run on macOS with tools/check-paste-image.sh. No access to the user's clipboard.
#import <AppKit/AppKit.h>
#import "../Files/PasteImage.h"

static void offer(NSItemProvider *provider, UTType *type, NSData *data)
{
    [provider registerDataRepresentationForTypeIdentifier:type.identifier
        visibility:NSItemProviderRepresentationVisibilityAll loadHandler:^NSProgress *(void (^completion)(NSData *, NSError *)) {
            completion(data, nil);
            return nil;
        }];
}

int main()
{
    @autoreleasepool {
        NSBitmapImageRep *bitmap = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
            pixelsWide:24 pixelsHigh:12 bitsPerSample:8 samplesPerPixel:4 hasAlpha:YES
            isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:0 bitsPerPixel:0];
        NSUInteger red[] = { 255, 0, 0, 255 };
        [bitmap setPixel:red atX:4 y:6];
        NSData *tiff = bitmap.TIFFRepresentation;
        NSItemProvider *provider = [NSItemProvider new];
        assert(PasteFormat(provider) == nil);
        offer(provider, UTTypeTIFF, tiff);
        assert([PasteFormat(provider) isEqual:UTTypeTIFF]);
        NSURL *dir = [[NSURL fileURLWithPath:NSTemporaryDirectory()]
            URLByAppendingPathComponent:NSUUID.UUID.UUIDString];
        NSFileManager *files = NSFileManager.defaultManager;
        assert([files createDirectoryAtURL:dir withIntermediateDirectories:NO attributes:nil error:nil]);
        NSURL *input = [dir URLByAppendingPathComponent:@"clipboard"];
        NSURL *output = [dir URLByAppendingPathComponent:@"staged"];
        dispatch_semaphore_t done = dispatch_semaphore_create(0);
        [provider loadFileRepresentationForTypeIdentifier:PasteFormat(provider).identifier
            completionHandler:^(NSURL *url, NSError *error) {
                assert(!error && url);
                CGSize dimensions = CGSizeZero;
                assert(PasteTIFFAsPNG(url, output, &dimensions));
                assert(dimensions.width == 24 && dimensions.height == 12);
                dispatch_semaphore_signal(done);
            }];
        assert(dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)) == 0);
        NSData *png = [NSData dataWithContentsOfURL:output];
        assert(png.length > 8 && !memcmp(png.bytes, "\x89PNG\r\n\x1a\n", 8));
        NSBitmapImageRep *decoded = [NSBitmapImageRep imageRepWithData:png];
        assert(decoded.pixelsWide == 24 && decoded.pixelsHigh == 12);
        NSUInteger pixel[4] = {};
        [decoded getPixel:pixel atX:4 y:6];
        assert(pixel[0] == 255 && pixel[1] == 0 && pixel[2] == 0 && pixel[3] == 255);
        assert(!PasteTooLarge(CGSizeMake(8000, 4000)));
        assert(PasteTooLarge(CGSizeMake(8000, 4001)));
        CGSize dimensions = CGSizeZero;
        assert(!PasteTIFFAsPNG(output, input, &dimensions));
        assert([files removeItemAtURL:output error:nil]);
        assert([[tiff subdataWithRange:NSMakeRange(0, 8)] writeToURL:input atomically:YES]);
        assert(!PasteTIFFAsPNG(input, output, &dimensions));
        assert(![files fileExistsAtPath:output.path]);
        NSData *pages = [NSBitmapImageRep TIFFRepresentationOfImageRepsInArray:@[ bitmap, bitmap ]];
        assert([pages writeToURL:input atomically:YES]);
        assert(!PasteTIFFAsPNG(input, output, &dimensions));
        offer(provider, UTTypePNG, png);
        assert([PasteFormat(provider) isEqual:UTTypePNG]);
        assert([files removeItemAtURL:dir error:nil]);
    }
}
