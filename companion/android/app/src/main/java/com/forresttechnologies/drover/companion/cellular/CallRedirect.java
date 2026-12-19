package com.forresttechnologies.drover.companion.cellular;

/** One request owned by this call's Shizuku process. All access is under the audio state lock. */
final class CallRedirect {
    interface Platform {
        boolean inCall();
        boolean redirected();
        void request();
        void withdraw();
        void waitForMode();
    }

    private boolean requested;

    boolean acquire(Platform platform) {
        if (requested || !platform.inCall()) return false;
        requested = true;
        boolean confirmed = false;
        try {
            platform.request();
            for (int attempt = 0; attempt < 30; attempt++) {
                if (platform.redirected()) {
                    confirmed = true;
                    return true;
                }
                if (!platform.inCall()) return false;
                platform.waitForMode();
            }
            return false;
        } finally {
            if (!confirmed) release(platform);
        }
    }

    void release(Platform platform) {
        if (!requested) return;
        platform.withdraw();
        requested = false;
    }
}
