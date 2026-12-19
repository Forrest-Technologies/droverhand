package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

@Serializable
data class ScreenWindowInfo(
    val id: String,
    val title: String? = null,
    val app: String? = null,
    val packageName: String? = null,
    val active: Boolean = false,
    val usable: Boolean = true,
    val isHome: Boolean = false,
)

data class ScreenLookResult(
    val windowId: String?,
    val width: Int,
    val height: Int,
    val tree: String?,
    val pictureBytes: ByteArray?,
    val mediaType: String = "image/png",
)

interface ScreenDriver {
    val displayWidth: Int
    val displayHeight: Int
    val isLocked: Boolean
    val isPaused: Boolean
    val phoneName: String

    suspend fun requestConversationConsent(conversationId: String, botName: String): Boolean
    suspend fun listWindows(choices: ScreenChoices): List<ScreenWindowInfo>
    suspend fun readTree(windowId: String, find: String?, choices: ScreenChoices): String
    suspend fun look(
        windowId: String?,
        treeOnly: Boolean,
        find: String?,
        maxSide: Int,
        quality: Int?,
        choices: ScreenChoices,
    ): ScreenLookResult
    suspend fun click(
        windowId: String,
        element: String?,
        x: Int?,
        y: Int?,
        button: String,
        doubleClick: Boolean,
        choices: ScreenChoices,
    ): String
    suspend fun type(windowId: String, element: String?, text: String, choices: ScreenChoices): String
    suspend fun key(windowId: String?, keyName: String, choices: ScreenChoices): String
    suspend fun scroll(
        windowId: String,
        direction: String,
        clicks: Int,
        element: String?,
        x: Int?,
        y: Int?,
        choices: ScreenChoices,
    ): String
    suspend fun open(target: String, choices: ScreenChoices): String
    suspend fun writeClipboard(text: String): String
    suspend fun readNotifications(choices: ScreenChoices): LocalScreenNotificationsResult
}

/**
 * Routes connector jobs to Android screen and SAF folder implementations,
 * enforcing pause, lock, consent, and refusal safeguards before any action runs.
 */
