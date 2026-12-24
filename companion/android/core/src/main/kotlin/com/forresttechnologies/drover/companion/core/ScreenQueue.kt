package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlin.math.roundToInt

object ScreenQueueActions {
    const val CLICK = "click"
    const val TOUCH = "touch"
    const val TYPE = "type"
    const val KEY = "key"
    const val SCROLL = "scroll"
    const val WAIT = "wait"

    val all: Set<String> = setOf(CLICK, TOUCH, TYPE, KEY, SCROLL, WAIT)
}

object ScreenQueueStops {
    const val DONE = "done"
    const val TIMEOUT = "timeout"
    const val AMBIGUOUS = "ambiguous"
    const val REFUSED = "refused"
}

object ConnectorRefusalCodes {
    const val PAUSED = "paused"
    const val NEEDS_PERSON = "needs_person"
    const val NO_TREE = "no_tree"
}

data class ScreenTouchPoint(
    val element: String? = null,
    val x: Int? = null,
    val y: Int? = null,
    val dx: Double = 0.0,
    val dy: Double = 0.0,
)

data class ScreenStroke(
    val points: List<ScreenTouchPoint>,
    val ms: Int,
    val startMs: Int = 0,
    val holdMs: Int = 0,
)

data class ScreenQueuePoint(
    val element: String? = null,
    val on: String? = null,
    val x: Int? = null,
    val y: Int? = null,
    val dx: Double = 0.0,
    val dy: Double = 0.0,
)

data class ScreenQueueStroke(
    val points: List<ScreenQueuePoint>,
    val ms: Int,
    val startMs: Int = 0,
    val holdMs: Int = 0,
)

data class ScreenQueueStep(
    val action: String,
    val see: String? = null,
    val gone: String? = null,
    val waitMs: Int? = null,
    val on: String? = null,
    val element: String? = null,
    val x: Int? = null,
    val y: Int? = null,
    val button: String? = null,
    val twice: Boolean = false,
    val text: String? = null,
    val keys: List<String>? = null,
    val direction: String? = null,
    val amount: Int? = null,
    val ms: Int? = null,
    val strokes: List<ScreenQueueStroke>? = null,
) {
    fun namedByText(): List<String> {
        val names = LinkedHashSet<String>()
        on?.let { names.add(it) }
        strokes?.forEach { stroke ->
            stroke.points.forEach { point -> point.on?.let { names.add(it) } }
        }
        return names.toList()
    }

    val usesPoint: Boolean
        get() = x != null || y != null ||
            strokes?.any { stroke -> stroke.points.any { point -> point.x != null || point.y != null } } == true

    val watches: Boolean
        get() = see != null || gone != null || namedByText().isNotEmpty()
}

data class ScreenQueueSpec(
    val window: String,
    val steps: List<ScreenQueueStep>,
    val settleMs: Int?,
    val picture: Boolean,
    val side: Int?,
    val quality: Int?,
    /** Reading numbers the elements anew, so a server can ask for the steps alone. */
    val read: Boolean,
)

internal object ScreenQueueRequest {
    private class BadRequest : Exception()

    fun parse(request: JsonObject): ScreenQueueSpec? = try {
        val window = requireString(request, "window")
        if (!isScreenId(window)) throw BadRequest()
        val rawSteps = request["steps"] as? JsonArray ?: throw BadRequest()
        if (rawSteps.size !in 1..ConnectorLimits.MAX_QUEUE_STEPS) throw BadRequest()
        val steps = rawSteps.map { element ->
            val step = element as? JsonObject ?: throw BadRequest()
            parseStep(step)
        }
        val settleMs = optionalInt(request, "settleMs")
        val picture = optionalBoolean(request, "picture") ?: false
        val side = optionalInt(request, "side")
        val quality = optionalInt(request, "quality")
        val read = optionalBoolean(request, "read") ?: true
        ScreenQueueSpec(window, steps, settleMs, picture, side, quality, read)
    } catch (_: BadRequest) {
        null
    }

