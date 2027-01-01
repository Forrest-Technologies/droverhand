package com.forresttechnologies.drover.react

import java.io.Closeable

/**
 * Holds at most one pasted image between the paste and the composer accepting it.
 * The composer gets a one-use ticket. Only the matching ticket takes the image; a newer paste,
 * a stale ticket, a session change or the timeout closes it, so nothing stays open unclaimed.
 */
class AndroidPasteSlot<T : Closeable> {
    private var ticket = 0
    private var pending: T? = null

    /** Returns the new ticket, or null while another paste still waits. The caller keeps ownership then. */
    @Synchronized
    fun offer(item: T): Int? {
        if (pending != null) return null
        pending = item
        ticket += 1
        return ticket
    }

    /** Hands the image to the one caller holding [ticket]. A second call with it finds nothing. */
    @Synchronized
    fun take(ticket: Int): T? {
        if (ticket != this.ticket) return null
        val item = pending
        pending = null
        return item
    }

    /** Closes the image when nobody claimed [ticket] in time. */
    @Synchronized
    fun expire(ticket: Int) {
        if (ticket != this.ticket) return
        clear()
    }

    @Synchronized
    fun clear() {
        val item = pending ?: return
        pending = null
        try {
            item.close()
        } catch (_: java.io.IOException) {
            // Nothing is left to release.
        }
    }
}
