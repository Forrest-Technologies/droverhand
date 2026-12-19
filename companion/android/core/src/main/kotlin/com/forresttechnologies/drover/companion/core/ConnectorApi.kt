package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.util.Base64

/**
 * Connector client for the `/api/connector/` endpoints on the paired DroverHand server.
 * Handles pairing, short-lived bearer token refresh, state publication, job claiming,
 * heartbeats, result submission, and self-removal.
 */
class ConnectorApi(
    private val origin: String,
    private val http: OkHttpClient,
    private val store: ConnectorTokenStore,
    private val nowMillis: () -> Long = { System.currentTimeMillis() },
) {
    private val refreshMutex = Mutex()
    private var accessToken: String? = null
    private var accessExpiresAtMillis: Long = 0L

    companion object {
        const val REFRESH_MARGIN_MS: Long = 2 * 60 * 1000L
        private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()

        val wireJson: Json = Json {
            ignoreUnknownKeys = true
            encodeDefaults = true
            explicitNulls = false
        }

        suspend fun pair(
            origin: String,
            http: OkHttpClient,
            tokens: ConnectorTokenStore,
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
            val request = Request.Builder()
                .url("$safeOrigin/api/connector/pair")
                .post(payload.toRequestBody(JSON_MEDIA))
                .build()

            http.newCall(request).execute().use { response ->
                val bodyText = response.body?.string().orEmpty()
                if (!response.isSuccessful) {
                    val message = when (response.code) {
                        401 -> "That code is wrong or has run out. Add the computer again in DroverHand for a new one."
                        429 -> "Too many tries. Wait a minute, then try again."
                        400 -> problemTitle(bodyText) ?: "The server refused to pair this phone."
                        else -> "The server answered ${response.code}. Try again in a moment."
                    }
                    throw ConnectorRefusedException(message)
                }
                val paired = try {
                    wireJson.decodeFromString<PairedTokens>(bodyText)
                } catch (_: Exception) {
                    throw ConnectorRefusedException("The server's answer was not what a pairing returns.")
                }
                val credential = ConnectorCredential(
                    origin = safeOrigin,
                    refreshToken = paired.refreshToken,
                    connectorId = paired.connectorId,
                    connectorName = paired.connectorName,
                    accountName = paired.accountName,
                    spaceName = paired.spaceName,
                )
                tokens.save(credential)
                credential
            }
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
            send {
                Request.Builder()
                    .url("$origin/api/connector")
                    .delete()
            }.use { /* best-effort remote removal */ }
        } finally {
            accessToken = null
            accessExpiresAtMillis = 0L
            store.delete()
        }
    }

    suspend fun sendState(state: ConnectorStateRequest) {
        val body = wireJson.encodeToString(state)
        send {
            Request.Builder()
                .url("$origin/api/connector/state")
                .put(body.toRequestBody(JSON_MEDIA))
        }.use { response ->
            if (!response.isSuccessful) {
                val title = problemTitle(response.body?.string().orEmpty())
                throw ConnectorRefusedException(
                    title ?: "The server refused this phone's state (${response.code}).",
                )
            }
        }
    }

    suspend fun claim(): ConnectorJobAssignment? {
        send {
            Request.Builder()
                .url("$origin/api/connector/jobs/claim")
                .post("".toRequestBody(null))
        }.use { response ->
            if (response.code == 204) return null
            if (!response.isSuccessful) {
                throw ConnectorRefusedException("Job claim failed (${response.code}).")
            }
            val body = response.body?.string().orEmpty()
            if (body.isBlank()) return null
            return wireJson.decodeFromString<ConnectorJobAssignment>(body)
        }
    }

    suspend fun heartbeat(job: ConnectorJobAssignment): Boolean {
        val body = wireJson.encodeToString(ConnectorJobHeartbeatRequest(job.claimId))
        send {
            Request.Builder()
                .url("$origin/api/connector/jobs/${job.id}/heartbeat")
                .post(body.toRequestBody(JSON_MEDIA))
        }.use { response ->
            if (!response.isSuccessful) return false
            val text = response.body?.string().orEmpty()
            if (text.isBlank()) return true
            return !wireJson.decodeFromString<ConnectorJobHeartbeatResponse>(text).cancel
        }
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
        send {
            Request.Builder()
                .url("$origin/api/connector/jobs/${job.id}/result")
                .post(payload.toRequestBody(JSON_MEDIA))
        }.use { response ->
            if (!response.isSuccessful) {
                throw ConnectorRefusedException("Submitting job result failed (${response.code}).")
            }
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
        val request = Request.Builder()
            .url("$origin/api/connector/refresh")
            .post(payload.toRequestBody(JSON_MEDIA))
            .build()

        withContext(Dispatchers.IO) {
            http.newCall(request).execute().use { response ->
                val text = response.body?.string().orEmpty()
                if (response.code == 401 || response.code == 403) {
                    accessToken = null
                    accessExpiresAtMillis = 0L
                    throw ConnectorRemovedException()
                }
                if (!response.isSuccessful) {
                    throw ConnectorRefusedException("Token refresh failed (${response.code}).")
                }
                val refreshed = wireJson.decodeFromString<RefreshedTokens>(text)
                accessToken = refreshed.accessToken
                accessExpiresAtMillis = nowMillis() + (refreshed.expiresIn * 1000L)
                if (refreshed.refreshToken != credential.refreshToken) {
                    store.save(credential.copy(refreshToken = refreshed.refreshToken))
                }
            }
        }
    }

    private suspend fun send(buildRequest: () -> Request.Builder): Response {
        ensureFreshToken()
        for (attempt in 0..1) {
            val token = accessToken ?: throw ConnectorRemovedException()
            val request = buildRequest()
                .header("Authorization", "Bearer $token")
                .build()
            val response = withContext(Dispatchers.IO) {
                http.newCall(request).execute()
            }
            if (response.code != 401) {
                return response
            }
            response.close()
            if (attempt > 0) {
                accessToken = null
                accessExpiresAtMillis = 0L
                throw ConnectorRemovedException()
            }
            accessToken = null
            refresh()
        }
        throw ConnectorRemovedException()
    }
}
