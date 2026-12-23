#pragma once

#include "Text.h"

#include <atomic>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>
#include <thread>

namespace drover {

/** Calls and speech use 16-bit little-endian mono PCM at 24 kHz. */
inline constexpr uint32_t kSampleRate = 24000;

/** Queued speech, and how much of it has left the loudspeaker. */
class Playback {
public:
    void Enqueue(const Bytes &pcm);
    void Render(int16_t *out, size_t frames);
    void Flush();
    /** Samples count as played after this delay. */
    void SetLatency(double seconds);
    int64_t PlayedMs();

private:
    std::mutex gate_;
    std::deque<int16_t> queued_;
    std::vector<uint8_t> inFlight_;
    size_t cursor_ = 0;
    int64_t played_ = 0;
};

/** The one loudspeaker and microphone that calls, dictation and read-aloud share. */
class Audio {
public:
    static Audio &Shared();
    ~Audio();

    void Listen(std::function<void(const Bytes &)> capture, std::function<void(bool began, bool canResume)> interruption);

    /** ok, permission, missing or failed. */
    std::string Availability();
    /** Opens the microphone once, which is how Windows reports its privacy setting. */
    std::string Request();
    std::string OpenMicrophone();
    void CloseMicrophone();
    void OpenSpeaker();
    void CloseSpeaker();

    void Enqueue(const Bytes &pcm);
    void Flush() { playback_.Flush(); }
    int64_t PlayedMs() { return playback_.PlayedMs(); }
    bool CancelsEcho() const { return cancelsEcho_; }
    bool SpeakerOpen() const { return speaker_.running; }
    bool MicrophoneOpen() const { return microphone_.running; }

private:
    struct Stream {
        std::thread thread;
        void *stop = nullptr;
        std::atomic<bool> running = false;
    };

    std::string Start(Stream &stream, void (Audio::*run)(void *stop, std::function<void(std::string)> opened));
    void Stop(Stream &stream);
    void RunSpeaker(void *stop, std::function<void(std::string)> opened);
    void RunMicrophone(void *stop, std::function<void(std::string)> opened);

    std::mutex gate_;
    std::mutex listeners_;
    std::function<void(const Bytes &)> capture_;
    std::function<void(bool, bool)> interruption_;
    Playback playback_;
    Stream speaker_;
    Stream microphone_;
    std::atomic<bool> cancelsEcho_ = false;
    std::atomic<bool> allowed_ = false;
};

/** Decodes a WAV or MP3 clip. Returns nothing when Windows cannot read it. */
std::optional<Bytes> DecodeSpeech(const Bytes &audio, const std::string &contentType);

} // namespace drover
