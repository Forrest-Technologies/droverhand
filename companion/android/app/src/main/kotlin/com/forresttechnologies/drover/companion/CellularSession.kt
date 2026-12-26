package com.forresttechnologies.drover.companion

import android.content.Context
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.system.Os
import android.system.OsConstants
import com.forresttechnologies.drover.companion.cellular.CellularCalls
import com.forresttechnologies.drover.companion.core.CellularOffer
import com.forresttechnologies.drover.companion.core.CellularPoll
import com.forresttechnologies.drover.companion.core.ConnectorApi
import com.forresttechnologies.drover.companion.core.ConnectorCredential
import com.forresttechnologies.drover.companion.core.ConnectorRemovedException
import com.forresttechnologies.drover.companion.core.simSetup
import com.forresttechnologies.drover.companion.core.takesCalls
import java.io.DataInputStream
import java.io.FileInputStream
import java.io.FileOutputStream
import java.time.Instant
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.encodeToString

/** One sequential consumer per paired connector. Only a server-authorized offer can release dial. */
internal class CellularSession(
    private val context: Context,
    private val api: ConnectorApi,
    private val credential: ConnectorCredential,
    private val state: StateFlow<CompanionUiState>,
    private val status: (String?) -> Unit,
) {
    private val preferences = context.getSharedPreferences("cellular-calling", Context.MODE_PRIVATE)

    private fun session(): String? {
        val current = state.value
        if (current.simPaused || current.cellularSetupInProgress || current.credential != credential) return null
        return CellularCalls.session(context)
    }

    suspend fun run() {
        if (Build.VERSION.SDK_INT < 36) return
        while (currentCoroutineContext().isActive) {
            state.first {
                simSetup(
                    Build.VERSION.SDK_INT, it.cellularSetupInProgress, it.cellularEnabled, it.simPaused, it.cellularConfigured,
                ).takesCalls
            }
            val started = SystemClock.elapsedRealtime()
            try {
                val session = session()
                if (session == null) {
                    delay(3_000)
                    continue
                }
                val settings = state.value.settings
                val poll = CellularPoll(Build.FINGERPRINT, session, settings.askBeforeContinuing, settings.announceAsAi)
                val offer = api.pollCellular(poll)
                currentCoroutineContext().ensureActive()
                status(null)
                if (offer != null && session() == session) {
                    val remaining = offer.remainingMillis(credential.connectorId, poll.build, Instant.now())
                    // Reserve before touching Telecom. Never replay a request after a dropped socket or restart.
                    if (preferences.getString("last-bot-request", null) != offer.requestId) {
                        check(preferences.edit().putString("last-bot-request", offer.requestId).commit())
                        withTimeout(remaining) { handle(offer, poll) }
                    }
                }
                if (SystemClock.elapsedRealtime() - started < 1_000) delay(5_000)
            } catch (_: ConnectorRemovedException) {
                return
            } catch (_: Exception) {
                currentCoroutineContext().ensureActive()
                status("The SIM call connection was interrupted. Companion will reconnect automatically.")
                delay(5_000)
            }
        }
    }

    private suspend fun handle(offer: CellularOffer, poll: CellularPoll) = coroutineScope {
        val (local, remote) = ParcelFileDescriptor.createSocketPair()
        val input = DataInputStream(FileInputStream(local.fileDescriptor))
        val output = FileOutputStream(local.fileDescriptor)
        fun shutdown() {
            runCatching { Os.shutdown(local.fileDescriptor, OsConstants.SHUT_RDWR) }
        }
        try {
            CellularCalls.confirm(context, ConnectorApi.wireJson.encodeToString(offer), remote)
            val accepted = async(Dispatchers.IO) { input.readUnsignedByte() }
            check(withTimeout(15_000) { accepted.await() } == 1)
            api.runCellular(offer, poll, input, output, {
                val settings = state.value.settings
                session() == poll.session && poll.askBeforeContinuing == settings.askBeforeContinuing &&
                    poll.announceAsAi == settings.announceAsAi
            }, ::shutdown)
        } finally {
            shutdown()
            local.close()
            remote.close()
        }
    }
}
