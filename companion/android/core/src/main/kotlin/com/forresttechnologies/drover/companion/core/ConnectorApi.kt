package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.util.Base64
import java.net.URI
import java.io.DataInputStream
import java.io.OutputStream

/**
 * Connector client for the `/api/connector/` endpoints on the paired DroverHand server.
 * Handles pairing, short-lived bearer token refresh, state publication, job claiming,
 * heartbeats, result submission, and self-removal.
 */
class ConnectorApi(
    private val origin: String,
    private val store: ConnectorTokenStore,
    private val nowMillis: () -> Long = { System.currentTimeMillis() },
) {
    private val refreshMutex = Mutex()
    @Volatile private var accessToken: String? = null
    @Volatile private var accessExpiresAtMillis: Long = 0L

    companion object {
        const val REFRESH_MARGIN_MS: Long = 2 * 60 * 1000L

        /** The server's word that a job is no longer this phone's. Any other failure can pass. */
        private val JOB_GONE = setOf(404, 409, 410)

        val wireJson: Json = Json {
            ignoreUnknownKeys = true
            encodeDefaults = true
            explicitNulls = false
        }

        suspend fun pair(
            origin: String,
            code: String,
            name: String,
            version: String?,
        ): ConnectorCredential = withContext(Dispatchers.IO) {
            val checked = ConnectorHttp.check(origin)
            val safeOrigin = checked.origin ?: throw ConnectorRefusedException(
                checked.refusal ?: ConnectorHttp.INVALID_ADDRESS_SENTENCE,
            )
            val payload = wireJson.encodeToString(
                PairConnectorRequest(
                    code = code.trim().uppercase(),
                    name = name.trim().ifEmpty { "Android phone" },
                    platform = "android",
                    version = version,
                ),
            )
            val response = ConnectorHttp.request("POST", "$safeOrigin/api/connector/pair", payload)
            if (!response.isSuccessful) {
                val message = when (response.code) {
                    401 -> "That code is wrong or has run out. Add the computer again in DroverHand for a new one."
                    429 -> "Too many tries. Wait a minute, then try again."
                    400 -> problemTitle(response.body) ?: "The server refused to pair this phone."
                    else -> "The server answered ${response.code}. Try again in a moment."
                }
                throw ConnectorRefusedException(message)
            }
            val paired = try {
                wireJson.decodeFromString<PairedTokens>(response.body)
            } catch (_: Exception) {
                throw ConnectorRefusedException("The server's answer was not what a pairing returns.")
            }
            ConnectorCredential(
                origin = safeOrigin,
                refreshToken = paired.refreshToken,
                connectorId = paired.connectorId,
                connectorName = paired.connectorName,
                accountName = paired.accountName,
                spaceName = paired.spaceName,
            )
        }

        private fun problemTitle(bodyText: String): String? {
            if (bodyText.isBlank()) return null
            return try {
                val obj = wireJson.parseToJsonElement(bodyText).jsonObject
                obj["title"]?.jsonPrimitive?.content ?: obj["detail"]?.jsonPrimitive?.content
            } catch (_: Exception) {
                null
            }
        }
    }

    suspend fun removeSelf() {
        try {
            send("DELETE", "/api/connector")
        } finally {
            clearToken()
            store.delete()
        }
    }

    suspend fun sendState(state: ConnectorStateRequest) {
        val body = wireJson.encodeToString(state)
        val response = send("PUT", "/api/connector/state", body)
        if (!response.isSuccessful) {
            val title = problemTitle(response.body)
            throw ConnectorRefusedException(
                title ?: "The server refused this phone's state (${response.code}).",
            )
        }
    }

    suspend fun pollCellular(poll: CellularPoll): CellularOffer? {
        require(origin.startsWith("https://"))
        val response = send("POST", "/api/connector/cellular/v1/poll", wireJson.encodeToString(poll))
        if (response.code == 204) return null
        if (response.code != 200) throw ConnectorRefusedException("SIM call polling failed.")
        return wireJson.decodeFromString<CellularOffer>(response.body)
    }

    suspend fun runCellular(
        offer: CellularOffer,
        poll: CellularPoll,
        input: DataInputStream,
        output: OutputStream,
        authorized: () -> Boolean,
        shutdown: () -> Unit,
    ) {
        require(origin.startsWith("https://") && ConnectorHttp.check(origin).origin == origin)
        suspend fun paired(): Boolean {
            val current = store.load() ?: return false
            return current.origin == origin && current.connectorId == offer.connectorId && authorized()
        }
        check(paired())
        // Use the token from the just-completed long poll, which already renewed it if needed.
        // A token refresh rotates the connector stamp. The server checks that stamp every
        // two seconds and would terminate a healthy call if the job loop rotated it mid-call.
        refreshMutex.withLock {
            val token = accessToken ?: throw ConnectorRemovedException()
            val headers = mapOf(
                "Authorization" to "Bearer $token",
                "Drover-Prior-Consent" to if (poll.askBeforeContinuing) "ask" else "confirmed",
                "Drover-Announce-As-Ai" to if (poll.announceAsAi) "on" else "off",
            )
            val uri = URI("wss://" + URI(origin).rawAuthority + "/api/connector/cellular/v1/call")
            CellularSocket(uri, headers).runCall(wireJson.encodeToString(offer), input, output, ::paired, shutdown)
        }
    }

    suspend fun claim(): ConnectorJobAssignment? {
        val response = send("POST", "/api/connector/jobs/claim", "")
        if (response.code == 204) return null
        if (!response.isSuccessful) {
            throw ConnectorRefusedException("Job claim failed (${response.code}).")
        }
        if (response.body.isBlank()) return null
        return wireJson.decodeFromString<ConnectorJobAssignment>(response.body)
    }

    /** False only when the server says that the job is over. Throws when it says nothing certain. */
    suspend fun heartbeat(job: ConnectorJobAssignment): Boolean {
        val body = wireJson.encodeToString(ConnectorJobHeartbeatRequest(job.claimId))
        val response = send("POST", "/api/connector/jobs/${job.id}/heartbeat", body)
        if (response.code in JOB_GONE) return false
        if (!response.isSuccessful) throw ConnectorRefusedException("Job heartbeat failed (${response.code}).")
        if (response.body.isBlank()) return true
        return !wireJson.decodeFromString<ConnectorJobHeartbeatResponse>(response.body).cancel
    }

    /** False when the server says that the job is over, so nobody waits for its result. */
    suspend fun submitResult(job: ConnectorJobAssignment, outcome: LocalJobOutcome): Boolean {
        val pictureBase64 = outcome.pictureBytes?.let { Base64.getEncoder().encodeToString(it) }
        val payload = wireJson.encodeToString(
            ConnectorJobResultRequest(
                claimId = job.claimId,
                result = outcome.result,
                isError = outcome.isError,
                picture = pictureBase64,
            ),
        )
        val response = send("POST", "/api/connector/jobs/${job.id}/result", payload)
        if (response.code in JOB_GONE) return false
        if (!response.isSuccessful) {
            throw ConnectorRefusedException("Submitting job result failed (${response.code}).")
        }
        return true
    }

    /**
     * Sends the picture of a step for the person's own conversation. One try with the token at hand:
     * a picture is not worth renewing a token, or finding out here that the phone was removed.
     */
    suspend fun sendFrame(job: ConnectorJobAssignment, picture: ByteArray) {
        val token = accessToken?.takeIf { nowMillis() < accessExpiresAtMillis } ?: return
        withContext(Dispatchers.IO) {
            val payload = wireJson.encodeToString(
                ConnectorJobFrameRequest(job.claimId, Base64.getEncoder().encodeToString(picture)),
            )
            ConnectorHttp.request("POST", "$origin/api/connector/jobs/${job.id}/frame", payload, token)
        }
    }

    private suspend fun ensureFreshToken() {
        val token = accessToken
        if (token != null && nowMillis() + REFRESH_MARGIN_MS < accessExpiresAtMillis) return
        refresh()
    }

    private suspend fun refresh() = refreshMutex.withLock {
        val existing = accessToken
        if (existing != null && nowMillis() + REFRESH_MARGIN_MS < accessExpiresAtMillis) {
            return@withLock
        }
        // The server replaces the old token as it answers. Stopping before the new one is kept would
        // leave the phone with a token that the server no longer knows.
        withContext(NonCancellable) { exchangeToken() }
    }

    private suspend fun exchangeToken() {
        val credential = store.load() ?: throw ConnectorRemovedException()
        val payload = wireJson.encodeToString(ConnectorRefreshRequest(credential.refreshToken))
        val response = withContext(Dispatchers.IO) {
            ConnectorHttp.request("POST", "$origin/api/connector/refresh", payload)
        }
        if (response.code == 401) {
            clearToken()
            throw ConnectorRemovedException()
        }
        if (!response.isSuccessful) {
            throw ConnectorRefusedException("Token refresh failed (${response.code}).")
        }
        val refreshed = wireJson.decodeFromString<RefreshedTokens>(response.body)
        if (refreshed.refreshToken != credential.refreshToken) {
            store.save(credential.copy(refreshToken = refreshed.refreshToken))
        }
        accessToken = refreshed.accessToken
        accessExpiresAtMillis = nowMillis() + (refreshed.expiresIn * 1000L)
    }

    private suspend fun send(
        method: String,
        path: String,
        body: String? = null,
    ): ConnectorHttp.Response {
        ensureFreshToken()
        for (attempt in 0..1) {
            val token = accessToken ?: throw ConnectorRemovedException()
            val response = withContext(Dispatchers.IO) {
                ConnectorHttp.request(method, "$origin$path", body, token)
            }
            if (response.code != 401) return response
            // Another request may have renewed the token meanwhile, which ends the one used here.
            if (accessToken == token) clearToken()
            if (attempt == 0) refresh()
        }
        // The refresh just worked, so the server still knows this phone.
        throw ConnectorRefusedException("The server did not take this phone's new token.")
    }

    private fun clearToken() {
        accessToken = null
        accessExpiresAtMillis = 0L
    }
}

/**
 * One [ConnectorApi] for each pairing. Two would each renew the token, and the one that comes with a
 * token the other already used would take the phone for removed.
 */
class ConnectorClients(private val store: ConnectorTokenStore) {
    private var pairing: Pair<String, String>? = null
    private var api: ConnectorApi? = null

    @Synchronized
    fun of(credential: ConnectorCredential): ConnectorApi {
        val wanted = credential.origin to credential.connectorId
        api?.takeIf { pairing == wanted }?.let { return it }
        pairing = wanted
        return ConnectorApi(credential.origin, store).also { api = it }
    }
}
