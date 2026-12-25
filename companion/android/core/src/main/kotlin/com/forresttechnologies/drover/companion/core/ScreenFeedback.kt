package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlin.math.roundToInt

/** The few words beside the bot's pointer. */
object ScreenStepWords {
    private const val MAX_NAME = 40
    private val unseen = Regex("[\\p{Cc}\\p{Cf}\\s\u2028\u2029]+")

    fun label(bot: String, words: String): String = "${clean(bot).ifEmpty { "A bot" }}: $words"

    fun named(verb: String, name: String?): String = "$verb ${clean(name.orEmpty())}".trim()

    fun key(name: String): String = when (name) {
        "super" -> "Press home"
        "escape" -> "Press back"
        "menu" -> "Press recents"
        else -> "Press $name"
    }

    private fun clean(text: String): String {
        val line = text.replace(unseen, " ").trim()
        if (line.codePointCount(0, line.length) <= MAX_NAME) return line
        return line.substring(0, line.offsetByCodePoints(0, MAX_NAME)).trim()
    }
}

/**
 * What the person sees of a bot on their screen: its pointer and its marks, and when each is gone.
 * Places are display pixels. It draws nothing itself, so its timing is tested without a phone.
 */
class ScreenFeedback(private val nowMs: () -> Long = { System.nanoTime() / 1_000_000L }) {
    data class PointerView(val x: Int, val y: Int, val label: String, val alpha: Float, val ring: Float?)

    data class MarksView(val marks: List<MarkDrawing>, val alpha: Float)

    /** [nextMs] is when to look again: 0 while something moves, null when nothing is left. */
    data class View(val pointer: PointerView?, val marks: MarksView?, val nextMs: Long?)

    private class Step(
        val from: Pair<Int, Int>?,
        val to: Pair<Int, Int>,
        val label: String,
        val press: Boolean,
        val at: Long,
    )

    private class Shown(val window: Int, val bounds: RectInt, val marks: List<MarkDrawing>, val until: Long)

    private var step: Step? = null
    private var shown: Shown? = null

    val isEmpty: Boolean
        @Synchronized get() = step == null && shown == null

    val markedWindow: Int?
        @Synchronized get() = shown?.window

    /** A step with no [place] of its own leaves the pointer where it is, or puts it at [otherwise]. */
    @Synchronized
    fun step(label: String, place: Pair<Int, Int>?, otherwise: Pair<Int, Int>, press: Boolean) {
        val now = nowMs()
        val here = step?.takeIf { now - it.at < POINTER_MS }?.let { position(it, now) }
        step = Step(here, place ?: here ?: otherwise, label, press, now)
    }

    @Synchronized
    fun show(window: Int, bounds: RectInt, marks: List<MarkDrawing>, seconds: Int) {
        shown = if (marks.isEmpty()) null else Shown(window, bounds, marks, nowMs() + seconds * 1000L)
    }

    /**
     * Marks belong to a window at one place. When it moved, is gone, or has one of the windows [above]
     * it over a mark, they would point at something else.
     */
    @Synchronized
    fun windowNow(window: Int, bounds: RectInt?, above: List<RectInt> = emptyList()) {
        val now = shown?.takeIf { it.window == window } ?: return
        val covered = now.marks.any { mark -> above.any { it.contains(mark.area.centerX, mark.area.centerY) } }
        if (now.bounds != bounds || covered) shown = null
    }

    @Synchronized
    fun clear() {
        step = null
        shown = null
    }

    @Synchronized
    fun view(reducedMotion: Boolean): View {
        val now = nowMs()
        val waits = mutableListOf<Long>()
        val pointer = step?.let { current ->
            val age = now - current.at
            if (age >= POINTER_MS) {
                step = null
                return@let null
            }
            val ring = if (current.press && age < RING_MS) age.toFloat() / RING_MS else null
            val fades = POINTER_MS - FADE_MS
            waits += when {
                reducedMotion -> if (ring != null) RING_MS - age else POINTER_MS - age
                ring != null || (current.from != null && age < FLIGHT_MS) || age >= fades -> 0L
                else -> fades - age
            }
            val (x, y) = if (reducedMotion) current.to else position(current, now)
            PointerView(
                x,
                y,
                current.label,
                if (reducedMotion) 1f else fade(POINTER_MS - age),
                // Without motion the ring still says that something was pressed. It only stands still.
                if (reducedMotion) ring?.let { 0.5f } else ring,
            )
        }
        val marks = shown?.let { current ->
            val left = current.until - now
            if (left <= (if (reducedMotion) 0L else -FADE_MS)) {
                shown = null
                return@let null
            }
            waits += maxOf(left, 0L)
            MarksView(current.marks, fade(left + FADE_MS))
        }
        return View(pointer, marks, waits.minOrNull())
    }

