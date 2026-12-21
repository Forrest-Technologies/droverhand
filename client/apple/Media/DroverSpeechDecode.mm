#import "DroverSpeechDecode.h"
#import "DroverPcm.h"

#import <AudioToolbox/AudioToolbox.h>

#include <string.h>
#include <vector>

static const NSUInteger DroverSpeechMaxBytes = 64 * 1024 * 1024;

typedef struct {
    const uint8_t *bytes;
    SInt64 length;
} DroverMemFile;

static AudioStreamBasicDescription DroverCallPcmFormat(void) {
    AudioStreamBasicDescription format;
    memset(&format, 0, sizeof(format));
    format.mSampleRate = DroverPcmSampleRate;
    format.mFormatID = kAudioFormatLinearPCM;
    format.mFormatFlags = kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked;
    format.mChannelsPerFrame = (UInt32)DroverPcmChannels;
    format.mBitsPerChannel = 16;
    format.mBytesPerFrame = (UInt32)DroverPcmBytesPerSample;
    format.mFramesPerPacket = 1;
    format.mBytesPerPacket = (UInt32)DroverPcmBytesPerSample;
    return format;
}

static BOOL DroverAppendPcm(NSMutableData *out, const void *bytes, NSUInteger length) {
    if (length == 0) return YES;
    if (out.length + length > DroverSpeechMaxBytes) return NO;
    [out appendBytes:bytes length:length];
    return YES;
}

static OSStatus DroverMemRead(void *client, SInt64 position, UInt32 request, void *buffer, UInt32 *actual) {
    DroverMemFile *file = (DroverMemFile *)client;
    if (!file || !buffer || !actual || position < 0 || position >= file->length) {
        if (actual) *actual = 0;
        return noErr;
    }
    SInt64 remain = file->length - position;
    UInt32 count = (UInt32)(remain < (SInt64)request ? remain : (SInt64)request);
    memcpy(buffer, file->bytes + position, count);
    *actual = count;
    return noErr;
}

static SInt64 DroverMemSize(void *client) {
    DroverMemFile *file = (DroverMemFile *)client;
    return file ? file->length : 0;
}

static NSData *_Nullable DroverDecodeWithExtAudioFile(NSData *audio, AudioFileTypeID hint) {
    DroverMemFile mem = {(const uint8_t *)audio.bytes, (SInt64)audio.length};
    AudioFileID fileID = NULL;
    if (AudioFileOpenWithCallbacks(&mem, DroverMemRead, NULL, DroverMemSize, NULL, hint, &fileID) != noErr) {
        return nil;
    }
    ExtAudioFileRef ext = NULL;
    OSStatus status = ExtAudioFileWrapAudioFileID(fileID, false, &ext);
    if (status != noErr || !ext) {
        AudioFileClose(fileID);
        return nil;
    }
    AudioStreamBasicDescription client = DroverCallPcmFormat();
    status = ExtAudioFileSetProperty(ext, kExtAudioFileProperty_ClientDataFormat, sizeof(client), &client);
    NSMutableData *pcm = [NSMutableData data];
    while (status == noErr) {
        uint8_t buffer[4096];
        AudioBufferList list;
        list.mNumberBuffers = 1;
        list.mBuffers[0].mNumberChannels = (UInt32)DroverPcmChannels;
        list.mBuffers[0].mDataByteSize = sizeof(buffer);
        list.mBuffers[0].mData = buffer;
        UInt32 frames = sizeof(buffer) / (UInt32)DroverPcmBytesPerSample;
        status = ExtAudioFileRead(ext, &frames, &list);
        if (status != noErr) break;
        if (frames == 0) break;
        if (!DroverAppendPcm(pcm, buffer, frames * (UInt32)DroverPcmBytesPerSample)) {
            status = -1;
            break;
        }
    }
    ExtAudioFileDispose(ext);
    AudioFileClose(fileID);
    if (status != noErr || pcm.length < (NSUInteger)DroverPcmBytesPerSample || pcm.length % DroverPcmBytesPerSample) {
        return nil;
    }
    return pcm;
}

typedef struct {
    AudioConverterRef converter;
    AudioStreamBasicDescription source;
    AudioStreamBasicDescription dest;
    std::vector<uint8_t> packetBytes;
    std::vector<AudioStreamPacketDescription> packets;
    UInt32 packetCount;
    NSMutableData *pcm;
    BOOL ready;
    BOOL failed;
} DroverMp3Decode;

static OSStatus DroverMp3Input(AudioConverterRef converter,
                               UInt32 *ioNumberDataPackets,
                               AudioBufferList *ioData,
                               AudioStreamPacketDescription **outDesc,
                               void *user) {
    (void)converter;
    DroverMp3Decode *decode = (DroverMp3Decode *)user;
    if (!decode || decode->packetCount == 0) {
        *ioNumberDataPackets = 0;
        return 1;
    }
    ioData->mNumberBuffers = 1;
    ioData->mBuffers[0].mNumberChannels = decode->source.mChannelsPerFrame;
    ioData->mBuffers[0].mDataByteSize = (UInt32)decode->packetBytes.size();
    ioData->mBuffers[0].mData = decode->packetBytes.data();
    *ioNumberDataPackets = decode->packetCount;
    if (outDesc) *outDesc = decode->packets.data();
    decode->packetCount = 0;
    return noErr;
}

