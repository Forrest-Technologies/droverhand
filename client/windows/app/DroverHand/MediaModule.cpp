#include "pch.h"
#include "Audio.h"
#include "Host.h"
#include "Work.h"

namespace drover {

REACT_STRUCT(MediaSnapshot)
struct MediaSnapshot {
    REACT_FIELD(availability)
    std::string availability;
    REACT_FIELD(cancelsEcho)
    bool cancelsEcho = false;
    REACT_FIELD(reducedMotion)
    bool reducedMotion = false;
    REACT_FIELD(narrow)
    bool narrow = false;
    REACT_FIELD(playedMs)
    double playedMs = 0;
    REACT_FIELD(speakerOpen)
    bool speakerOpen = false;
    REACT_FIELD(microphoneOpen)
    bool microphoneOpen = false;
};

REACT_STRUCT(InterruptionEvent)
struct InterruptionEvent {
    REACT_FIELD(began)
    bool began = false;
    REACT_FIELD(canResume)
    bool canResume = false;
};

namespace {

constexpr char kSpeaker[] = "speaker";
constexpr char kSpeech[] = "speech";
constexpr char kUnplayable[] = "This audio could not be played.";
constexpr int kNarrowWidth = 560;

bool ReducedMotion() {
    BOOL animates = TRUE;
    SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, &animates, 0);
    return !animates;
}

bool Narrow() {
    RECT bounds{};
    const HWND window = Host::Shared().Window();
    return GetClientRect(window, &bounds) && MulDiv(bounds.right, USER_DEFAULT_SCREEN_DPI, static_cast<int>(GetDpiForWindow(window))) < kNarrowWidth;
}

} // namespace

/** The live face is an image view in JavaScript, so this module carries sound only. */
REACT_MODULE(MediaModule, L"DroverMedia")
struct MediaModule {
    REACT_INIT(Initialize)
    void Initialize(rn::ReactContext const &) noexcept {
        Audio::Shared().Listen([this](const Bytes &pcm) { captured(ToBase64(pcm.data(), pcm.size())); },
                               [this](bool began, bool canResume) { interrupted({began, canResume}); });
    }

    ~MediaModule() {
        auto &audio = Audio::Shared();
        audio.CloseMicrophone();
        audio.CloseSpeaker();
        audio.Listen(nullptr, nullptr);
    }

    REACT_SYNC_METHOD(Snapshot, L"snapshot")
    MediaSnapshot Snapshot() noexcept {
        auto &audio = Audio::Shared();
        return {audio.Availability(),
                audio.CancelsEcho(),
                ReducedMotion(),
                Narrow(),
                static_cast<double>(audio.PlayedMs()),
                audio.SpeakerOpen(),
                audio.MicrophoneOpen()};
    }

    REACT_SYNC_METHOD(PlayedMs, L"playedMs")
    double PlayedMs() noexcept { return static_cast<double>(Audio::Shared().PlayedMs()); }

    REACT_METHOD(Enqueue, L"enqueue")
    void Enqueue(std::string encoded) noexcept {
        if (const auto pcm = FromBase64(encoded)) Audio::Shared().Enqueue(*pcm);
    }

    REACT_METHOD(Flush, L"flush")
    void Flush() noexcept { Audio::Shared().Flush(); }

    REACT_METHOD(CloseSpeaker, L"closeSpeaker")
    void CloseSpeaker() noexcept { Audio::Shared().CloseSpeaker(); }

    REACT_METHOD(CloseMicrophone, L"closeMicrophone")
    void CloseMicrophone() noexcept { Audio::Shared().CloseMicrophone(); }

    REACT_METHOD(RequestMicrophone, L"requestMicrophone")
    void RequestMicrophone(rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, kSpeaker, "The microphone could not be opened.", [] { return Audio::Shared().Request(); });
    }

    REACT_METHOD(OpenSpeaker, L"openSpeaker")
    void OpenSpeaker(rn::ReactPromise<void> promise) noexcept {
        Answer(promise, kSpeaker, "Windows could not open the speaker.", [] { Audio::Shared().OpenSpeaker(); });
    }

    REACT_METHOD(OpenMicrophone, L"openMicrophone")
    void OpenMicrophone(rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, kSpeaker, "The microphone could not be opened.", [] { return Audio::Shared().OpenMicrophone(); });
    }

    REACT_METHOD(Decode, L"decodeSpeech")
    void Decode(std::string encoded, std::string contentType, rn::ReactPromise<std::string> promise) noexcept {
        Answer(promise, kSpeech, kUnplayable, [encoded = std::move(encoded), contentType = std::move(contentType)] {
            const auto audio = FromBase64(encoded);
            const auto pcm = audio ? DecodeSpeech(*audio, contentType) : std::nullopt;
            if (!pcm) throw std::runtime_error(kUnplayable);
            return ToBase64(pcm->data(), pcm->size());
        });
    }

    REACT_EVENT(captured, L"droverMediaCapture")
    std::function<void(std::string)> captured;
    REACT_EVENT(interrupted, L"droverMediaInterruption")
    std::function<void(InterruptionEvent)> interrupted;
};

} // namespace drover
