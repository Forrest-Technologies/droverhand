#include "pch.h"
#include "Audio.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <future>
#include <memory>
#include <stdexcept>

#include <audioclient.h>
#include <audiopolicy.h>
#include <ks.h>
#include <ksmedia.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <mmdeviceapi.h>
#include <shlwapi.h>
#include <winrt/base.h>

namespace drover {

namespace {

constexpr size_t kMaxFrameBytes = 256 * 1024;
constexpr size_t kMaxSpeechBytes = 64 * 1024 * 1024;
constexpr size_t kMaxQueued = kSampleRate * 60 * 10;
constexpr size_t kCaptureFrames = kSampleRate / 50;
constexpr REFERENCE_TIME kBuffer = 400000;
constexpr DWORD kRouteCheckMs = 1000;
constexpr int kReopenAttempts = 10;
constexpr DWORD kReopenDelayMs = 300;

struct Closer {
    void operator()(void *handle) const noexcept { CloseHandle(handle); }
};
using Event = std::unique_ptr<void, Closer>;

struct ComThread {
    ComThread() { CoInitializeEx(nullptr, COINIT_MULTITHREADED); }
    ~ComThread() { CoUninitialize(); }
};

WAVEFORMATEX Format() {
    WAVEFORMATEX format{};
    format.wFormatTag = WAVE_FORMAT_PCM;
    format.nChannels = 1;
    format.nSamplesPerSec = kSampleRate;
    format.wBitsPerSample = 16;
    format.nBlockAlign = 2;
    format.nAvgBytesPerSec = kSampleRate * 2;
    return format;
}

winrt::com_ptr<IMMDevice> DefaultDevice(EDataFlow flow) {
    winrt::com_ptr<IMMDeviceEnumerator> devices;
    winrt::com_ptr<IMMDevice> device;
    if (SUCCEEDED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(devices.put())))) {
        devices->GetDefaultAudioEndpoint(flow, flow == eCapture ? eCommunications : eConsole, device.put());
    }
    return device;
}

std::wstring DeviceId(IMMDevice *device) {
    PWSTR id = nullptr;
    if (!device || FAILED(device->GetId(&id))) return {};
    std::wstring out(id);
    CoTaskMemFree(id);
    return out;
}

struct Client {
    winrt::com_ptr<IAudioClient2> audio;
    Event ready;
    std::wstring device;
    HRESULT result = E_FAIL;
};

/** Opens the current default device. Windows converts to and from the device's own format. */
Client OpenClient(EDataFlow flow) {
    Client client;
    const auto device = DefaultDevice(flow);
    if (!device) {
        client.result = HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
        return client;
    }
    client.device = DeviceId(device.get());
    client.result = device->Activate(__uuidof(IAudioClient2), CLSCTX_ALL, nullptr, client.audio.put_void());
    if (FAILED(client.result)) return client;
    AudioClientProperties properties{};
    properties.cbSize = sizeof(properties);
    // The communications category turns on the device's echo and noise control.
    properties.eCategory = flow == eCapture ? AudioCategory_Communications : AudioCategory_Speech;
    client.audio->SetClientProperties(&properties);
    const auto format = Format();
    constexpr DWORD flags = AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
    client.result = client.audio->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, kBuffer, 0, &format, nullptr);
    if (FAILED(client.result)) return client;
    client.ready.reset(CreateEventW(nullptr, FALSE, FALSE, nullptr));
    client.result = client.ready ? client.audio->SetEventHandle(client.ready.get()) : E_OUTOFMEMORY;
    return client;
}

/** True only when Windows says echo control is running on this stream. */
bool HasEchoControl(IAudioClient2 *audio) {
    winrt::com_ptr<IAudioEffectsManager> manager;
    AUDIO_EFFECT *effects = nullptr;
    UINT32 count = 0;
    if (FAILED(audio->GetService(IID_PPV_ARGS(manager.put()))) || FAILED(manager->GetAudioEffects(&effects, &count))) return false;
    const bool found = std::any_of(effects, effects + count, [](const AUDIO_EFFECT &effect) {
        return effect.id == AUDIO_EFFECT_TYPE_ACOUSTIC_ECHO_CANCELLATION && effect.state == AUDIO_EFFECT_STATE_ON;
    });
    CoTaskMemFree(effects);
    return found;
}