class CompanionJobRouter(
    private val screen: ScreenDriver?,
    private val folderJobs: FolderTreeJobs?,
    private val choicesProvider: () -> ScreenChoices,
) {
    suspend fun execute(job: ConnectorJobAssignment): LocalJobOutcome {
        val req = job.request as? JsonObject ?: JsonObject(emptyMap())
        return try {
            when (job.kind) {
                "run" -> FolderTreeJobs.error(PhoneGuide.SHELL_REFUSAL)
                "agent" -> FolderTreeJobs.error(PhoneGuide.AGENT_REFUSAL)
                "list_files" -> requireFolders().listFiles(req.str("path"))
                "read_file" -> requireFolders().readFile(req.str("path"))
                "write_file" -> requireFolders().writeFile(req.str("path"), req.str("content").orEmpty())
                "screen_clipboard_read" -> FolderTreeJobs.error(PhoneGuide.CLIPBOARD_READ_REFUSAL)
                else -> executeScreenJob(job.kind, req)
            }
        } catch (refused: ConnectorRefusedException) {
            FolderTreeJobs.error(refused.message ?: "The phone refused that action.")
        } catch (error: Exception) {
            FolderTreeJobs.error(error.message ?: "The phone could not finish that action.")
        }
    }

    private fun requireFolders(): FolderTreeJobs =
        folderJobs ?: throw ConnectorRefusedException(FolderTreeJobs.NO_FOLDER_SENTENCE)

    private suspend fun executeScreenJob(kind: String, req: JsonObject): LocalJobOutcome {
        val driver = screen ?: return FolderTreeJobs.error(
            "This phone's screen service is off. Turn on DroverHand Companion in Android Accessibility settings.",
        )
        if (driver.isPaused) return FolderTreeJobs.error(PhoneGuide.PAUSED_SENTENCE)
        if (driver.isLocked) return FolderTreeJobs.error("${driver.phoneName} is locked.")

        val choices = choicesProvider()
        val conversationId = req.str("conversation").orEmpty()
        val botName = req.str("bot").orEmpty().ifBlank { "A bot" }

        if (choices.askForEachApp && kind != "screen_windows" && kind != "screen_notifications") {
            val allowed = driver.requestConversationConsent(conversationId, botName)
            if (!allowed) {
                return FolderTreeJobs.error("You did not allow $botName to use ${driver.phoneName}.")
            }
        }

        return when (kind) {
            "screen_windows" -> {
                val windows = driver.listWindows(choices)
                okJson(
                    buildJsonObject {
                        put("platform", "android")
                        put("windows", ConnectorApi.wireJson.encodeToJsonElement(windows))
                    },
                )
            }
            "screen_tree" -> {
                val windowId = req.str("window") ?: throw ConnectorRefusedException("A window id is needed.")
                val tree = driver.readTree(windowId, req.str("find"), choices)
                okJson(buildJsonObject { put("window", windowId); put("tree", tree) })
            }
            "screen_look" -> {
                val windowId = req.str("window")
                val treeOnly = req.bool("treeOnly") ?: req.bool("tree_only") ?: false
                val maxSide = req.int("side") ?: ConnectorLimits.DEFAULT_PICTURE_SIDE
                val quality = req.int("quality")
                val res = driver.look(windowId, treeOnly, req.str("find"), maxSide, quality, choices)
                LocalJobOutcome(
                    result = buildJsonObject {
                        res.windowId?.let { put("window", it) }
                        put("width", res.width)
                        put("height", res.height)
                        res.tree?.let { put("tree", it) }
                    },
                    isError = false,
                    pictureBytes = res.pictureBytes,
                )
            }
            "screen_click" -> {
                val windowId = req.str("window") ?: throw ConnectorRefusedException("A window id is needed.")
                val button = req.str("button")?.lowercase() ?: "left"
                if (button == "middle") {
                    throw ConnectorRefusedException("A phone has no middle mouse button.")
                }
                val summary = driver.click(
                    windowId = windowId,
                    element = req.str("element"),
                    x = req.int("x"),
                    y = req.int("y"),
                    button = button,
                    doubleClick = req.bool("double") ?: false,
                    choices = choices,
                )
                okJson(buildJsonObject { put("ok", true); put("summary", summary) })
            }
            "screen_type" -> {
                val windowId = req.str("window") ?: throw ConnectorRefusedException("A window id is needed.")
                val text = req.str("text") ?: throw ConnectorRefusedException("Text is needed.")
                if (ScreenLimits.isRefusedText(text, choices)) {
                    throw ConnectorRefusedException("That text looks like a private key and will not be typed.")
                }
                val summary = driver.type(windowId, req.str("element"), text, choices)
                okJson(buildJsonObject { put("ok", true); put("summary", summary) })
            }
            "screen_key" -> {
                val keys = req.strList("keys").ifEmpty { listOfNotNull(req.str("key")) }
                val keyName = PhoneKeys.normalize(keys).getOrThrow()
                val summary = driver.key(req.str("window"), keyName, choices)
                okJson(buildJsonObject { put("ok", true); put("summary", summary) })
            }
            "screen_scroll" -> {
                val windowId = req.str("window") ?: throw ConnectorRefusedException("A window id is needed.")
                val direction = req.str("direction") ?: throw ConnectorRefusedException("A direction is needed.")
                val clicks = req.int("clicks") ?: 3
                val summary = driver.scroll(
                    windowId = windowId,
                    direction = direction,
                    clicks = clicks,
                    element = req.str("element"),
                    x = req.int("x"),
                    y = req.int("y"),
                    choices = choices,
                )
                okJson(buildJsonObject { put("ok", true); put("summary", summary) })
            }
            "screen_open" -> {
                val target = req.str("app") ?: req.str("target") ?: req.str("url")
                    ?: throw ConnectorRefusedException("An app name or link is needed.")
                val summary = driver.open(target, choices)
                okJson(buildJsonObject { put("ok", true); put("summary", summary) })
            }
            "screen_clipboard_write" -> {
                val text = req.str("text") ?: throw ConnectorRefusedException("Text is needed.")
                val summary = driver.writeClipboard(text)
                okJson(buildJsonObject { put("ok", true); put("summary", summary) })
            }
            "screen_notifications" -> {
                val result = driver.readNotifications(choices)
                okJson(ConnectorApi.wireJson.encodeToJsonElement(result))
            }
            else -> FolderTreeJobs.error("This phone does not support job kind '$kind'.")
        }
    }

    private fun okJson(element: JsonElement): LocalJobOutcome = LocalJobOutcome(result = element, isError = false)

    private fun JsonObject.str(key: String): String? =
        (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content

    private fun JsonObject.int(key: String): Int? =
        (this[key] as? JsonPrimitive)?.intOrNull

    private fun JsonObject.bool(key: String): Boolean? =
        (this[key] as? JsonPrimitive)?.booleanOrNull

    private fun JsonObject.strList(key: String): List<String> =
        (this[key] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content } ?: emptyList()
}
