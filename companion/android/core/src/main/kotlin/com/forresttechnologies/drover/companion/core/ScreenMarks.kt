package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import java.text.Normalizer
import java.util.Locale
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

object ScreenMarkShapes {
    const val CIRCLE = "circle"
    const val BOX = "box"
    const val ARROW = "arrow"
    const val LABEL = "label"

    val all: Set<String> = setOf(CIRCLE, BOX, ARROW, LABEL)
}

/** One thing a bot draws to show the person something. It acts on nothing. */
data class ScreenMark(
    val shape: String,
    val element: String? = null,
    val x: Int? = null,
    val y: Int? = null,
    val toX: Int? = null,
    val toY: Int? = null,
    val text: String? = null,
)

data class ScreenShowSpec(val window: String, val marks: List<ScreenMark>, val seconds: Int)

internal object ScreenShowRequest {
    /** Reads the job, or refuses it with the sentence the bot gets. */
    fun parse(request: JsonObject): ScreenShowSpec = try {
        val window = ScreenQueueRequest.requireString(request, "window")
        if (!ScreenQueueRequest.isScreenId(window)) throw ScreenQueueRequest.BadRequest()
        val marks = request["marks"] as? JsonArray ?: throw ScreenQueueRequest.BadRequest()
        if (marks.size > ConnectorLimits.MAX_MARKS) refuse(PhoneGuide.MARK_COUNT_SENTENCE)
        val seconds = ScreenQueueRequest.optionalInt(request, "seconds") ?: ConnectorLimits.DEFAULT_MARK_SECONDS
        if (seconds !in 1..ConnectorLimits.MAX_MARK_SECONDS) refuse(PhoneGuide.MARK_SECONDS_SENTENCE)
        val read = marks.map { parseMark(it as? JsonObject ?: throw ScreenQueueRequest.BadRequest()) }
        if (ScreenMarkText.askForSecret(read.mapNotNull { it.text })) refuse(PhoneGuide.MARK_SECRET_SENTENCE)
        ScreenShowSpec(window, read, seconds)
    } catch (_: ScreenQueueRequest.BadRequest) {
        refuse(PhoneGuide.INCOMPLETE_SENTENCE)
    }

    private fun parseMark(mark: JsonObject): ScreenMark {
        val shape = ScreenQueueRequest.requireString(mark, "shape")
        if (shape !in ScreenMarkShapes.all) refuse(PhoneGuide.MARK_SHAPE_SENTENCE)
        val element = ScreenQueueRequest.optionalString(mark, "element")
        val x = ScreenQueueRequest.optionalInt(mark, "x")
        val y = ScreenQueueRequest.optionalInt(mark, "y")
        val toX = ScreenQueueRequest.optionalInt(mark, "toX")
        val toY = ScreenQueueRequest.optionalInt(mark, "toY")
        if (element != null && listOf(x, y, toX, toY).any { it != null }) refuse(PhoneGuide.ONE_PLACE_SENTENCE)
        if ((x == null) != (y == null)) refuse(PhoneGuide.WHOLE_POINT_SENTENCE)
        if (element == null && x == null) refuse(PhoneGuide.NO_PLACE_SENTENCE)
        val area = shape == ScreenMarkShapes.CIRCLE || shape == ScreenMarkShapes.BOX
        if ((toX == null) != (toY == null) || (toX != null && !area)) refuse(PhoneGuide.MARK_CORNER_SENTENCE)
        val text = ScreenQueueRequest.optionalString(mark, "text")
        if (text == null && shape == ScreenMarkShapes.LABEL) refuse(PhoneGuide.MARK_TEXT_SENTENCE)
        if (text != null) checkText(text)
        return ScreenMark(shape, element, x, y, toX, toY, text)
    }

    private fun checkText(text: String) {
        val short = text.codePointCount(0, text.length) <= ConnectorLimits.MAX_MARK_CHARACTERS
        if (text.isBlank() || !short || !ScreenMarkText.isOneReadableLine(text)) refuse(PhoneGuide.MARK_TEXT_SENTENCE)
    }

