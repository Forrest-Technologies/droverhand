package com.forresttechnologies.drover.companion.cellular;

import java.util.List;

/** Only a still-owned platform object can be disconnected, even if another call is waiting. */
final class CallOwnership {
    private CallOwnership() {}

    // The held call can already have left Telecom's live list when its final callback arrives.
    static boolean completed(boolean active, boolean wroteAudio, boolean remote, boolean local, boolean agentEnding) {
        return active && wroteAudio && (remote || (local && agentEnding));
    }

    static <T> boolean mayDisconnect(T owned, List<T> calls, boolean identityStillMatches) {
        if (owned == null || !identityStillMatches) return false;
        for (T call : calls) {
            if (owned == call) return true;
        }
        return false;
    }
}
