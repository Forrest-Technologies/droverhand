package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Long-running outbound connector loop: publishes state, long-polls for jobs,
 * heartbeats active jobs, and backs off cleanly on transient network failures.
 */
class ConnectorLoop(
    private val api: ConnectorApi,
    private val stateProvider: suspend () -> ConnectorStateRequest,
    private val statePublisher: suspend (ConnectorStateRequest) -> Unit = { api.sendState(it) },
    private val executor: suspend (ConnectorJobAssignment) -> LocalJobOutcome,
    private val onStatusChange: (ConnectionStatus) -> Unit = {},
    private val onRemoved: suspend () -> Unit = {},
    private val heartbeatIntervalMs: Long = 15_000L,
    private val stateIntervalMs: Long = 30_000L,
    /** Takes the picture of the window after a step, or answers null when there may be none. */
    private val frame: suspend (ConnectorJobAssignment) -> ByteArray? = { null },
) {
    private var frameJob: Job? = null

    sealed class ConnectionStatus {
        data object Connecting : ConnectionStatus()
        data object Connected : ConnectionStatus()
        data class Backoff(val reason: String) : ConnectionStatus()
        data object Removed : ConnectionStatus()
        data object Stopped : ConnectionStatus()
    }

    suspend fun run(scope: CoroutineScope) {
        var backoffMs = 1_000L
        var lastStateSentAt = 0L
        onStatusChange(ConnectionStatus.Connecting)

        while (scope.isActive) {
            try {
                val now = System.currentTimeMillis()
                if (now - lastStateSentAt >= stateIntervalMs) {
                    statePublisher(stateProvider())
                    lastStateSentAt = now
                }
                onStatusChange(ConnectionStatus.Connected)
                backoffMs = 1_000L

                val job = api.claim() ?: continue
                // Not joined: a picture still on its way may not hold up the job.
                frameJob?.cancel()
                executeWithHeartbeat(scope, job)
            } catch (cancelled: CancellationException) {
                onStatusChange(ConnectionStatus.Stopped)
                throw cancelled
            } catch (_: ConnectorRemovedException) {
                onStatusChange(ConnectionStatus.Removed)
                onRemoved()
                return
            } catch (error: Exception) {
                onStatusChange(ConnectionStatus.Backoff(error.message ?: "Connection interrupted"))
                delay(backoffMs)
                backoffMs = (backoffMs * 2).coerceAtMost(30_000L)
            }
        }
        onStatusChange(ConnectionStatus.Stopped)
    }

    private suspend fun executeWithHeartbeat(scope: CoroutineScope, job: ConnectorJobAssignment) {
        var workJob: Job? = null
        val heartbeatJob = scope.launch {
            while (isActive) {
                delay(heartbeatIntervalMs)
                val keepGoing = try {
                    api.heartbeat(job)
                } catch (_: Exception) {
                    true
                }
                if (!keepGoing) {
                    workJob?.cancel()
                    return@launch
                }
            }
        }

        try {
            var outcome: LocalJobOutcome? = null
            workJob = scope.launch {
                outcome = executor(job)
            }
            workJob.join()
            outcome?.let {
                api.submitResult(job, it)
                if (ScreenFrames.wanted(job, it)) sendFrame(scope, job)
            }
        } finally {
            heartbeatJob.cancel()
        }
    }

    /** Runs beside the next claim. Whatever goes wrong with it is nobody's concern. */
    private fun sendFrame(scope: CoroutineScope, job: ConnectorJobAssignment) {
        frameJob = scope.launch {
            try {
                frame(job)?.takeIf { it.size in 1..ScreenFrames.MAX_BYTES }?.let { api.sendFrame(job, it) }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                // The person's conversation goes on without this picture.
            }
        }
    }
}