    private fun refuse(sentence: String): Nothing = throw ConnectorRefusedException(sentence)
}

/**
 * A mark looks like the phone speaking, so it may not ask for what only its person should hold. The desktop apps and
 * the add-on have the same rules, and `contracts/connectors/marks.json` holds what all three are tested with.
 */
object ScreenMarkText {
    private val asks = Regex(
        "\\b(?:enter|type|give|send|share|tell|provide|confirm|paste)\\b" +
            "(?:.{0,30}?\\b(?:passwords?|passcodes?|passphrases?|pins?|otps?|cvv|cvc" +
            "|seed\\W+phrases?|recovery\\W+(?:keys?|phrases?|codes?)|backup\\W+codes?" +
            "|(?:verification|security|one\\W*time|log\\W*in|sign\\W*in|access|authentication|confirmation" +
            "|2fa|sms)\\W*codes?)" +
            "|(?:\\W+in)?(?:\\W+(?:the|your|a|this|that|my|our))?(?:\\W+\\w+\\W*digits?)?\\W+codes?)\\b",
        RegexOption.IGNORE_CASE,
    )
    private val hidden = Regex("[\\p{C}\\p{Zl}\\p{Zp}&&[^\\u200C\\u200D]]")
    private val unseen = Regex("[\\p{Cf}\\p{M}]")

    /** Control and format characters can hide or turn around what a text says. Joiners are a part of some scripts. */
    fun isOneReadableLine(text: String): Boolean = !hidden.containsMatchIn(text)

    /** For texts that lie next to each other: a word of the first list with all of one of the second. */
    private val asking = listOf("enter", "type", "give", "send", "share", "tell", "provide", "confirm", "paste")
    private val secrets = listOf(
        "password", "passcode", "passphrase", "pin", "otp", "cvv", "cvc",
        "seed phrase", "recovery key", "recovery phrase",
    ).map { it.split(" ") }
    private val between = Regex("[^a-z0-9]+")

    /** A postal code is nothing secret. These before "code" say that it is one, or nothing about it. */
    private val codeKinds = setOf(
        "verification", "security", "onetime", "login", "signin", "access", "authentication",
        "confirmation", "2fa", "sms", "backup", "recovery",
    )
    private val smallWords = setOf(
        "the", "your", "a", "this", "that", "my", "our", "in", "me", "us", "it", "here", "please", "digit", "digits",
    )
    private val code = Regex("\\bcodes?\\b")
    private val joinedCode = Regex("\\b(${codeKinds.joinToString("|")})(codes?)\\b")

    fun askForSecret(texts: List<String>): Boolean = texts.any(::asksForSecret) || askTogether(texts)

    fun asksForSecret(text: String): Boolean = asks.containsMatchIn(plain(text))

    /** Accents, full-width letters and joiners must not hide a word. */
    private fun plain(text: String): String = Normalizer.normalize(text, Normalizer.Form.NFKD).replace(unseen, "")

    /**
     * Marks lie next to each other on the screen, so together they can say what none says alone. A person
     * reads them as they lie there, so their order in the request means nothing.
     */
    private fun askTogether(said: List<String>): Boolean {
        if (listOf(said, said.reversed()).any { asksForSecret(it.joinToString(" ")) }) return true
        val texts = said.map { plain(it).lowercase(Locale.ROOT).replace(between, " ").trim() }
            .filter { it.isNotEmpty() }.map { it.replace(joinedCode, "$1 $2") }
        val asks = asking.flatMap { word -> spelled(word, texts).map { word to it } }
        fun any(word: String) = spelled(word, texts) + spelled("${word}s", texts)
        val secret = secrets.any { words ->
            val found = words.fold(listOf(emptySet<Int>())) { sofar, word ->
                val parts = any(word)
                sofar.flatMap { one -> parts.map { one + it } }
            }
            // What one text says alone has been looked at.
            asks.any { (_, ask) -> found.any { (ask + it).size > 1 } }
        }
        if (secret) return true
        val named = texts.any { text -> wordsOf(text).any { it in codeKinds } }
        return any("code").filter { isNoOtherCode(texts, it) }.any { used ->
            asks.any { (word, ask) -> (ask + used).size > 1 && (named || asksForNothingElse(word, texts, ask)) }
        }
    }

