package com.forresttechnologies.drover.react

/**
 * One UnifiedPush registration. [endpoint] is the address messages arrive on.
 * [reported] is the address the server was last told. They differ after a
 * rotation until the shared client reports the new address.
 */
data class UnifiedPushRecord(
    val token: String,
    val distributor: String,
    val origin: String,
    val userId: String,
    val privateKey: String,
    val publicKey: String,
    val authSecret: String,
    val endpoint: String?,
    val reported: String? = null,
) {
    val hasUnreportedEndpoint: Boolean
        get() = endpoint != null && reported != endpoint

    fun store(): String =
        listOf(
            token,
            distributor,
            origin,
            userId,
            privateKey,
            publicKey,
            authSecret,
            endpoint.orEmpty(),
            reported.orEmpty(),
        ).joinToString("\n")

    override fun toString(): String = "UnifiedPushRecord"

    companion object {
        fun read(stored: String?): UnifiedPushRecord? {
            val parts = stored?.split('\n') ?: return null
            if (parts.size != 9) return null
            val token = parts[0]
            val distributor = parts[1]
            val origin = parts[2]
            val userId = parts[3]
            if (!UnifiedPushProtocol.isToken(token) || !UnifiedPushProtocol.isDistributorId(distributor)) {
                return null
            }
            if (origin.isBlank() || userId.isBlank()) return null
            if (parts[4].isBlank() || parts[5].isBlank() || parts[6].isBlank()) return null
            val endpoint = parts[7].ifEmpty { null }
            val reported = parts[8].ifEmpty { null }
            if (endpoint != null && !UnifiedPushProtocol.isEndpoint(endpoint)) return null
            if (reported != null && !UnifiedPushProtocol.isEndpoint(reported)) return null
            return UnifiedPushRecord(
                token = token,
                distributor = distributor,
                origin = origin,
                userId = userId,
                privateKey = parts[4],
                publicKey = parts[5],
                authSecret = parts[6],
                endpoint = endpoint,
                reported = reported,
            )
        }
    }
}