static BOOL DroverMp3Convert(DroverMp3Decode *decode) {
    if (!decode->ready || decode->failed || !decode->converter) return NO;
    while (decode->packetCount > 0 && !decode->failed) {
        uint8_t buffer[8192];
        AudioBufferList list;
        list.mNumberBuffers = 1;
        list.mBuffers[0].mNumberChannels = (UInt32)DroverPcmChannels;
        list.mBuffers[0].mDataByteSize = sizeof(buffer);
        list.mBuffers[0].mData = buffer;
        UInt32 frames = sizeof(buffer) / (UInt32)DroverPcmBytesPerSample;
        OSStatus status = AudioConverterFillComplexBuffer(decode->converter, DroverMp3Input, decode, &frames, &list, NULL);
        if (frames > 0 && !DroverAppendPcm(decode->pcm, buffer, frames * (UInt32)DroverPcmBytesPerSample)) {
            decode->failed = YES;
            return NO;
        }
        if (status != noErr && status != 1) {
            decode->failed = YES;
            return NO;
        }
        if (frames == 0) break;
    }
    return !decode->failed;
}

static void DroverMp3Property(void *client,
                              AudioFileStreamID stream,
                              AudioFileStreamPropertyID property,
                              UInt32 *flags) {
    (void)flags;
    DroverMp3Decode *decode = (DroverMp3Decode *)client;
    if (!decode || decode->failed || property != kAudioFileStreamProperty_DataFormat) return;
    UInt32 size = sizeof(decode->source);
    if (AudioFileStreamGetProperty(stream, property, &size, &decode->source) != noErr) {
        decode->failed = YES;
        return;
    }
    decode->dest = DroverCallPcmFormat();
    if (AudioConverterNew(&decode->source, &decode->dest, &decode->converter) != noErr) {
        decode->failed = YES;
        return;
    }
    decode->ready = YES;
}

static void DroverMp3Packets(void *client,
                             UInt32 byteCount,
                             UInt32 packetCount,
                             const void *data,
                             AudioStreamPacketDescription *descriptions) {
    DroverMp3Decode *decode = (DroverMp3Decode *)client;
    if (!decode || decode->failed || packetCount == 0 || !data) return;
    if (!decode->ready) {
        decode->failed = YES;
        return;
    }
    decode->packetBytes.assign((const uint8_t *)data, (const uint8_t *)data + byteCount);
    decode->packets.clear();
    if (descriptions) {
        decode->packets.assign(descriptions, descriptions + packetCount);
    } else {
        UInt32 size = packetCount == 0 ? 0 : byteCount / packetCount;
        for (UInt32 i = 0; i < packetCount; i++) {
            AudioStreamPacketDescription packet = {(SInt64)(i * size), 0, size};
            decode->packets.push_back(packet);
        }
    }
    decode->packetCount = packetCount;
    DroverMp3Convert(decode);
}

static NSData *_Nullable DroverDecodeMp3(NSData *audio) {
    DroverMp3Decode decode = {};
    decode.pcm = [NSMutableData data];
    AudioFileStreamID stream = NULL;
    if (AudioFileStreamOpen(&decode, DroverMp3Property, DroverMp3Packets, kAudioFileMP3Type, &stream) != noErr) {
        return nil;
    }
    OSStatus status = AudioFileStreamParseBytes(stream, (UInt32)audio.length, audio.bytes, 0);
    if (status == noErr && decode.ready && !decode.failed && decode.converter) {
        decode.packetCount = 0;
        uint8_t buffer[8192];
        AudioBufferList list;
        list.mNumberBuffers = 1;
        list.mBuffers[0].mNumberChannels = (UInt32)DroverPcmChannels;
        list.mBuffers[0].mDataByteSize = sizeof(buffer);
        list.mBuffers[0].mData = buffer;
        UInt32 frames = sizeof(buffer) / (UInt32)DroverPcmBytesPerSample;
        status = AudioConverterFillComplexBuffer(decode.converter, DroverMp3Input, &decode, &frames, &list, NULL);
        if (frames > 0 && !DroverAppendPcm(decode.pcm, buffer, frames * (UInt32)DroverPcmBytesPerSample)) {
            decode.failed = YES;
        }
        if (status != noErr && status != 1) decode.failed = YES;
    } else {
        decode.failed = YES;
    }
    if (decode.converter) AudioConverterDispose(decode.converter);
    AudioFileStreamClose(stream);
    if (decode.failed || decode.pcm.length < (NSUInteger)DroverPcmBytesPerSample ||
        decode.pcm.length % DroverPcmBytesPerSample) {
        return nil;
    }
    return decode.pcm;
}

NSData *_Nullable DroverDecodeSpeech(NSData *audio, NSString *contentType) {
    if (audio.length == 0 || audio.length > DroverSpeechMaxBytes || contentType.length == 0) return nil;
    if ([contentType isEqualToString:@"audio/wav"]) {
        return DroverDecodeWithExtAudioFile(audio, kAudioFileWAVEType);
    }
    if ([contentType isEqualToString:@"audio/mpeg"]) {
        return DroverDecodeMp3(audio);
    }
    return nil;
}