    private fun wordsOf(text: String) = text.split(" ").filter { it.isNotEmpty() }

    private fun isNoOtherCode(texts: List<String>, used: Set<Int>): Boolean {
        val last = wordsOf(texts[used.first()].split(code).first()).lastOrNull()
        return used.size > 1 || last == null || last == "time" || last in codeKinds || last in smallWords || last in asking
    }

    private fun asksForNothingElse(word: String, texts: List<String>, used: Set<Int>): Boolean =
        used.size > 1 || wordsOf(texts[used.first()].split(Regex("\\b$word\\b")).last())
            .all { other -> other in smallWords || other.all(Char::isDigit) }

    /** The texts that have this word: one text, or some that have a part of it each. */
    private fun spelled(word: String, texts: List<String>, used: Set<Int> = emptySet()): List<Set<Int>> =
        texts.indices.filter { it !in used }.flatMap { index ->
            val text = texts[index]
            val now = used + index
            when {
                used.isEmpty() -> {
                    val whole = if (" $word " in " $text ") listOf(now) else emptyList()
                    whole + (1 until word.length).filter { " $text".endsWith(" ${word.take(it)}") }
                        .flatMap { spelled(word.drop(it), texts, now) }
                }
                "$text ".startsWith("$word ") -> listOf(now)
                word.startsWith(text) -> spelled(word.drop(text.length), texts, now)
                else -> emptyList()
            }
        }
}

/** Where a mark goes, in display pixels: an element's area, or one or two points. */
data class ScreenMarkTarget(
    val element: RectInt? = null,
    val point: Pair<Int, Int>? = null,
    val corner: Pair<Int, Int>? = null,
)

/** A mark as it is drawn, in display pixels. Only an arrow has a [tail] and a [tip]. */
data class MarkDrawing(
    val shape: String,
    val area: RectInt,
    val text: String?,
    val tail: Pair<Int, Int>? = null,
    val tip: Pair<Int, Int>? = null,
)

enum class LabelSide { RIGHT, LEFT, BELOW, ABOVE }

object MarkGeometry {
    private const val ROOM_DP = 6
    private const val POINT_AREA_DP = 56
    private const val ARROW_DP = 56

    fun drawing(mark: ScreenMark, target: ScreenMarkTarget, window: RectInt, density: Float): MarkDrawing {
        val place = target.element ?: requireNotNull(target.point).let { (x, y) -> RectInt(x, y, x, y) }
        return when (mark.shape) {
            ScreenMarkShapes.ARROW -> {
                val length = px(ARROW_DP, density)
                val (tail, tip) = if (target.element != null) {
                    arrowToEdge(target.element, window, length)
                } else {
                    arrowToPoint(place.left to place.top, window, length)
                }
                MarkDrawing(mark.shape, place, mark.text, tail, tip)
            }
            ScreenMarkShapes.LABEL -> MarkDrawing(mark.shape, place, mark.text)
            else -> MarkDrawing(mark.shape, around(target, place, density), mark.text)
        }
    }

    private fun around(target: ScreenMarkTarget, place: RectInt, density: Float): RectInt {
        val corner = target.corner
        if (corner != null) {
            return RectInt(
                min(place.left, corner.first),
                min(place.top, corner.second),
                max(place.left, corner.first),
                max(place.top, corner.second),
            )
        }
        val room = px(if (target.element != null) ROOM_DP else POINT_AREA_DP / 2, density)
        return RectInt(place.left - room, place.top - room, place.right + room, place.bottom + room)
    }