/** Points echo control at the loudspeaker this app plays through. */
void ReferenceSpeaker(IAudioClient2 *audio) {
    winrt::com_ptr<IAcousticEchoCancellationControl> control;
    const auto speaker = DeviceId(DefaultDevice(eRender).get());
    if (!speaker.empty() && SUCCEEDED(audio->GetService(IID_PPV_ARGS(control.put())))) control->SetEchoCancellationRenderEndpoint(speaker.c_str());
}

std::string Describe(HRESULT result) {
    if (SUCCEEDED(result)) return "ok";
    if (result == E_ACCESSDENIED) return "permission";
    if (result == HRESULT_FROM_WIN32(ERROR_NOT_FOUND)) return "missing";
    return "failed";
}

} // namespace

void Playback::Enqueue(const Bytes &pcm) {
    const std::lock_guard lock(gate_);
    if (queued_.size() + pcm.size() / 2 > kMaxQueued) return;
    for (size_t index = 0; index + 1 < pcm.size(); index += 2) queued_.push_back(static_cast<int16_t>(pcm[index] | pcm[index + 1] << 8));
}

void Playback::Render(int16_t *out, size_t frames) {
    const std::lock_guard lock(gate_);
    const size_t written = std::min(frames, queued_.size());
    std::copy_n(queued_.begin(), written, out);
    std::fill(out + written, out + frames, int16_t{0});
    queued_.erase(queued_.begin(), queued_.begin() + static_cast<ptrdiff_t>(written));
    if (inFlight_.empty()) {
        played_ += static_cast<int64_t>(written);
        return;
    }
    for (size_t index = 0; index < frames; index++) {
        played_ += inFlight_[cursor_];
        inFlight_[cursor_] = index < written;
        cursor_ = (cursor_ + 1) % inFlight_.size();
    }
}

void Playback::Flush() {
    const std::lock_guard lock(gate_);
    queued_.clear();
    std::fill(inFlight_.begin(), inFlight_.end(), uint8_t{0});
}

void Playback::SetLatency(double seconds) {
    const std::lock_guard lock(gate_);
    inFlight_.assign(static_cast<size_t>(std::llround(std::clamp(seconds, 0.0, 2.0) * kSampleRate)), 0);
    cursor_ = 0;
}

int64_t Playback::PlayedMs() {
    const std::lock_guard lock(gate_);
    return played_ * 1000 / kSampleRate;
}

Audio &Audio::Shared() {
    static Audio audio;
    return audio;
}

Audio::~Audio() {
    Stop(microphone_);
    Stop(speaker_);
}

void Audio::Listen(std::function<void(const Bytes &)> capture, std::function<void(bool, bool)> interruption) {
    const std::lock_guard lock(listeners_);
    capture_ = std::move(capture);
    interruption_ = std::move(interruption);
}

std::string Audio::Availability() {
    const ComThread com;
    if (!DefaultDevice(eCapture)) return "missing";
    return allowed_ ? "ok" : "permission";
}

std::string Audio::Request() {
    const ComThread com;
    const auto client = OpenClient(eCapture);
    allowed_ = SUCCEEDED(client.result);
    if (allowed_) {
        ReferenceSpeaker(client.audio.get());
        cancelsEcho_ = HasEchoControl(client.audio.get());
    }
    return Describe(client.result);
}

std::string Audio::Start(Stream &stream, void (Audio::*run)(void *, std::function<void(std::string)>)) {
    if (stream.running) return "ok";
    Stop(stream);
    stream.stop = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    if (!stream.stop) return "failed";
    const auto opened = std::make_shared<std::promise<std::string>>();
    auto result = opened->get_future();
    stream.running = true;
    stream.thread = std::thread([this, &stream, run, opened] {
        const ComThread com;
        (this->*run)(stream.stop, [opened](std::string state) { opened->set_value(std::move(state)); });
        stream.running = false;
    });
    const auto state = result.get();
    if (state != "ok") Stop(stream);
    return state;
}

void Audio::Stop(Stream &stream) {
    if (stream.stop) SetEvent(stream.stop);
    if (stream.thread.joinable()) stream.thread.join();
    if (stream.stop) CloseHandle(std::exchange(stream.stop, nullptr));
    stream.running = false;
}

void Audio::OpenSpeaker() {
    const std::lock_guard lock(gate_);
    if (Start(speaker_, &Audio::RunSpeaker) != "ok") throw std::runtime_error("Windows could not open the speaker.");
}

std::string Audio::OpenMicrophone() {
    const std::lock_guard lock(gate_);
    return Start(microphone_, &Audio::RunMicrophone);
}

