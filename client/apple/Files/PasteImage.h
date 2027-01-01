#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

static UTType *PasteFormat(NSItemProvider *provider)
{
    // Prefer an original uploadable representation over transcoding a Mac screenshot.
    for (UTType *type in @[ UTTypePNG, UTTypeJPEG, UTTypeGIF, UTTypeWebP, UTTypeTIFF ]) {
        if ([provider hasItemConformingToTypeIdentifier:type.identifier]) return type;
    }
    return nil;
}

static CGSize ImagePixelSize(CGImageSourceRef source)
{
    NSDictionary *props = (__bridge_transfer NSDictionary *)CGImageSourceCopyPropertiesAtIndex(source, 0, NULL);
    return CGSizeMake([props[(NSString *)kCGImagePropertyPixelWidth] doubleValue],
                      [props[(NSString *)kCGImagePropertyPixelHeight] doubleValue]);
}

static BOOL PasteTooLarge(CGSize pixels)
{
    return pixels.width * pixels.height > 32000000;
}

// Check the same source we decode, before allocating a raster. Never silently drop pages.
static BOOL PasteTIFFAsPNG(NSURL *input, NSURL *output, CGSize *pixels)
{
    CGImageSourceRef source = CGImageSourceCreateWithURL((__bridge CFURLRef)input, NULL);
    if (!source) return NO;
    BOOL single = CGImageSourceGetCount(source) == 1 &&
        [UTTypeTIFF.identifier isEqualToString:(__bridge NSString *)CGImageSourceGetType(source)];
    *pixels = single ? ImagePixelSize(source) : CGSizeZero;
    BOOL valid = pixels->width > 0 && pixels->height > 0 && !PasteTooLarge(*pixels);
    CGImageDestinationRef destination = valid ? CGImageDestinationCreateWithURL(
        (__bridge CFURLRef)output, (__bridge CFStringRef)UTTypePNG.identifier, 1, NULL) : NULL;
    if (destination) CGImageDestinationAddImageFromSource(destination, source, 0, NULL);
    BOOL written = destination && CGImageDestinationFinalize(destination);
    if (destination) CFRelease(destination);
    CFRelease(source);
    return written;
}
