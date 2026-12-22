package com.forresttechnologies.drover.companion.core

import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.URI

/**
 * Validates the paired DroverHand server origin and performs the connector's small,
 * cookie-less JSON requests. `HttpURLConnection` keeps the shipped APK free of the
 * MPL-2.0 Public Suffix List that OkHttp bundles for cookie handling.
 */
object ConnectorHttp {
    const val NOT_SECURE_SENTENCE =
        "The server address must start with https://. Plain http:// works only for a server on this computer."

    const val INVALID_ADDRESS_SENTENCE =
        "That is not a server address. It looks like https://drover.example."

    private const val CONNECT_TIMEOUT_MS = 15_000
    private const val READ_TIMEOUT_MS = 45_000

    data class CheckResult(val origin: String?, val refusal: String?)

    data class Response(val code: Int, val body: String) {
        val isSuccessful: Boolean get() = code in 200..299
    }

    fun check(address: String): CheckResult {
        val trimmed = address.trim()
        if (trimmed.isEmpty()) return CheckResult(null, INVALID_ADDRESS_SENTENCE)
        val parsed = try {
            URI(trimmed)
        } catch (_: Exception) {
            return CheckResult(null, INVALID_ADDRESS_SENTENCE)
        }
        val scheme = parsed.scheme?.lowercase() ?: return CheckResult(null, INVALID_ADDRESS_SENTENCE)
        if (scheme != "https" && scheme != "http") {
            return CheckResult(null, INVALID_ADDRESS_SENTENCE)
        }
        val host = parsed.host?.takeIf { it.isNotBlank() } ?: return CheckResult(null, INVALID_ADDRESS_SENTENCE)
        if (!parsed.userInfo.isNullOrEmpty()) {
            return CheckResult(null, INVALID_ADDRESS_SENTENCE)
        }
        if (scheme == "http" && !isLoopbackHost(host)) {
            return CheckResult(null, NOT_SECURE_SENTENCE)
        }
        val portPart = when {
            parsed.port == -1 -> ""
            scheme == "https" && parsed.port == 443 -> ""
            scheme == "http" && parsed.port == 80 -> ""
            else -> ":${parsed.port}"
        }
        val formattedHost = if (host.contains(':') && !host.startsWith('[')) "[$host]" else host
        return CheckResult("$scheme://$formattedHost$portPart", null)
    }

    fun isLoopbackHost(host: String): Boolean {
        val clean = host.trim().lowercase().removePrefix("[").removeSuffix("]")
        if (clean == "localhost" || clean == "127.0.0.1" || clean == "::1") return true
        return try {
            InetAddress.getByName(clean).isLoopbackAddress
        } catch (_: Exception) {
            false
        }
    }

    fun request(
        method: String,
        url: String,
        body: String? = null,
        token: String? = null,
    ): Response {
        val connection = URI(url).toURL().openConnection() as HttpURLConnection
        var answered = false
        try {
            connection.requestMethod = method
            connection.instanceFollowRedirects = false
            connection.useCaches = false
            connection.connectTimeout = CONNECT_TIMEOUT_MS
            connection.readTimeout = READ_TIMEOUT_MS
            connection.setRequestProperty("User-Agent", "DroverHand-Companion")
            connection.setRequestProperty("Accept", "application/json")
            if (token != null) connection.setRequestProperty("Authorization", "Bearer $token")
            if (body != null) {
                val bytes = body.toByteArray(Charsets.UTF_8)
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.setFixedLengthStreamingMode(bytes.size)
                connection.outputStream.use { it.write(bytes) }
            }
            val code = connection.responseCode
            val stream = if (code in 200..299) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            answered = true
            return Response(code, text)
        } finally {
            // An answer read to its end leaves the connection open for the next request, which saves
            // a new TLS handshake on every claim and every result.
            if (!answered) connection.disconnect()
        }
    }
}