void Audio::CloseMicrophone() {
    const std::lock_guard lock(gate_);
    Stop(microphone_);
}

void Audio::CloseSpeaker() {
    const std::lock_guard lock(gate_);
    Stop(speaker_);
    playback_.Flush();
}

void Audio::Enqueue(const Bytes &pcm) {
    if (speaker_.running && !pcm.empty() && pcm.size() <= kMaxFrameBytes) playback_.Enqueue(pcm);
}

/** Plays until stopped. A removed or changed device moves the stream to the new default. */
void Audio::RunSpeaker(void *stop, std::function<void(std::string)> opened) {
    for (int failures = 0; failures < kReopenAttempts;) {
        const auto client = OpenClient(eRender);
        winrt::com_ptr<IAudioRenderClient> output;
        winrt::com_ptr<IAudioSessionControl> session;
        UINT32 capacity = 0;
        REFERENCE_TIME latency = 0;
        if (FAILED(client.result) || FAILED(client.audio->GetBufferSize(&capacity)) ||
            FAILED(client.audio->GetService(IID_PPV_ARGS(output.put()))) || FAILED(client.audio->Start())) {
            if (opened) return opened(FAILED(client.result) ? Describe(client.result) : "failed");
            failures++;
            if (WaitForSingleObject(stop, kReopenDelayMs) == WAIT_OBJECT_0) return;
            continue;
        }
        failures = 0;
        // The app's own microphone must not make Windows turn its speech down.
        if (SUCCEEDED(client.audio->GetService(IID_PPV_ARGS(session.put())))) {
            if (const auto control = session.try_as<IAudioSessionControl2>()) control->SetDuckingPreference(TRUE);
        }
        client.audio->GetStreamLatency(&latency);
        playback_.SetLatency(static_cast<double>(latency) / 1e7 + static_cast<double>(capacity) / kSampleRate);
        if (opened) std::exchange(opened, nullptr)("ok");
        const std::array<HANDLE, 2> waits{stop, client.ready.get()};
        ULONGLONG checked = GetTickCount64();
        while (true) {
            const DWORD woke = WaitForMultipleObjects(2, waits.data(), FALSE, kRouteCheckMs);
            if (woke == WAIT_OBJECT_0) {
                client.audio->Stop();
                return;
            }
            UINT32 waiting = 0;
            BYTE *data = nullptr;
            if (FAILED(client.audio->GetCurrentPadding(&waiting))) break;
            if (const UINT32 frames = capacity - waiting) {
                if (FAILED(output->GetBuffer(frames, &data))) break;
                playback_.Render(reinterpret_cast<int16_t *>(data), frames);
                output->ReleaseBuffer(frames, 0);
            }
            if (GetTickCount64() - checked < kRouteCheckMs) continue;
            checked = GetTickCount64();
            if (DeviceId(DefaultDevice(eRender).get()) != client.device) break;
        }
        client.audio->Stop();
    }
    const std::lock_guard lock(listeners_);
    if (interruption_) interruption_(true, false);
}

void Audio::RunMicrophone(void *stop, std::function<void(std::string)> opened) {
    Bytes frame;
    for (int failures = 0; failures < kReopenAttempts;) {
        const auto client = OpenClient(eCapture);
        winrt::com_ptr<IAudioCaptureClient> input;
        if (SUCCEEDED(client.result)) ReferenceSpeaker(client.audio.get());
        if (FAILED(client.result) || FAILED(client.audio->GetService(IID_PPV_ARGS(input.put()))) || FAILED(client.audio->Start())) {
            if (opened) return opened(FAILED(client.result) ? Describe(client.result) : "failed");
            failures++;
            if (WaitForSingleObject(stop, kReopenDelayMs) == WAIT_OBJECT_0) return;
            continue;
        }
        failures = 0;
        if (opened) std::exchange(opened, nullptr)("ok");
        const std::array<HANDLE, 2> waits{stop, client.ready.get()};
        ULONGLONG checked = GetTickCount64();
        bool lost = false;
        while (!lost) {
            if (WaitForMultipleObjects(2, waits.data(), FALSE, kRouteCheckMs) == WAIT_OBJECT_0) {
                client.audio->Stop();
                return;
            }
            UINT32 packet = 0;
            while (!(lost = FAILED(input->GetNextPacketSize(&packet))) && packet) {
                BYTE *data = nullptr;
                UINT32 frames = 0;
                DWORD flags = 0;
                if ((lost = FAILED(input->GetBuffer(&data, &frames, &flags, nullptr, nullptr)))) break;
                const size_t size = size_t{frames} * 2;
                if (flags & AUDCLNT_BUFFERFLAGS_SILENT) frame.insert(frame.end(), size, 0);
                else frame.insert(frame.end(), data, data + size);
                input->ReleaseBuffer(frames);
                while (frame.size() >= kCaptureFrames * 2) {
                    const Bytes chunk(frame.begin(), frame.begin() + kCaptureFrames * 2);
                    frame.erase(frame.begin(), frame.begin() + kCaptureFrames * 2);
                    const std::lock_guard lock(listeners_);
                    if (capture_) capture_(chunk);
                }
            }
            if (GetTickCount64() - checked < kRouteCheckMs) continue;
            checked = GetTickCount64();
            lost = lost || DeviceId(DefaultDevice(eCapture).get()) != client.device;
        }
        client.audio->Stop();
    }
    const std::lock_guard lock(listeners_);
    if (interruption_) interruption_(true, false);
}