    private fun parseStep(step: JsonObject): ScreenQueueStep {
        val action = requireString(step, "do")
        if (action !in ScreenQueueActions.all) throw BadRequest()
        val see = optionalWatchable(step, "see")
        val gone = optionalWatchable(step, "gone")
        val on = optionalWatchable(step, "on")
        val waitMs = optionalInt(step, "waitMs")
        if (waitMs != null && waitMs !in 0..ConnectorLimits.MAX_QUEUE_WAIT_MS) throw BadRequest()
        val element = optionalString(step, "element")
        val x = optionalInt(step, "x")
        val y = optionalInt(step, "y")
        if (on != null && (element != null || x != null || y != null)) throw BadRequest()
        val button = optionalString(step, "button")
        val twice = optionalBoolean(step, "twice") ?: false
        val text = optionalString(step, "text")
        val keys = optionalStringList(step, "keys")
        val direction = optionalString(step, "direction")
        val amount = optionalInt(step, "amount")
        val ms = optionalInt(step, "ms")
        val strokes = optionalStrokes(step)
        return ScreenQueueStep(
            action = action,
            see = see,
            gone = gone,
            waitMs = waitMs,
            on = on,
            element = element,
            x = x,
            y = y,
            button = button,
            twice = twice,
            text = text,
            keys = keys,
            direction = direction,
            amount = amount,
            ms = ms,
            strokes = strokes,
        )
    }

    private fun optionalStrokes(step: JsonObject): List<ScreenQueueStroke>? {
        val raw = when (val value = step["strokes"]) {
            null, JsonNull -> return null
            else -> value
        }
        val array = raw as? JsonArray ?: throw BadRequest()
        return array.map { item ->
            val stroke = item as? JsonObject ?: throw BadRequest()
            val rawPoints = stroke["points"] as? JsonArray ?: throw BadRequest()
            val points = rawPoints.map { rawPoint ->
                val point = rawPoint as? JsonObject ?: throw BadRequest()
                val on = optionalWatchable(point, "on")
                val element = optionalString(point, "element")
                val x = optionalInt(point, "x")
                val y = optionalInt(point, "y")
                if (on != null && (element != null || x != null || y != null)) throw BadRequest()
                ScreenQueuePoint(
                    element = element,
                    on = on,
                    x = x,
                    y = y,
                    dx = optionalDouble(point, "dx") ?: 0.0,
                    dy = optionalDouble(point, "dy") ?: 0.0,
                )
            }
            ScreenQueueStroke(
                points = points,
                ms = requireInt(stroke, "ms"),
                startMs = optionalInt(stroke, "startMs") ?: 0,
                holdMs = optionalInt(stroke, "holdMs") ?: 0,
            )
        }
    }

    private fun optionalWatchable(obj: JsonObject, key: String): String? {
        val value = optionalString(obj, key) ?: return null
        if (!watchable(value)) throw BadRequest()
        return value
    }

    private fun watchable(text: String): Boolean =
        text.length in 1..ConnectorLimits.MAX_WATCH_CHARACTERS &&
            text.isNotBlank() &&
            text.none { it.code < 0x20 || it.code in 0x7F..0x9F }

    private fun isScreenId(id: String): Boolean =
        id.isNotBlank() &&
            id.length <= ConnectorLimits.MAX_SCREEN_ID_CHARACTERS &&
            id.none { it.code < 0x20 || it.code in 0x7F..0x9F }

    private fun optionalString(obj: JsonObject, key: String): String? = when (val value = obj[key]) {
        null, JsonNull -> null
        is JsonPrimitive -> if (value.isString) value.content else throw BadRequest()
        else -> throw BadRequest()
    }

    private fun requireString(obj: JsonObject, key: String): String =
        optionalString(obj, key) ?: throw BadRequest()

    private fun optionalInt(obj: JsonObject, key: String): Int? = when (val value = obj[key]) {
        null, JsonNull -> null
        is JsonPrimitive -> if (value.isString) throw BadRequest() else value.intOrNull ?: throw BadRequest()
        else -> throw BadRequest()
    }

    private fun requireInt(obj: JsonObject, key: String): Int =
        optionalInt(obj, key) ?: throw BadRequest()

    private fun optionalDouble(obj: JsonObject, key: String): Double? = when (val value = obj[key]) {
        null, JsonNull -> null
        is JsonPrimitive -> if (value.isString) throw BadRequest() else value.doubleOrNull ?: throw BadRequest()
        else -> throw BadRequest()
    }

    private fun optionalBoolean(obj: JsonObject, key: String): Boolean? = when (val value = obj[key]) {
        null, JsonNull -> null
        is JsonPrimitive -> if (value.isString) throw BadRequest() else value.booleanOrNull ?: throw BadRequest()
        else -> throw BadRequest()
    }

