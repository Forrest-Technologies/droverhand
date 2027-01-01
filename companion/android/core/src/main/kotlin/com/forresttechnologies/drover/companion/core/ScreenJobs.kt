package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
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
    val setupProblem: String? get() = null
    val phoneName: String

    fun conversationDecision(conversationId: String): Boolean? = null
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
    suspend fun prepareOpen(launch: PhoneLaunch, choices: ScreenChoices): suspend () -> String
    suspend fun writeClipboard(text: String): String
    suspend fun readNotifications(choices: ScreenChoices): LocalScreenNotificationsResult

    /** Sends one touch: every finger of [strokes] down together, each along its own places. */
    suspend fun touch(windowId: String, strokes: List<ScreenStroke>, choices: ScreenChoices): String =
        throw ConnectorRefusedException(PhoneGuide.NO_TOUCH_SENTENCE)

    /** Drops the geometry of the last picture of a window when a tree read replaces it. */
    suspend fun clearPicture(windowId: String) {}

    /** Shows the person that the bot read the screen. Actions show themselves where they act. */
    fun showReading() {}

    /** Replaces the marks on the screen with [marks]. It acts on nothing and moves no window. */
    suspend fun showMarks(windowId: String, marks: List<ScreenMark>, seconds: Int, choices: ScreenChoices): Unit =
        throw ConnectorRefusedException(PhoneGuide.FAILED_SENTENCE)
}

/**
 * Routes connector jobs to Android screen and SAF folder implementations,
 * enforcing pause, lock, consent, and refusal safeguards before any action runs.
 */
/**
 * The last tree read of a window, and how many actions were sent since. It outlives a job, since
 * the screen one job acts on was read by the job before it.
 */
class ScreenMemory {
    internal class SeenTree(val window: String, val tree: String) {
        var actions = 0
    }

    @Volatile
    internal var seen: SeenTree? = null

    fun clear() {
        seen = null
    }
}

