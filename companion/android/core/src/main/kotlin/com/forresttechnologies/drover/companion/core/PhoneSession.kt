package com.forresttechnologies.drover.companion.core

/** The connector serializes jobs. Keep one conversation's targets between its actions only. */
class PhoneSession(private val nowMs: () -> Long = { System.nanoTime() / 1_000_000L }) {
    private var holder: String? = null
    private var lastUse = 0L

    @Synchronized
    fun available(conversation: String): Boolean {
        if (nowMs() - lastUse >= 120_000L) holder = null
        return holder == null || holder == conversation
    }

    /** True for the first action after release or expiry. */
    @Synchronized
    fun begin(conversation: String): Boolean {
        check(available(conversation))
        val fresh = holder == null
        holder = conversation
        lastUse = nowMs()
        return fresh
    }

    @Synchronized
    fun finish(conversation: String) {
        if (holder == conversation) lastUse = nowMs()
    }

    @Synchronized
    fun release() {
        holder = null
    }
}
