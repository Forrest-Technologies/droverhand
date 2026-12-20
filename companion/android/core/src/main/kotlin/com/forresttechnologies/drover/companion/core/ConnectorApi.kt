package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.util.Base64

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
    private var accessToken: String? = null
    private var accessExpiresAtMillis: Long = 0L

    companion object {
        const val REFRESH_MARGIN_MS: Long = 2 * 60 * 1000L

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

    suspend fun claim(): ConnectorJobAssignment? {
        val response = send("POST", "/api/connector/jobs/claim", "")
        if (response.code == 204) return null
        if (!response.isSuccessful) {
            throw ConnectorRefusedException("Job claim failed (${response.code}).")
        }
        if (response.body.isBlank()) return null
        return wireJson.decodeFromString<ConnectorJobAssignment>(response.body)
    }

    suspend fun heartbeat(job: ConnectorJobAssignment): Boolean {
        val body = wireJson.encodeToString(ConnectorJobHeartbeatRequest(job.claimId))
        val response = send("POST", "/api/connector/jobs/${job.id}/heartbeat", body)
        if (!response.isSuccessful) return false
        if (response.body.isBlank()) return true
        return !wireJson.decodeFromString<ConnectorJobHeartbeatResponse>(response.body).cancel
    }

    suspend fun submitResult(job: ConnectorJobAssignment, outcome: LocalJobOutcome) {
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
        if (!response.isSuccessful) {
            throw ConnectorRefusedException("Submitting job result failed (${response.code}).")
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
        val credential = store.load() ?: throw ConnectorRemovedException()
        val payload = wireJson.encodeToString(ConnectorRefreshRequest(credential.refreshToken))
        val response = withContext(Dispatchers.IO) {
            ConnectorHttp.request("POST", "$origin/api/connector/refresh", payload)
        }
        if (response.code == 401 || response.code == 403) {
            clearToken()
            throw ConnectorRemovedException()
        }
        if (!response.isSuccessful) {
            throw ConnectorRefusedException("Token refresh failed (${response.code}).")
        }
        val refreshed = wireJson.decodeFromString<RefreshedTokens>(response.body)
        accessToken = refreshed.accessToken
        accessExpiresAtMillis = nowMillis() + (refreshed.expiresIn * 1000L)
        if (refreshed.refreshToken != credential.refreshToken) {
            store.save(credential.copy(refreshToken = refreshed.refreshToken))
        }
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
            if (attempt > 0) {
                clearToken()
                throw ConnectorRemovedException()
            }
            clearToken()
            refresh()
        }
        throw ConnectorRemovedException()
    }

    private fun clearToken() {
        accessToken = null
        accessExpiresAtMillis = 0L
    }
}