class CompanionJobRouter(
    private val screen: ScreenDriver?,
    private val folderJobs: FolderTreeJobs?,
    private val choicesProvider: () -> ScreenChoices,
    private val nowMs: () -> Long = { System.nanoTime() / 1_000_000L },
    private val sleep: suspend (Long) -> Unit = { delay(it) },
    private val onControl: () -> Unit = {},
    /** Marks hold the screen for their conversation, but a touch while only they are up is no taking back. */
    private val onShow: () -> Unit = {},
    private val memory: ScreenMemory = ScreenMemory(),
) {
    private data class QueueEnd(val stop: String, val note: String?, val reason: String? = null)

    private val repeatableKeys: Set<String> = setOf("up", "down", "left", "right", "page_up", "page_down")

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
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (refused: ConnectorRefusedException) {
            refusal(refused.message ?: "The phone refused that action.", refused.reason)
        } catch (error: Exception) {
            FolderTreeJobs.error(error.message ?: "The phone could not finish that action.")
        }
    }

    private fun requireFolders(): FolderTreeJobs =
        folderJobs ?: throw ConnectorRefusedException(FolderTreeJobs.NO_FOLDER_SENTENCE)

    private suspend fun executeScreenJob(kind: String, req: JsonObject): LocalJobOutcome {
        val driver = screen ?: return if (kind == "screen_queue") {
            queueOutcome(
                ran = 0,
                stop = ScreenQueueStops.REFUSED,
                note = "This phone's screen service is off. Turn on DroverHand Companion in Android Accessibility settings.",
            )
        } else {
            FolderTreeJobs.error(
                "This phone's screen service is off. Turn on DroverHand Companion in Android Accessibility settings.",
            )
        }
        if (kind == "screen_queue") return executeScreenQueue(driver, req)
        if (kind == "screen_show") return executeScreenShow(driver, req)
        // Any other action changes the screen without counting itself, so what was read is too old.
        if (kind !in READS) memory.clear()
        if (kind == "screen_repeat") return executeScreenRepeat(driver, req)

        if (driver.isPaused) return refusal(PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
        if (driver.isLocked) {
            return refusal("${driver.phoneName} is locked.", ConnectorRefusalCodes.NEEDS_PERSON)
        }

        val choices = choicesProvider()
        val conversationId = req.str("conversation").orEmpty()
        val botName = req.str("bot").orEmpty().ifBlank { "A bot" }

        val open = if (kind == "screen_open") {
            val launch = PhoneLaunch.parse(req.str("app") ?: req.str("target"), req.str("link") ?: req.str("url"))
            driver.prepareOpen(launch, choices)
        } else null

        if (kind != "screen_windows") {
            val allowed = hasConsent(driver, choices, conversationId, botName)
            if (!allowed) {
                return refusal(
                    "You did not allow $botName to use ${driver.phoneName}.",
                    ConnectorRefusalCodes.NEEDS_PERSON,
                )
            }
            if (driver.isPaused) return refusal(PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
            if (driver.isLocked) {
                return refusal(PhoneGuide.LOCKED_GUIDE_SENTENCE, ConnectorRefusalCodes.NEEDS_PERSON)
            }
            currentCoroutineContext().ensureActive()
            driver.setupProblem?.let { return refusal(it, ConnectorRefusalCodes.NEEDS_PERSON) }
            if (kind != "screen_notifications") onControl()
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
                val find = req.str("find")
                val tree = onceThere { driver.readTree(windowId, find, choices) }
                if (find == null) memory.seen = ScreenMemory.SeenTree(windowId, tree)
                driver.showReading()
                okJson(buildJsonObject { put("window", windowId); put("tree", tree) })
            }
            "screen_look" -> {
                val windowId = req.str("window")
                val treeOnly = req.bool("treeOnly") ?: req.bool("tree_only") ?: false
                val maxSide = (req.int("side") ?: ConnectorLimits.DEFAULT_PICTURE_SIDE)
                    .coerceIn(ConnectorLimits.MIN_PICTURE_SIDE, ConnectorLimits.MAX_PICTURE_SIDE)
                val quality = req.int("quality")
                val res = onceThere { driver.look(windowId, treeOnly, req.str("find"), maxSide, quality, choices) }
                memory.seen = res.tree?.takeIf { windowId != null && req.str("find") == null }
                    ?.let { ScreenMemory.SeenTree(requireNotNull(windowId), it) }
                driver.showReading()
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
                if (button !in setOf("left", "right") || (req.str("element") != null && (req.int("x") != null || req.int("y") != null))) {
                    throw ConnectorRefusedException(PhoneGuide.INCOMPLETE_SENTENCE)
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
                actionOutcome(true, summary)
            }
            "screen_type" -> {
                val windowId = req.str("window") ?: throw ConnectorRefusedException("A window id is needed.")
                val text = req.str("text") ?: throw ConnectorRefusedException("Text is needed.")
                if (text.isEmpty() || text.length > ConnectorLimits.MAX_TYPED_CHARACTERS) {
                    throw ConnectorRefusedException(PhoneGuide.INCOMPLETE_SENTENCE)
                }
                if (ScreenLimits.isRefusedText(text, choices)) {
                    throw ConnectorRefusedException("That text looks like a private key and will not be typed.")
                }
                val summary = driver.type(windowId, req.str("element"), text, choices)
                actionOutcome(true, summary)
            }
            "screen_key" -> {
                if (req.containsKey("repeat")) {
                    return actionOutcome(false, PhoneGuide.INCOMPLETE_SENTENCE)
                }
                val keys = req.strList("keys").ifEmpty { listOfNotNull(req.str("key")) }
                val keyName = PhoneKeys.normalize(keys).getOrThrow()
                val summary = driver.key(req.str("window"), keyName, choices)
                actionOutcome(true, summary)
            }
            "screen_scroll" -> {
                val windowId = req.str("window") ?: throw ConnectorRefusedException("A window id is needed.")
                val direction = req.str("direction") ?: throw ConnectorRefusedException("A direction is needed.")
                val clicks = req.int("amount") ?: req.int("clicks") ?: 3
                if (clicks !in 1..ConnectorLimits.MAX_SCROLL_CLICKS || direction !in setOf("up", "down", "left", "right")) {
                    throw ConnectorRefusedException("Give a scroll direction and an amount from 1 to 20.")
                }
                if ((req.int("x") == null) != (req.int("y") == null) ||
                    (req.str("element") != null && req.int("x") != null)
                ) {
                    throw ConnectorRefusedException(PhoneGuide.INCOMPLETE_SENTENCE)
                }
                val summary = driver.scroll(
                    windowId = windowId,
                    direction = direction,
                    clicks = clicks,
                    element = req.str("element"),
                    x = req.int("x"),
                    y = req.int("y"),
                    choices = choices,
                )
                actionOutcome(true, summary)
            }
            "screen_open" -> {
                val summary = requireNotNull(open).invoke()
                actionOutcome(true, summary)
            }
            "screen_clipboard_write" -> {
                val text = req.str("text") ?: throw ConnectorRefusedException("Text is needed.")
                val summary = driver.writeClipboard(text)
                actionOutcome(true, summary)
            }
            "screen_notifications" -> {
                val result = driver.readNotifications(choices)
                okJson(ConnectorApi.wireJson.encodeToJsonElement(result))
            }
            else -> FolderTreeJobs.error("This phone does not support job kind '$kind'.")
        }
    }

    /** Marks are for a person who goes on using the phone, so this neither asks them nor takes control. */
    private suspend fun executeScreenShow(driver: ScreenDriver, req: JsonObject): LocalJobOutcome {
        if (driver.isPaused) {
            return actionOutcome(false, PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
        }
        if (driver.isLocked) {
            return actionOutcome(false, "${driver.phoneName} is locked.", ConnectorRefusalCodes.NEEDS_PERSON)
        }
        return try {
            val spec = ScreenShowRequest.parse(req)
            // Nobody is asked here, but a "Don't allow" already given still stands.
            if (driver.conversationDecision(req.str("conversation").orEmpty()) == false) {
                val botName = req.str("bot").orEmpty().ifBlank { "A bot" }
                throw ConnectorRefusedException(
                    "You did not allow $botName to use ${driver.phoneName}.",
                    ConnectorRefusalCodes.NEEDS_PERSON,
                )
            }
            onShow()
            val choices = choicesProvider()
            onceThere { driver.showMarks(spec.window, spec.marks, spec.seconds, choices) }
            actionOutcome(true)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (refused: ConnectorRefusedException) {
            actionOutcome(false, refused.message ?: PhoneGuide.FAILED_SENTENCE, refused.reason)
        } catch (_: Exception) {
            actionOutcome(false, PhoneGuide.FAILED_SENTENCE)
        }
    }

    private suspend fun executeScreenRepeat(driver: ScreenDriver, req: JsonObject): LocalJobOutcome {
        val choices = choicesProvider()
        if (driver.isPaused) {
            return actionOutcome(false, PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
        }
        val keys = req.strList("keys")
        val repeat = req.int("repeat")
        if (
            repeat == null || repeat !in 2..ConnectorLimits.MAX_NAVIGATION_PRESSES ||
            keys.size != 1 || keys[0] !in repeatableKeys
        ) {
            return actionOutcome(false, PhoneGuide.INCOMPLETE_SENTENCE)
        }
        val window = req.str("window")
        if (window.isNullOrBlank()) {
            return actionOutcome(false, PhoneGuide.INCOMPLETE_SENTENCE)
        }
        if (driver.isLocked) {
            return actionOutcome(false, "${driver.phoneName} is locked.", ConnectorRefusalCodes.NEEDS_PERSON)
        }
        val conversationId = req.str("conversation").orEmpty()
        val botName = req.str("bot").orEmpty().ifBlank { "A bot" }
        if (!hasConsent(driver, choices, conversationId, botName)) {
            return actionOutcome(
                false,
                "You did not allow $botName to use ${driver.phoneName}.",
                ConnectorRefusalCodes.NEEDS_PERSON,
            )
        }
        val normalized = try {
            PhoneKeys.normalize(keys).getOrThrow()
        } catch (refused: ConnectorRefusedException) {
            return actionOutcome(false, refused.message ?: PhoneGuide.INCOMPLETE_SENTENCE, refused.reason)
        }
        var summary = ""
        for (press in 0 until repeat) {
            if (driver.isPaused) {
                return actionOutcome(false, PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
            }
            if (driver.isLocked) {
                return actionOutcome(
                    false,
                    PhoneGuide.LOCKED_GUIDE_SENTENCE,
                    ConnectorRefusalCodes.NEEDS_PERSON,
                )
            }
            currentCoroutineContext().ensureActive()
            driver.setupProblem?.let { return actionOutcome(false, it, ConnectorRefusalCodes.NEEDS_PERSON) }
            if (press == 0) onControl()
            summary = try {
                driver.key(window, normalized, choices)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (refused: ConnectorRefusedException) {
                return actionOutcome(false, refused.message ?: PhoneGuide.FAILED_SENTENCE, refused.reason)
            } catch (_: Exception) {
                return actionOutcome(false, PhoneGuide.FAILED_SENTENCE)
            }
        }
        return LocalJobOutcome(
            result = buildJsonObject {
                put("done", true)
                put("ok", true)
                put("summary", summary)
            },
            isError = false,
        )
    }

    private suspend fun executeScreenQueue(driver: ScreenDriver, req: JsonObject): LocalJobOutcome {
        val choices = choicesProvider()
        if (driver.isPaused) {
            return queueOutcome(
                0,
                ScreenQueueStops.REFUSED,
                PhoneGuide.PAUSED_SENTENCE,
                ConnectorRefusalCodes.PAUSED,
            )
        }
        val spec = ScreenQueueRequest.parse(req)
            ?: return queueOutcome(0, ScreenQueueStops.REFUSED, PhoneGuide.INCOMPLETE_SENTENCE)
        if (spec.steps.any { it.usesPoint } && spec.steps.any { it.watches }) {
            return queueOutcome(0, ScreenQueueStops.REFUSED, PhoneGuide.QUEUE_MIX_SENTENCE)
        }
        if (driver.isLocked) {
            return queueOutcome(
                0,
                ScreenQueueStops.REFUSED,
                "${driver.phoneName} is locked.",
                ConnectorRefusalCodes.NEEDS_PERSON,
            )
        }
        val conversationId = req.str("conversation").orEmpty()
        val botName = req.str("bot").orEmpty().ifBlank { "A bot" }
        var started = nowMs()
        var ran = 0
        var ended: QueueEnd? = null
        for ((index, step) in spec.steps.withIndex()) {
            if (nowMs() - started >= ConnectorLimits.MAX_QUEUE_MS) {
                ended = QueueEnd(ScreenQueueStops.TIMEOUT, PhoneGuide.QUEUE_TIME_SENTENCE)
                break
            }
            ended = interruption(driver)
            if (ended != null) break
            if (!hasConsent(driver, choices, conversationId, botName)) {
                ended = QueueEnd(
                    ScreenQueueStops.REFUSED,
                    "You did not allow $botName to use ${driver.phoneName}.",
                    ConnectorRefusalCodes.NEEDS_PERSON,
                )
                break
            }
            ended = interruption(driver)
            if (ended != null) break
            if (index == 0) {
                // Waiting for the person is not time spent executing the queue.
                started = nowMs()
                onControl()
            }
            val failure = runQueueStep(driver, spec.window, step, index + 1, started, choices)
            if (failure != null) {
                ended = failure
                break
            }
            ran++
        }
        return finishQueue(driver, spec, ran, ended ?: QueueEnd(ScreenQueueStops.DONE, null), choices)
    }

    private suspend fun runQueueStep(
        driver: ScreenDriver,
        window: String,
        step: ScreenQueueStep,
        number: Int,
        started: Long,
        choices: ScreenChoices,
    ): QueueEnd? {
        val found = mutableMapOf<String, String>()
        if (step.watches) {
            val watched = watchQueueStep(driver, window, step, number, started, found, choices)
            if (watched != null) return watched
        }
        interruption(driver)?.let { return it }
        if (nowMs() - started >= ConnectorLimits.MAX_QUEUE_MS) {
            return QueueEnd(ScreenQueueStops.TIMEOUT, PhoneGuide.QUEUE_TIME_SENTENCE)
        }
        return try {
            memory.seen?.let { it.actions++ }
            if (step.watches) {
                runQueueAction(driver, window, step, found, choices)
            } else {
                onceThere { runQueueAction(driver, window, step, found, choices) }
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (refused: ConnectorRefusedException) {
            val reason = refused.reason ?: if (
                step.action == ScreenQueueActions.TYPE &&
                refused.message?.contains("password", ignoreCase = true) == true
            ) {
                ConnectorRefusalCodes.NEEDS_PERSON
            } else {
                null
            }
            QueueEnd(ScreenQueueStops.REFUSED, refused.message ?: PhoneGuide.FAILED_SENTENCE, reason)
        } catch (_: Exception) {
            QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.FAILED_SENTENCE)
        }
    }

    private suspend fun watchQueueStep(
        driver: ScreenDriver,
        window: String,
        step: ScreenQueueStep,
        number: Int,
        started: Long,
        found: MutableMap<String, String>,
        choices: ScreenChoices,
    ): QueueEnd? {
        val wait = (step.waitMs ?: 0).coerceIn(0, ConnectorLimits.MAX_QUEUE_WAIT_MS).toLong()
        val began = nowMs()
        val names = step.namedByText()
        while (true) {
            interruption(driver)?.let { return it }
            driver.clearPicture(window)
            var between = false
            val tree = ScreenTreeText.read(
                try {
                    // This loop looks again by itself, and only for as long as the step may wait.
                    driver.readTree(window, null, choices).also { memory.seen = ScreenMemory.SeenTree(window, it) }
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (refused: ConnectorRefusedException) {
                    between = refused.passing && nowMs() - began < wait
                    if (between) null else return QueueEnd(ScreenQueueStops.REFUSED, refused.message ?: PhoneGuide.FAILED_SENTENCE, refused.reason)
                } catch (_: Exception) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.FAILED_SENTENCE)
                },
            )
            var shown = !between &&
                (step.see == null || tree.shows(step.see)) &&
                (step.gone == null || !tree.shows(step.gone))
            found.clear()
            if (shown) {
                for (name in names) {
                    val match = tree.element(name)
                    if (match.many) {
                        return QueueEnd(
                            ScreenQueueStops.AMBIGUOUS,
                            "Step $number: more than one element of the window fits \"$name\".",
                        )
                    }
                    val element = match.element
                    if (element == null) {
                        shown = false
                        break
                    }
                    found[name] = element
                }
            }
            if (shown) return null
            if (nowMs() - began >= wait || nowMs() - started >= ConnectorLimits.MAX_QUEUE_MS) {
                return QueueEnd(
                    ScreenQueueStops.TIMEOUT,
                    "Step $number waited $wait ms and the window did not show what it watches for.",
                )
            }
            try {
                sleep(LOOK_AGAIN_MS)
            } catch (cancelled: CancellationException) {
                throw cancelled
            }
        }
    }

    private suspend fun runQueueAction(
        driver: ScreenDriver,
        window: String,
        step: ScreenQueueStep,
        found: Map<String, String>,
        choices: ScreenChoices,
    ): QueueEnd? {
        val element = if (step.on == null) step.element else found[step.on]
        when (step.action) {
            ScreenQueueActions.CLICK -> {
                if (element != null && (step.x != null || step.y != null)) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.ONE_PLACE_SENTENCE)
                }
                if ((step.x == null) != (step.y == null)) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.WHOLE_POINT_SENTENCE)
                }
                if (element == null && step.x == null) {
                    return QueueEnd(
                        ScreenQueueStops.REFUSED,
                        PhoneGuide.NO_PLACE_SENTENCE,
                    )
                }
                val button = step.button?.lowercase() ?: "left"
                if (button == "middle") {
                    return QueueEnd(ScreenQueueStops.REFUSED, "A phone has no middle mouse button.")
                }
                if (button != "left" && button != "right") {
                    return QueueEnd(ScreenQueueStops.REFUSED, "Button must be left or right.")
                }
                driver.click(window, element, step.x, step.y, button, step.twice, choices)
            }
            ScreenQueueActions.TYPE -> {
                val text = step.text ?: ""
                if (text.isEmpty() || text.length > ConnectorLimits.MAX_TYPED_CHARACTERS) {
                    return QueueEnd(
                        ScreenQueueStops.REFUSED,
                        "The text to type is 1 to ${ConnectorLimits.MAX_TYPED_CHARACTERS} characters long.",
                    )
                }
                if (text.any { it.code < 0x20 && it != '\n' && it != '\t' || it.code in 0x7F..0x9F }) {
                    return QueueEnd(
                        ScreenQueueStops.REFUSED,
                        "The text to type cannot hold control characters other than new lines and tabs.",
                    )
                }
                if (ScreenLimits.isRefusedText(text, choices)) {
                    return QueueEnd(ScreenQueueStops.REFUSED, "That text looks like a private key and will not be typed.")
                }
                driver.type(window, element, text, choices)
            }
            ScreenQueueActions.KEY -> {
                val keys = step.keys.orEmpty()
                val normalized = try {
                    PhoneKeys.normalize(keys).getOrThrow()
                } catch (refused: ConnectorRefusedException) {
                    return QueueEnd(ScreenQueueStops.REFUSED, refused.message ?: PhoneGuide.INCOMPLETE_SENTENCE, refused.reason)
                }
                driver.key(window, normalized, choices)
            }
            ScreenQueueActions.SCROLL -> {
                val direction = step.direction?.lowercase().orEmpty()
                if (direction !in setOf("up", "down", "left", "right")) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.DIRECTION_SENTENCE)
                }
                val amount = step.amount ?: 0
                if (amount !in 1..ConnectorLimits.MAX_SCROLL_CLICKS) {
                    return QueueEnd(
                        ScreenQueueStops.REFUSED,
                        "Scroll by 1 to ${ConnectorLimits.MAX_SCROLL_CLICKS}.",
                    )
                }
                if (element != null && (step.x != null || step.y != null)) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.ONE_PLACE_SENTENCE)
                }
                if ((step.x == null) != (step.y == null)) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.WHOLE_POINT_SENTENCE)
                }
                driver.scroll(window, direction, amount, element, step.x, step.y, choices)
            }
            ScreenQueueActions.TOUCH -> {
                val strokes = step.strokes.orEmpty()
                if (strokes.isEmpty() || strokes.size > ConnectorLimits.MAX_STROKES) {
                    return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.TOUCH_SENTENCE)
                }
                val fingers = mutableListOf<ScreenStroke>()
                for (stroke in strokes) {
                    if (
                        stroke.points.isEmpty() || stroke.points.size > ConnectorLimits.MAX_STROKE_POINTS ||
                        stroke.ms < 1 || stroke.startMs < 0 || stroke.holdMs < 0 ||
                        stroke.ms.toLong() + stroke.startMs + stroke.holdMs > ConnectorLimits.MAX_TOUCH_MS ||
                        (stroke.holdMs > 0 && strokes.size > 1)
                    ) {
                        return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.TOUCH_SENTENCE)
                    }
                    val places = mutableListOf<ScreenTouchPoint>()
                    for (point in stroke.points) {
                        if (!touchShare(point.dx) || !touchShare(point.dy)) {
                            return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.TOUCH_SENTENCE)
                        }
                        val target = when {
                            point.on != null -> found[point.on]?.let { id ->
                                ScreenTouchPoint(element = id, dx = point.dx, dy = point.dy)
                            } ?: return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.INCOMPLETE_SENTENCE)
                            else -> ScreenTouchPoint(
                                element = point.element,
                                x = point.x,
                                y = point.y,
                                dx = point.dx,
                                dy = point.dy,
                            )
                        }
                        if (
                            target.element != null &&
                            (target.x != null || target.y != null)
                        ) {
                            return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.ONE_PLACE_SENTENCE)
                        }
                        if ((target.x == null) != (target.y == null)) {
                            return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.WHOLE_POINT_SENTENCE)
                        }
                        places.add(target)
                    }
                    fingers.add(ScreenStroke(places, stroke.ms, stroke.startMs, stroke.holdMs))
                }
                driver.touch(window, fingers, choices)
            }
            ScreenQueueActions.WAIT -> {
                val milliseconds = step.ms ?: 0
                if (milliseconds !in 1..ConnectorLimits.MAX_QUEUE_WAIT_MS) {
                    return QueueEnd(
                        ScreenQueueStops.REFUSED,
                        "A wait is 1 to ${ConnectorLimits.MAX_QUEUE_WAIT_MS} milliseconds.",
                    )
                }
                var remaining = milliseconds.toLong()
                while (remaining > 0) {
                    interruption(driver)?.let { return it }
                    val chunk = minOf(remaining, 80L)
                    sleep(chunk)
                    remaining -= chunk
                }
                interruption(driver)?.let { return it }
            }
            else -> return QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.INCOMPLETE_SENTENCE)
        }
        return null
    }

    private suspend fun finishQueue(
        driver: ScreenDriver,
        spec: ScreenQueueSpec,
        ran: Int,
        end: QueueEnd,
        choices: ScreenChoices,
    ): LocalJobOutcome {
        if (
            !spec.read ||
            end.reason == ConnectorRefusalCodes.PAUSED ||
            end.reason == ConnectorRefusalCodes.NEEDS_PERSON
        ) {
            return queueOutcome(ran, end.stop, end.note, end.reason)
        }
        suspend fun interruptedResult(): LocalJobOutcome? = interruption(driver)?.let {
            queueOutcome(ran, it.stop, it.note, it.reason)
        }
        interruptedResult()?.let { return it }
        var settled: String? = null
        if (ran > 0 && spec.settleMs != null && spec.settleMs > 0) {
            val limit = spec.settleMs.coerceAtMost(ConnectorLimits.MAX_SETTLE_MS).toLong()
            settled = settle(driver, spec.window, limit, spec.picture, choices)
            interruptedResult()?.let { return it }
        }
        return try {
            if (spec.picture) {
                val side = (spec.side ?: ConnectorLimits.MAX_PICTURE_SIDE)
                    .coerceIn(ConnectorLimits.MIN_PICTURE_SIDE, ConnectorLimits.MAX_PICTURE_SIDE)
                val quality = spec.quality?.takeIf { it in 1..100 }
                var badPicture = PhoneGuide.BAD_PICTURE_SENTENCE
                val capture = try {
                    onceThere { driver.look(spec.window, false, null, side, quality, choices) }
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (refused: ConnectorRefusedException) {
                    badPicture = refused.message ?: badPicture
                    null
                } catch (_: Exception) {
                    null
                }
                interruptedResult()?.let { return it }
                val bytes = capture?.pictureBytes
                if (capture != null && bytes != null && bytes.isNotEmpty()) {
                    capture.tree?.let { memory.seen = ScreenMemory.SeenTree(spec.window, it) }
                    val (tree, truncated) = cutTree(capture.tree)
                    queueOutcome(
                        ran = ran,
                        stop = end.stop,
                        note = end.note,
                        reason = end.reason,
                        tree = tree,
                        truncated = truncated,
                        width = capture.width,
                        height = capture.height,
                        pictureBytes = bytes,
                    )
                } else {
                    // The window's words are still worth having when its picture could not be taken.
                    val (tree, truncated) = cutTree(readTree(driver, spec.window, choices))
                    interruptedResult()?.let { return it }
                    queueOutcome(
                        ran,
                        end.stop,
                        end.note ?: badPicture,
                        end.reason,
                        tree,
                        truncated,
                    )
                }
            } else {
                val rawTree = settled ?: readTree(driver, spec.window, choices)
                interruptedResult()?.let { return it }
                val (tree, truncated) = cutTree(rawTree)
                queueOutcome(
                    ran = ran,
                    stop = end.stop,
                    note = end.note,
                    reason = end.reason,
                    tree = tree,
                    truncated = truncated,
                )
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (refused: ConnectorRefusedException) {
            queueOutcome(ran, end.stop, end.note ?: refused.message ?: PhoneGuide.FAILED_SENTENCE, end.reason)
        } catch (_: Exception) {
            queueOutcome(ran, end.stop, end.note ?: PhoneGuide.FAILED_SENTENCE, end.reason)
        }
    }

    private suspend fun readTree(driver: ScreenDriver, window: String, choices: ScreenChoices): String =
        onceThere { driver.readTree(window, null, choices) }.also { memory.seen = ScreenMemory.SeenTree(window, it) }

    /**
     * Asks, and asks again for a moment while one window of an app gives way to the next. Such a
     * refusal comes before anything is done, so an action may be asked again too.
     */
    private suspend fun <T> onceThere(read: suspend () -> T): T {
        val until = nowMs() + BETWEEN_WINDOWS_MS
        while (true) {
            try {
                currentCoroutineContext().ensureActive()
                return read()
            } catch (refused: ConnectorRefusedException) {
                if (!refused.passing || nowMs() >= until) throw refused
            }
            sleep(minOf(LOOK_AGAIN_MS, until - nowMs()))
        }
    }

    /**
     * Gives the window up to [limit] milliseconds to answer the last action, and stops as soon as it
     * has: its words are no longer those from before the action, and two reads in a row agree.
     * Those words are the answer, or null when the time ran out first. For a picture the window must
     * also have stopped moving. A control named by its words is found wherever it has slid to.
     */
    private suspend fun settle(
        driver: ScreenDriver,
        window: String,
        limit: Long,
        picture: Boolean,
        choices: ScreenChoices,
    ): String? {
        fun shown(tree: String): String = if (picture) tree else tree.replace(PLACES, "")

        // Words read before an earlier action say nothing about whether the last one took effect.
        val before = memory.seen?.takeIf { it.window == window && it.actions == 1 }?.let { shown(it.tree) }
        val until = nowMs() + limit
        var last: String? = null
        while (true) {
            val left = until - nowMs()
            if (left <= 0 || interruption(driver) != null) return null
            if (before == null) {
                sleep(minOf(left, 80L))
                continue
            }
            sleep(minOf(left, LOOK_AGAIN_MS))
            if (interruption(driver) != null) return null
            val tree = try {
                driver.readTree(window, null, choices)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                // One window is closing and the next is not there yet.
                null
            }
            val now = tree?.takeIf { it.isNotBlank() }?.let(::shown)
            if (tree != null && now != null && now != before && now == last) {
                memory.seen = ScreenMemory.SeenTree(window, tree)
                return tree
            }
            last = now
        }
    }

    private fun refusal(sentence: String, reason: String?): LocalJobOutcome =
        LocalJobOutcome(
            result = buildJsonObject {
                put("error", sentence)
                if (reason != null) put("reason", reason)
            },
            isError = true,
        )

    private suspend fun interruption(driver: ScreenDriver): QueueEnd? = try {
        currentCoroutineContext().ensureActive()
        when {
            driver.isPaused -> QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
            driver.isLocked -> QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.LOCKED_QUEUE_SENTENCE, ConnectorRefusalCodes.NEEDS_PERSON)
            else -> driver.setupProblem?.let { QueueEnd(ScreenQueueStops.REFUSED, it, ConnectorRefusalCodes.NEEDS_PERSON) }
        }
    } catch (cancelled: CancellationException) {
        throw cancelled
    } catch (_: Exception) {
        QueueEnd(ScreenQueueStops.REFUSED, PhoneGuide.FAILED_SENTENCE, ConnectorRefusalCodes.NEEDS_PERSON)
    }

    private fun cutTree(tree: String?): Pair<String?, Boolean> {
        if (tree.isNullOrBlank()) return null to false
        if (tree.length <= ConnectorLimits.MAX_TREE_CHARACTERS) return tree to false
        var length = ConnectorLimits.MAX_TREE_CHARACTERS
        if (length > 1 && tree[length - 1].isHighSurrogate()) length--
        return "${tree.substring(0, length)}\n${PhoneGuide.TREE_CUT_LINE}" to true
    }

    private fun queueOutcome(
        ran: Int,
        stop: String,
        note: String? = null,
        reason: String? = null,
        tree: String? = null,
        truncated: Boolean = false,
        width: Int? = null,
        height: Int? = null,
        pictureBytes: ByteArray? = null,
    ): LocalJobOutcome = LocalJobOutcome(
        result = buildJsonObject {
            put("ran", ran)
            put("stop", stop)
            if (note != null) put("note", note)
            if (reason != null) put("reason", reason)
            if (tree != null) put("tree", tree)
            if (truncated) put("truncated", true)
            if (width != null) put("width", width)
            if (height != null) put("height", height)
        },
        isError = false,
        pictureBytes = pictureBytes,
    )

    private fun actionOutcome(done: Boolean, note: String? = null, reason: String? = null): LocalJobOutcome =
        LocalJobOutcome(
            result = buildJsonObject {
                put("done", done)
                put("ok", done)
                if (note != null) put("note", note)
                if (done && note != null) put("summary", note)
                if (!done && reason != null) put("reason", reason)
            },
            isError = false,
        )

    private suspend fun hasConsent(
        driver: ScreenDriver,
        choices: ScreenChoices,
        conversationId: String,
        botName: String,
    ): Boolean {
        // An explicit refusal still applies if the person later enables automatic access.
        driver.conversationDecision(conversationId)?.let { return it }
        if (!choices.askForEachApp) return true
        return try {
            driver.requestConversationConsent(conversationId, botName)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            false
        }
    }

    private companion object {
        /** The jobs that look and leave the screen as it is. */
        val READS = setOf("screen_look", "screen_tree", "screen_windows", "screen_notifications", "screen_show")

        /** How soon a window that has not changed yet is read again. */
        const val LOOK_AGAIN_MS = 40L

        /** How long a read waits for an app's next window to appear. */
        const val BETWEEN_WINDOWS_MS = 500L

        /** Where each line of a tree is, which changes while a window slides in. */
        val PLACES = Regex(" at \\d+,\\d+$", RegexOption.MULTILINE)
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
