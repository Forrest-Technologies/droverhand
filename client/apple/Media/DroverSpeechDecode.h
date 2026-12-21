#pragma once

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// Decodes one WAV or MP3 clip to 16-bit little-endian mono PCM at 24 kHz.
/// The bytes stay in memory. Returns nil when the clip cannot be played.
FOUNDATION_EXPORT NSData *_Nullable DroverDecodeSpeech(NSData *audio, NSString *contentType);

NS_ASSUME_NONNULL_END
