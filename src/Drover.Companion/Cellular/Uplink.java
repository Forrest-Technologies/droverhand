package com.forresttechnologies.drover.companion.cellular;

/** Policy for a single cellular transmit port. Never accept local or mirrored playback. */
final class Uplink {
    static final int READY = 1;
    static final int NO_PORT = 2;
    static final int WRONG_ROUTE = 3;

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
        if (status == READY) return null;
        return status == NO_PORT
            ? "Android did not expose a cellular transmit device. AI calling stopped."
            : "Android could not route the AI voice exclusively to the SIM call. AI calling stopped.";
    }
}
