package com.forresttechnologies.drover.react

/** Receives wake and rotation events when JavaScript can take them. */
interface PushWakeListener {
    /** Returns false when JavaScript is not running, so the hub can keep the tap for later. */
    fun deliverWake(kind: String): Boolean

    fun deliverRotated()
}

/**
 * Process-wide meeting point between the messaging service, the activity, and the bridge
 * module. Holds at most one cold-start tap. Pure, so it is unit tested on the JVM.
 */
class PushWakeHub {
    private val lock = Any()
    private var listener: PushWakeListener? = null
    private var pendingKind: String? = null

    fun attach(next: PushWakeListener) = synchronized(lock) { listener = next }

    fun detach(previous: PushWakeListener) = synchronized(lock) {
        if (listener === previous) listener = null
    }

    /** A notification tap. Kept as the pending wake unless JavaScript took it live. */
    fun tapped(kind: String) {
        val live = synchronized(lock) { listener }
        if (live?.deliverWake(kind) == true) return
        synchronized(lock) { pendingKind = kind }
    }

    /** A wake that arrived while the app runs. Nothing is kept: the next launch refreshes anyway. */
    fun received(kind: String) {
        val live = synchronized(lock) { listener }
        live?.deliverWake(kind)
    }

    /** FCM rotated the token. A missed rotation is repaired by the shared client's restore sync. */
    fun rotated() {
        val live = synchronized(lock) { listener }
        live?.deliverRotated()
    }

    /** The data JavaScript reads at startup: `{ kind }`, or empty when there is no pending tap. */
    fun pendingWake(): Map<String, String> = synchronized(lock) {
        pendingKind?.let { mapOf(PushWake.KIND to it) } ?: emptyMap()
    }

    fun clearPendingWake() = synchronized(lock) { pendingKind = null }

    companion object {
        val shared = PushWakeHub()
    }
}
