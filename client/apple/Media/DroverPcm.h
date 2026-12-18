#pragma once

#import <Foundation/Foundation.h>

#ifdef __cplusplus
extern "C" {
#endif

static const NSInteger DroverPcmSampleRate = 24000;
static const NSInteger DroverPcmBytesPerSample = 2;
static const NSInteger DroverPcmChannels = 1;
static const NSInteger DroverPcmMaxFrameBytes = 256 * 1024;

NS_INLINE NSInteger DroverPcmMilliseconds(int64_t samples) {
    return (NSInteger)(samples * 1000 / DroverPcmSampleRate);
}

#ifdef __cplusplus
}
#endif
