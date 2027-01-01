package com.forresttechnologies.drover.react

/** A cold launch is drained by the first take. Later offers share one wake until drained. */
internal class PendingShare<T : Any> {
    private var pending: T? = null
    private var listening = false
    private var accepting = true

    @Synchronized
    fun offer(value: T, wake: () -> Unit) {
        if (!accepting) return
        val notify = listening && pending == null
        pending = value
        if (notify) wake()
    }

    @Synchronized
    fun take(): T? {
        accepting = true
        listening = true
        return pending.also { pending = null }
    }

    @Synchronized
    fun reset() {
        accepting = false
        pending = null
    }
}
