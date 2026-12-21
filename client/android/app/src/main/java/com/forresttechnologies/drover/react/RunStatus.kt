package com.forresttechnologies.drover.react

internal enum class RunPhase { RUNNING, WAITING }

/** One mounted conversation owns the notice. Only the phase crosses into Android's UI. */
internal class RunStatus(
    private val post: (RunPhase) -> Boolean,
    private val cancel: () -> Unit,
) {
    private var owner: String? = null
    private var phase: RunPhase? = null

    @Synchronized
    fun show(runId: String, state: String) {
        require(isRunId(runId))
        val next = when (state) {
            "running" -> RunPhase.RUNNING
            "waiting" -> RunPhase.WAITING
            else -> throw IllegalArgumentException("Unknown run state.")
        }
        // Repeated renders must not renew the timeout or revive a dismissed notice.
        if (owner == runId && phase == next) return
        if (post(next)) {
            owner = runId
            phase = next
        } else if (owner != null) {
            clear()
        }
    }

    @Synchronized
    fun end(runId: String) {
        if (!isRunId(runId)) return
        if (owner == runId) clear()
    }

    @Synchronized
    fun clear() {
        // Also remove a notice left by a previous process, where the owner was lost.
        cancel()
        owner = null
        phase = null
    }

    companion object {
        private val uuid =
            Regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
        private const val EMPTY = "00000000-0000-0000-0000-000000000000"

        fun isRunId(runId: String): Boolean = uuid.matches(runId) && runId != EMPTY
    }
}
