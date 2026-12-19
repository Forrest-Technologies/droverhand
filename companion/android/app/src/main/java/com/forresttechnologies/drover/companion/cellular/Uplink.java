package com.forresttechnologies.drover.companion.cellular;

/** Policy for a single cellular transmit port. Never accept local or mirrored playback. */
final class Uplink {
    static final int READY = 1;
    static final int NO_PORT = 2;
    static final int WRONG_ROUTE = 3;
    static final int REDIRECT_REFUSED = 4;
    static final int ASSISTANT_READY = 5;

    static final int FRAME_BYTES = 960; // 20 ms of 24 kHz mono PCM16
    // Both route probes plus the 12-second media handshake, rounded up.
    // This is capacity only. Reads still request one frame at a time.
    static final int CAPTURE_BYTES = 13 * 50 * FRAME_BYTES;

    interface Probe {
        boolean routed();
        boolean writeSilence();
        void waitForRoute();
    }

    static boolean matches(int expected, int count, int actual, boolean telephonySink) {
        return expected > 0 && count == 1 && actual == expected && telephonySink;
    }

    // A streaming track can have no route until its first buffer plays.
    static boolean prime(Probe probe) {
        for (int attempt = 0; attempt < 30; attempt++) {
            if (probe.routed()) return true;
            if (!probe.writeSilence()) return false;
            probe.waitForRoute();
        }
        return probe.routed();
    }

    static String failure(int status) {
        if (status == READY || status == ASSISTANT_READY) return null;
        if (status == REDIRECT_REFUSED) return "Android did not switch the muted SIM call to redirect mode. AI calling stopped.";
        return status == NO_PORT
            ? "Android did not expose a cellular transmit device. AI calling stopped."
            : "Android could not route the AI voice exclusively to the SIM call. AI calling stopped.";
    }
}
