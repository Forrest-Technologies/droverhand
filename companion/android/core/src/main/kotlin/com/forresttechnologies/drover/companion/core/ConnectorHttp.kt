package com.forresttechnologies.drover.companion.core

import okhttp3.OkHttpClient
import java.net.InetAddress
import java.net.URI
import java.util.concurrent.TimeUnit

/**
 * Validates the paired DroverHand server origin and constructs the connector's HTTP client.
 * Only HTTPS is accepted, except loopback HTTP for local development servers on the same device.
 */
object ConnectorHttp {
    const val NOT_SECURE_SENTENCE =
        "The server address must start with https://. Plain http:// works only for a server on this computer."

    const val INVALID_ADDRESS_SENTENCE =
        "That is not a server address. It looks like https://drover.example."

    data class CheckResult(val origin: String?, val refusal: String?)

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

    fun createClient(): OkHttpClient = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .build()
}
