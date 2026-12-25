package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

object ConnectorLimits {
    const val MAX_FILE_BYTES: Int = 1024 * 1024
    const val MAX_LIST_ENTRIES: Int = 1000
    const val MAX_PATH_CHARACTERS: Int = 1024
    const val MAX_NOTIFICATIONS: Int = 50
    const val MAX_NOTIFICATION_CHARACTERS: Int = 500
    const val MAX_TREE_NODES: Int = 4000
    const val MAX_NODE_TEXT_CHARACTERS: Int = 1000
    const val DEFAULT_PICTURE_SIDE: Int = 1280
    const val MIN_PICTURE_SIDE: Int = 256
    const val MAX_PICTURE_SIDE: Int = 1280
    const val MAX_SCREEN_ID_CHARACTERS: Int = 256
    const val MAX_TYPED_CHARACTERS: Int = 2000
    const val MAX_NAVIGATION_PRESSES: Int = 20
    const val MAX_SCROLL_CLICKS: Int = 20
    const val MAX_QUEUE_STEPS: Int = 24
    const val MAX_QUEUE_WAIT_MS: Int = 30_000
    const val MAX_QUEUE_MS: Int = 90_000
    const val MAX_STROKES: Int = 5
    const val MAX_STROKE_POINTS: Int = 16
    const val MAX_TOUCH_MS: Int = 30_000
    const val MAX_WATCH_CHARACTERS: Int = 120
    const val MAX_TREE_CHARACTERS: Int = 200_000
    const val MAX_SETTLE_MS: Int = 2000
    const val MAX_MARKS: Int = 8
    const val MAX_MARK_CHARACTERS: Int = 80
    const val MAX_MARK_SECONDS: Int = 60
    const val DEFAULT_MARK_SECONDS: Int = 10
}

class ConnectorRefusedException(
    message: String,
    val reason: String? = null,
    /** True while one window gives way to the next: the same request may be answered in a moment. */
    val passing: Boolean = false,
) : Exception(message)

class ConnectorRemovedException(
    message: String = "This phone was removed from the server. Pair it again to reconnect.",
) : Exception(message)

@Serializable
data class ConnectorCredential(
    val origin: String,
    val refreshToken: String,
    val connectorId: String,
    val connectorName: String,
    val accountName: String,
    val spaceName: String,
) {
    override fun toString(): String =
        "ConnectorCredential(origin=$origin, connectorId=$connectorId, connectorName=$connectorName, spaceName=$spaceName)"
}

interface ConnectorTokenStore {
    suspend fun load(): ConnectorCredential?
    suspend fun save(credential: ConnectorCredential)
    suspend fun delete()
}

@Serializable
data class PairConnectorRequest(
    val code: String,
    val name: String,
    val platform: String = "android",
    val version: String? = null,
)

@Serializable
data class PairedTokens(
    val accessToken: String,
    val expiresIn: Long,
    val refreshToken: String,
    val connectorId: String,
    val connectorName: String,
    val accountName: String,
    val spaceName: String,
) {
    override fun toString(): String = "PairedTokens(connectorId=$connectorId)"
}

@Serializable
data class ConnectorRefreshRequest(val refreshToken: String)

@Serializable
data class RefreshedTokens(
    val accessToken: String,
    val expiresIn: Long,
    val refreshToken: String,
) {
    override fun toString(): String = "RefreshedTokens"
}

@Serializable
data class ConnectorFolder(
    val name: String,
    val path: String,
)

@Serializable
data class ConnectorScreen(
    val width: Int,
    val height: Int,
    val platform: String = "android",
)

@Serializable
data class ConnectorStateRequest(
    val folders: List<ConnectorFolder>,
    val agents: List<String> = emptyList(),
    val version: String? = null,
    val allowRoutines: Boolean = false,
    val allowShared: Boolean = false,
    val screen: ConnectorScreen? = null,
    val browserEnabled: Boolean = false,
)

@Serializable
data class ConnectorJobAssignment(
    val id: String,
    val claimId: String,
    val kind: String,
    val request: JsonElement? = null,
    val unattended: Boolean = false,
    val shared: Boolean = false,
    val leaseExpiresAt: String = "",
)

@Serializable
data class ConnectorJobHeartbeatRequest(val claimId: String)

@Serializable
data class ConnectorJobHeartbeatResponse(val cancel: Boolean)

@Serializable
data class ConnectorJobResultRequest(
    val claimId: String,
    val result: JsonElement,
    val isError: Boolean = false,
    val picture: String? = null,
)

@Serializable
data class ConnectorJobFrameRequest(val claimId: String, val picture: String)

data class LocalJobOutcome(
    val result: JsonElement,
    val isError: Boolean = false,
    val pictureBytes: ByteArray? = null,
)
