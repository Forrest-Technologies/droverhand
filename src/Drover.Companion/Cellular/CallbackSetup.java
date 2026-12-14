package com.forresttechnologies.drover.companion.cellular;

/** One local approval. A paused or replaced attempt cannot activate the service. */
final class CallbackSetup {
    interface Platform {
        void checkAudio() throws Exception;
        boolean hasAccess();
        void allowCallbacks() throws Exception;
    }

    enum Result { READY, CANCELLED, AUDIO_UNAVAILABLE, TELECOM_DENIED }

    // Removal by Shizuku tag can arrive after another setup binds.
    final String serviceTag = "drover-cellular-setup-" + java.util.UUID.randomUUID();
    private volatile boolean cancelled;

    void cancel() {
        cancelled = true;
    }

    Result check(Platform platform) {
        if (cancelled) return Result.CANCELLED;
        try {
            platform.checkAudio();
        } catch (Exception unsupported) {
            return Result.AUDIO_UNAVAILABLE;
        }
        try {
            if (cancelled) return Result.CANCELLED;
            if (!platform.hasAccess()) {
                if (cancelled) return Result.CANCELLED;
                platform.allowCallbacks();
            }
            if (cancelled) return Result.CANCELLED;
            return platform.hasAccess() ? Result.READY : Result.TELECOM_DENIED;
        } catch (Exception denied) {
            return Result.TELECOM_DENIED;
        }
    }
}
