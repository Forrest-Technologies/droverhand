package com.forresttechnologies.drover.react

interface UnifiedPushWakeListener {
    fun deliverWake(wake: UnifiedPushWake.Wake): Boolean
    fun deliverRotated()
    fun deliverGone()
}

/** Process-wide UnifiedPush wake meeting point. Holds at most one cold-start tap. */
class UnifiedPushWakeHub {
    private val lock = Any()
    private var listener: UnifiedPushWakeListener? = null
    private var pending: UnifiedPushWake.Wake? = null

    fun attach(next: UnifiedPushWakeListener) = synchronized(lock) { listener = next }

    fun detach(previous: UnifiedPushWakeListener) = synchronized(lock) {
        if (listener === previous) listener = null
    }

    fun tapped(wake: UnifiedPushWake.Wake) {
        val live = synchronized(lock) { listener }
        if (live?.deliverWake(wake) == true) return
        synchronized(lock) { pending = wake }
    }

    fun received(wake: UnifiedPushWake.Wake) {
        val live = synchronized(lock) { listener }
        live?.deliverWake(wake)
    }

    fun rotated() {
        val live = synchronized(lock) { listener }
        live?.deliverRotated()
    }

    fun gone() {
        val live = synchronized(lock) { listener }
        live?.deliverGone()
        synchronized(lock) { pending = null }
    }

    fun pendingWake(): Map<String, String> = synchronized(lock) {
        pending?.let { mapOf("kind" to it.kind, "thread" to it.thread, "user" to it.user) } ?: emptyMap()
    }

    fun clearPendingWake() = synchronized(lock) { pending = null }

    companion object {
        val shared = UnifiedPushWakeHub()
    }
}
