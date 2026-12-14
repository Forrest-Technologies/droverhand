package com.forresttechnologies.drover.companion.cellular;

/** One local approval. A paused or replaced attempt cannot activate the service. */
final class CallbackSetup {
    interface Platform {
        void checkAudio() throws Exception;
        boolean hasAccess();
        void allowCallbacks() throws Exception;
    }

    enum Result { READY, CANCELLED, AUDIO_UNAVAILABLE, TELECOM_DENIED }

    // Only fixed event names and relative timings may leave this attempt.
    enum Event {
        LIST_ACCOUNTS, MATCH_SUBSCRIPTION, CHECK_ACTIVE_SIM, NO_VOICE_SIM, SIM_SELECTED, RECHECK_SIM,
        AUTHENTICATED, BIND_REQUESTED, BIND_RETURNED, BIND_REFUSED, BINDER_CONNECTED, BINDER_LOST,
        AUDIO_CHECK, AUDIO_READY, TELECOM_CHECK, TELECOM_REQUEST, TELECOM_VERIFY, RETRY, TIMEOUT,
        ACCESS_DENIED, UNSUPPORTED, CHECK_FAILED, READY
    }

    static final class Trace {
        private final long start = System.nanoTime();
        private final StringBuilder events = new StringBuilder();

        synchronized void add(Event event) {
            if (events.length() < 1024) {
                events.append((System.nanoTime() - start) / 1_000_000).append(" ms ").append(event).append('\n');
            }
        }

        synchronized String report(int api) {
            return "Companion SIM setup • Android API " + api + "\n" + events;
        }
    }

    final Trace trace;

    CallbackSetup() {
        this(new Trace());
    }

    CallbackSetup(Trace trace) {
        this.trace = trace;
    }

    void failure(Exception problem) {
        trace.add(problem instanceof SecurityException ? Event.ACCESS_DENIED
            : problem instanceof UnsupportedOperationException ? Event.UNSUPPORTED : Event.CHECK_FAILED);
    }

    enum Stage {
        CONNECTING("Connecting to Shizuku…", "The Shizuku service did not connect. Restart Shizuku and try again."),
        AUDIO("Checking two-way call audio…", "Android did not finish checking two-way call audio. Restart Shizuku and try again."),
        TELECOM("Checking Android call access…", "Android did not finish checking call access. Check phone permissions and try again.");

        final String progress;
        final String timeout;

        Stage(String progress, String timeout) {
            this.progress = progress;
            this.timeout = timeout;
        }
    }

    private volatile Stage stage = Stage.CONNECTING;

    Stage stage() {
        return stage;
    }

    boolean mayRetry(boolean retried) {
        return !cancelled && !retried && stage == Stage.CONNECTING;
    }

    // Removal by Shizuku tag can arrive after another setup binds.
    final String serviceTag = "drover-cellular-setup-" + java.util.UUID.randomUUID();
    private volatile boolean cancelled;

    void cancel() {
        cancelled = true;
    }

    Result check(Platform platform) {
        if (cancelled) return Result.CANCELLED;
        try {
            stage = Stage.AUDIO;
            trace.add(Event.AUDIO_CHECK);
            platform.checkAudio();
            trace.add(Event.AUDIO_READY);
        } catch (Exception unsupported) {
            failure(unsupported);
            return Result.AUDIO_UNAVAILABLE;
        }
        try {
            if (cancelled) return Result.CANCELLED;
            stage = Stage.TELECOM;
            trace.add(Event.TELECOM_CHECK);
            if (!platform.hasAccess()) {
                if (cancelled) return Result.CANCELLED;
                trace.add(Event.TELECOM_REQUEST);
                platform.allowCallbacks();
            }
            if (cancelled) return Result.CANCELLED;
            trace.add(Event.TELECOM_VERIFY);
            return platform.hasAccess() ? Result.READY : Result.TELECOM_DENIED;
        } catch (Exception denied) {
            failure(denied);
            return Result.TELECOM_DENIED;
        }
    }
}