    private fun optionalStringList(obj: JsonObject, key: String): List<String>? = when (val value = obj[key]) {
        null, JsonNull -> null
        is JsonArray -> value.map { item ->
            val primitive = item as? JsonPrimitive ?: throw BadRequest()
            if (!primitive.isString) throw BadRequest()
            primitive.content
        }
        else -> throw BadRequest()
    }
}

data class TreeElementMatch(val element: String?, val many: Boolean)

/**
 * A window's accessibility tree as searchable lines. Element ids are where the computer writes them:
 * `[3]` at the start of a desktop line, `[e3]` at the end of an older phone line, or `e3` at the start
 * of the current companion line.
 */
class ScreenTreeText private constructor(private val lines: List<Line>) {
    private data class Line(val words: String, val element: String?)

    fun shows(text: String): Boolean =
        lines.any { line -> line.words.contains(text, ignoreCase = true) }

    fun element(text: String): TreeElementMatch {
        val control = control.matches(text)
        var fits = lines
            .filter { line -> line.element != null && line.words.contains(text, ignoreCase = true) }
            .filter { line -> !control || isControl(line.words, text) }
            .map { line -> line.words to line.element!! }
        if (fits.size > 1) {
            val whole = fits.filter { fit -> wholeWords(fit.first, text) }
            if (whole.isNotEmpty()) fits = whole
        }
        if (fits.size > 1) {
            val named = fits.filter { fit -> fit.first.contains("\"$text\"", ignoreCase = true) }
            if (named.isNotEmpty()) fits = named
        }
        return when (fits.size) {
            0 -> TreeElementMatch(null, false)
            1 -> TreeElementMatch(fits[0].second, false)
            else -> TreeElementMatch(null, true)
        }
    }

    companion object {
        private val desktopId = Regex("^(?:-\\s*)?\\[([0-9]{1,6})\\]")
        private val phoneIdAtEnd = Regex("\\[(e[0-9]{1,6})\\](?:\\s+at\\s+[0-9]{1,5},[0-9]{1,5})?$")
        private val currentPhoneId = Regex("^(e[0-9]{1,6})\\s+")

        /** A control by its kind and whole name, which only that kind with that name fits. */
        private val control = Regex("^[A-Za-z][\\w.$-]* \".*\"$")

        private fun isControl(words: String, control: String): Boolean {
            if (!words.startsWith(control, ignoreCase = true)) return false
            val rest = words.substring(control.length)
            return (rest.isEmpty() || rest[0].isWhitespace()) && '"' !in rest
        }

        fun read(tree: String?): ScreenTreeText {
            val lines = mutableListOf<Line>()
            for (raw in (tree ?: "").split('\n')) {
                val line = raw.trim()
                if (line.isEmpty() || line == PhoneGuide.TREE_CUT_LINE) continue
                val desktop = desktopId.find(line)
                if (desktop != null) {
                    val words = line.removeRange(desktop.range).trim()
                    lines.add(Line(words, desktop.groupValues[1]))
                    continue
                }
                val phone = phoneIdAtEnd.find(line)
                if (phone != null) {
                    val words = line.removeRange(phone.range).trim()
                    lines.add(Line(words, phone.groupValues[1]))
                    continue
                }
                val current = currentPhoneId.find(line)
                if (current != null) {
                    val words = line.removeRange(current.range).trim()
                    lines.add(Line(words, current.groupValues[1]))
                    continue
                }
                lines.add(Line(line, null))
            }
            return ScreenTreeText(lines)
        }

        private fun wholeWords(words: String, text: String): Boolean {
            var at = words.indexOf(text, ignoreCase = true)
            while (at >= 0) {
                val before = at == 0 || !words[at - 1].isLetterOrDigit()
                val afterIndex = at + text.length
                val after = afterIndex >= words.length || !words[afterIndex].isLetterOrDigit()
                if (before && after) return true
                at = words.indexOf(text, at + 1, ignoreCase = true)
            }
            return false
        }
    }
}

internal fun touchShare(part: Double): Boolean = part.isFinite() && part in -1.0..1.0

internal fun touchPointOffset(share: Double, side: Int): Int = (share * side).roundToInt()
