package com.forresttechnologies.drover.companion.core

/** The connector serializes jobs. Keep one conversation's targets between its actions only. */
class PhoneSession(private val nowMs: () -> Long = { System.nanoTime() / 1_000_000L }) {
    private var holder: String? = null
    private var lastUse = 0L
    private var controlled = false

    @Synchronized
    fun available(conversation: String): Boolean {
        expire()
        return holder == null || holder == conversation
    }

    /** True from a conversation's first use of an app until release or expiry, between its steps too. */
    @Synchronized
    fun controlling(): Boolean {
        expire()
        return controlled
    }

    /** True for the first action after release or expiry. Marks hold the phone without [control]. */
    @Synchronized
    fun begin(conversation: String, control: Boolean = true): Boolean {
        check(available(conversation))
        val fresh = holder == null
        controlled = controlled || control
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
        controlled = false
    }

    private fun expire() {
        if (nowMs() - lastUse >= 120_000L) release()
    }
}
