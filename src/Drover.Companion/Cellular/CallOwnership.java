package com.forresttechnologies.drover.companion.cellular;

import java.util.List;

/** Only a still-owned platform object can be disconnected, even if another call is waiting. */
final class CallOwnership {
    private CallOwnership() {}

    static <T> boolean mayDisconnect(T owned, List<T> calls, boolean identityStillMatches) {
        if (owned == null || !identityStillMatches) return false;
        for (T call : calls) {
            if (owned == call) return true;
        }
        return false;
    }
}
