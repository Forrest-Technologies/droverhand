package com.forresttechnologies.drover.react

import java.net.URI

/**
 * UnifiedPush connector checks that do not need a device. Installed distributor
 * packages are chosen by the person; this host never picks one on its own and
 * never treats its own package as a distributor.
 */
object UnifiedPushProtocol {
    const val MESSAGE = "org.unifiedpush.android.connector.MESSAGE"
    const val NEW_ENDPOINT = "org.unifiedpush.android.connector.NEW_ENDPOINT"
    const val UNREGISTERED = "org.unifiedpush.android.connector.UNREGISTERED"
    const val TEMP_UNAVAILABLE = "org.unifiedpush.android.connector.TEMP_UNAVAILABLE"
    const val REGISTRATION_FAILED = "org.unifiedpush.android.connector.REGISTRATION_FAILED"
    const val REGISTER = "org.unifiedpush.android.distributor.REGISTER"
    const val UNREGISTER = "org.unifiedpush.android.distributor.UNREGISTER"
    const val MESSAGE_ACK = "org.unifiedpush.android.distributor.MESSAGE_ACK"

    private val packageName = Regex("^[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z][A-Za-z0-9_]*)+$")
    private val tokenPattern = Regex("^[A-Za-z0-9_-]{16,128}$")

    data class Distributor(val id: String, val name: String)

    fun isDistributorId(value: String?): Boolean =
        value != null && value.length in 3..256 && packageName.matches(value)

    fun isToken(value: String?): Boolean = value != null && tokenPattern.matches(value)

    fun isEndpoint(value: String?): Boolean {
        if (value.isNullOrEmpty() || value.length > 1000 || value.contains('\n') || value.contains('\r')) {
            return false
        }
        return try {
            val address = URI(value)
            address.scheme == "https" &&
                !address.host.isNullOrBlank() &&
                address.userInfo.isNullOrEmpty() &&
                address.fragment.isNullOrEmpty()
        } catch (_: Exception) {
            false
        }
    }

    fun installed(
        found: List<Distributor>,
        ownPackage: String,
    ): List<Distributor> =
        found
            .filter { isDistributorId(it.id) && it.id != ownPackage }
            .distinctBy { it.id }
            .sortedBy { it.name.lowercase() }

    fun acceptsSender(savedDistributor: String, sender: String?): Boolean =
        sender == null || sender == savedDistributor

    fun displayName(raw: String?, fallback: String): String {
        val cleaned = raw.orEmpty().filter { !it.isISOControl() }.trim()
        if (cleaned.isEmpty()) return fallback
        return if (cleaned.length <= 80) cleaned else cleaned.take(80)
    }
}