std::optional<Bytes> DecodeSpeech(const Bytes &audio, const std::string &contentType) {
    if (audio.empty() || audio.size() > kMaxSpeechBytes || (contentType != "audio/wav" && contentType != "audio/mpeg")) return std::nullopt;
    // Windows editions without media features have no mfplat.dll, so it loads on first use.
    const HMODULE platform = LoadLibraryExW(L"mfplat.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    const HMODULE reading = LoadLibraryExW(L"mfreadwrite.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!platform || !reading || FAILED(MFStartup(MF_VERSION, MFSTARTUP_LITE))) return std::nullopt;
    const std::unique_ptr<void, void (*)(void *)> started(platform, [](void *) { MFShutdown(); });

    winrt::com_ptr<IStream> memory;
    memory.attach(SHCreateMemStream(audio.data(), static_cast<UINT>(audio.size())));
    winrt::com_ptr<IMFByteStream> bytes;
    winrt::com_ptr<IMFSourceReader> reader;
    winrt::com_ptr<IMFMediaType> type;
    constexpr DWORD stream = static_cast<DWORD>(MF_SOURCE_READER_FIRST_AUDIO_STREAM);
    if (!memory || FAILED(MFCreateMFByteStreamOnStream(memory.get(), bytes.put()))) return std::nullopt;
    if (const auto attributes = bytes.try_as<IMFAttributes>()) attributes->SetString(MF_BYTESTREAM_CONTENT_TYPE, Wide(contentType).c_str());
    if (FAILED(MFCreateSourceReaderFromByteStream(bytes.get(), nullptr, reader.put())) || FAILED(MFCreateMediaType(type.put()))) return std::nullopt;
    type->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Audio);
    type->SetGUID(MF_MT_SUBTYPE, MFAudioFormat_PCM);
    type->SetUINT32(MF_MT_AUDIO_NUM_CHANNELS, 1);
    type->SetUINT32(MF_MT_AUDIO_SAMPLES_PER_SECOND, kSampleRate);
    type->SetUINT32(MF_MT_AUDIO_BITS_PER_SAMPLE, 16);
    type->SetUINT32(MF_MT_AUDIO_BLOCK_ALIGNMENT, 2);
    type->SetUINT32(MF_MT_AUDIO_AVG_BYTES_PER_SECOND, kSampleRate * 2);
    if (FAILED(reader->SetCurrentMediaType(stream, nullptr, type.get()))) return std::nullopt;

    Bytes pcm;
    while (true) {
        winrt::com_ptr<IMFSample> sample;
        winrt::com_ptr<IMFMediaBuffer> buffer;
        DWORD flags = 0;
        BYTE *data = nullptr;
        DWORD size = 0;
        if (FAILED(reader->ReadSample(stream, 0, nullptr, &flags, nullptr, sample.put())) || (flags & MF_SOURCE_READERF_ERROR)) return std::nullopt;
        if (sample) {
            if (FAILED(sample->ConvertToContiguousBuffer(buffer.put())) || FAILED(buffer->Lock(&data, nullptr, &size))) return std::nullopt;
            const bool fits = pcm.size() + size <= kMaxSpeechBytes;
            if (fits) pcm.insert(pcm.end(), data, data + size);
            buffer->Unlock();
            if (!fits) return std::nullopt;
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) break;
    }
    if (pcm.empty() || pcm.size() % 2) return std::nullopt;
    return pcm;
}

} // namespace drover