    /** Of the edges with room for the whole arrow outside them, the one nearest the window's middle. */
    private fun arrowToEdge(
        element: RectInt,
        window: RectInt,
        length: Int,
    ): Pair<Pair<Int, Int>, Pair<Int, Int>> {
        val edges = listOf(
            (element.centerX to element.top) to (0 to -1),
            (element.centerX to element.bottom) to (0 to 1),
            (element.left to element.centerY) to (-1 to 0),
            (element.right to element.centerY) to (1 to 0),
        ).map { (tip, way) -> (tip.first + way.first * length to tip.second + way.second * length) to tip }
        return edges
            .filter { (tail, tip) -> inside(tail, window) && inside(tip, window) }
            .minByOrNull { (_, tip) -> distance(tip, window.centerX to window.centerY) }
            // An element that fills the window has no outside, so the arrow comes from within it.
            ?: ((element.centerX to element.top + length) to (element.centerX to element.top))
    }

    private fun arrowToPoint(
        tip: Pair<Int, Int>,
        window: RectInt,
        length: Int,
    ): Pair<Pair<Int, Int>, Pair<Int, Int>> {
        val dx = (window.centerX - tip.first).toDouble()
        val dy = (window.centerY - tip.second).toDouble()
        val far = hypot(dx, dy)
        if (far < 1.0) return (tip.first to tip.second + length) to tip
        return (tip.first + (dx / far * length).roundToInt() to tip.second + (dy / far * length).roundToInt()) to tip
    }

    /** Where a mark's words go, so that they cover neither the mark nor what it points at. */
    fun labelPlace(mark: MarkDrawing, width: Int, height: Int, gap: Int, area: RectInt): Pair<Int, Int> {
        val tail = mark.tail
        val tip = mark.tip
        if (tail == null || tip == null) {
            val sides = if (mark.shape == ScreenMarkShapes.LABEL) {
                listOf(LabelSide.RIGHT, LabelSide.LEFT, LabelSide.BELOW, LabelSide.ABOVE)
            } else {
                listOf(LabelSide.BELOW, LabelSide.ABOVE, LabelSide.RIGHT, LabelSide.LEFT)
            }
            return beside(mark.area, width, height, gap, area, sides)
        }
        val dx = tail.first - tip.first
        val dy = tail.second - tip.second
        val across = if (dx >= 0) LabelSide.RIGHT else LabelSide.LEFT
        val along = if (dy >= 0) LabelSide.BELOW else LabelSide.ABOVE
        val sides = if (kotlin.math.abs(dx) > kotlin.math.abs(dy)) listOf(across, along) else listOf(along, across)
        return beside(RectInt(tail.first, tail.second, tail.first, tail.second), width, height, gap, area, sides)
    }

    /** The first of [sides] with room for a label, or as near to the first as [area] allows. */
    fun beside(
        anchor: RectInt,
        width: Int,
        height: Int,
        gap: Int,
        area: RectInt,
        sides: List<LabelSide>,
    ): Pair<Int, Int> {
        fun x(at: Int) = at.coerceIn(area.left, max(area.left, area.right - width))
        fun y(at: Int) = at.coerceIn(area.top, max(area.top, area.bottom - height))
        val places = sides.map { side ->
            when (side) {
                LabelSide.RIGHT -> anchor.right + gap to y(anchor.centerY - height / 2)
                LabelSide.LEFT -> anchor.left - gap - width to y(anchor.centerY - height / 2)
                LabelSide.BELOW -> x(anchor.centerX - width / 2) to anchor.bottom + gap
                LabelSide.ABOVE -> x(anchor.centerX - width / 2) to anchor.top - gap - height
            }
        }
        return places.firstOrNull { (left, top) -> x(left) == left && y(top) == top }
            ?: places.first().let { (left, top) -> x(left) to y(top) }
    }

    private fun px(dp: Int, density: Float): Int = (dp * density).roundToInt()

    private fun inside(point: Pair<Int, Int>, area: RectInt): Boolean =
        point.first in area.left..area.right && point.second in area.top..area.bottom

    private fun distance(a: Pair<Int, Int>, b: Pair<Int, Int>): Double =
        hypot((a.first - b.first).toDouble(), (a.second - b.second).toDouble())
}