    /**
     * What to draw into the picture for the conversation. The pointer of a step since [sinceMs] is
     * in it even when it has faded meanwhile, since the picture is of that step.
     */
    @Synchronized
    fun forPicture(window: Int, crop: RectInt, sinceMs: Long): View {
        val now = nowMs()
        val pointer = step
            ?.takeIf { (it.at >= sinceMs || now - it.at < POINTER_MS) && crop.contains(it.to.first, it.to.second) }
            ?.let { PointerView(it.to.first, it.to.second, it.label, 1f, null) }
        val marks = shown?.takeIf { it.window == window && now < it.until }?.let { MarksView(it.marks, 1f) }
        return View(pointer, marks, null)
    }

    fun now(): Long = nowMs()

    private fun position(step: Step, now: Long): Pair<Int, Int> {
        val from = step.from ?: return step.to
        val rest = 1.0 - ((now - step.at).toDouble() / FLIGHT_MS).coerceIn(0.0, 1.0)
        val part = 1.0 - rest * rest * rest
        fun between(a: Int, b: Int) = (a + (b - a) * part).roundToInt()
        return between(from.first, step.to.first) to between(from.second, step.to.second)
    }

    private fun fade(left: Long): Float = (left.toFloat() / FADE_MS).coerceIn(0f, 1f)

    private companion object {
        const val POINTER_MS = 2500L
        const val FADE_MS = 300L
        const val FLIGHT_MS = 180L
        const val RING_MS = 400L
    }
}

/** Which jobs are followed by a picture for the person's own conversation. */
object ScreenFrames {
    const val MAX_SIDE = 960
    const val QUALITY = 70
    const val MAX_BYTES = 512 * 1024
    private const val BAR_DP = 72

    private val kinds = setOf(
        "screen_tree",
        "screen_look",
        "screen_click",
        "screen_type",
        "screen_key",
        "screen_scroll",
        "screen_repeat",
        "screen_queue",
        "screen_show",
    )

    fun wanted(job: ConnectorJobAssignment, outcome: LocalJobOutcome): Boolean {
        val asked = (job.request as? JsonObject)?.get("frame") as? JsonPrimitive ?: return false
        if (asked.isString || asked.booleanOrNull != true) return false
        if (job.kind !in kinds || window(job) == null || outcome.isError) return false
        val result = outcome.result as? JsonObject ?: return false
        if ((result["done"] as? JsonPrimitive)?.booleanOrNull == false) return false
        val stop = (result["stop"] as? JsonPrimitive)?.content
        return stop == null || stop == ScreenQueueStops.DONE
    }

    /**
     * Whether a window of the system is only its bar with the clock or the navigation buttons, which
     * lies over every app. The notifications and the keyboard are larger or away from the edge.
     */
    fun isSystemBar(bounds: RectInt, display: RectInt, density: Float): Boolean {
        val thin = (BAR_DP * density).roundToInt()
        val across = bounds.left <= display.left && bounds.right >= display.right && bounds.height <= thin &&
            (bounds.top <= display.top || bounds.bottom >= display.bottom)
        val upright = bounds.top <= display.top && bounds.bottom >= display.bottom && bounds.width <= thin &&
            (bounds.left <= display.left || bounds.right >= display.right)
        return across || upright
    }

    /** The window the job named. A look at the whole display has none, and gets no picture. */
    fun window(job: ConnectorJobAssignment): String? =
        ((job.request as? JsonObject)?.get("window") as? JsonPrimitive)
            ?.takeIf { it.isString }?.content?.takeIf { it.isNotBlank() }
}
