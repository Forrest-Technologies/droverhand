package com.forresttechnologies.drover.companion

import android.accessibilityservice.AccessibilityService
import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.PixelFormat
import android.os.Handler
import android.os.Looper
import android.view.Choreographer
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.view.accessibility.AccessibilityWindowInfo
import com.forresttechnologies.drover.companion.core.MarkDrawing
import com.forresttechnologies.drover.companion.core.RectInt
import com.forresttechnologies.drover.companion.core.ScreenFeedback
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.UUID

/**
 * The window over the whole display that holds the bot's pointer and marks. It is there only while
 * it has something to show, and takes no touch and no focus. Android counts an accessibility overlay
 * as a trusted window, so an app that rejects covered touches still takes the ones beneath it.
 */
class ScreenOverlay(private val service: AccessibilityService) {
    private val feedback = ScreenFeedback()
    private val main = Handler(Looper.getMainLooper())
    private val look = Runnable { refresh() }

    // Used on the main thread only.
    private var view: FeedbackView? = null
    private var hidden = 0
    private var closed = false

    val isEmpty: Boolean get() = feedback.isEmpty
    val markedWindow: Int? get() = feedback.markedWindow

    fun now(): Long = feedback.now()

    fun step(label: String, place: Pair<Int, Int>?, otherwise: Pair<Int, Int>, press: Boolean) {
        if (CompanionRuntime.isPaused()) return
        feedback.step(label, place, otherwise, press)
        main.post(look)
    }

    fun show(window: Int, bounds: RectInt, marks: List<MarkDrawing>, seconds: Int) {
        if (CompanionRuntime.isPaused()) return
        feedback.show(window, bounds, marks, seconds)
        main.post(look)
    }

    fun windowNow(window: Int, bounds: RectInt?, above: List<RectInt>) {
        feedback.windowNow(window, bounds, above)
        main.post(look)
    }

    fun forPicture(window: Int, crop: RectInt, sinceMs: Long): ScreenFeedback.View =
        feedback.forPicture(window, crop, sinceMs)

    fun clear() {
        feedback.clear()
        main.post(look)
    }

    fun close() {
        closed = true
        feedback.clear()
        main.removeCallbacks(look)
        detach()
    }

    /**
     * Runs [capture] while nothing of this overlay is on the display. A picture of the display holds
     * every overlay, and a bot must not take its own marks for a part of the app.
     */
    suspend fun <T> without(capture: suspend () -> T): T {
        var hiding = false
        try {
            withContext(Dispatchers.Main) {
                hidden++
                hiding = true
                view?.let { awaitEmpty(it) }
            }
            return capture()
        } finally {
            if (hiding) {
                main.post {
                    hidden--
                    refresh()
                }
            }
        }
    }

    private suspend fun awaitEmpty(shown: View) {
        val drawn = CompletableDeferred<Unit>()
        shown.viewTreeObserver.registerFrameCommitCallback { drawn.complete(Unit) }
        shown.invalidate()
        val emptied = withTimeoutOrNull(EMPTY_WAIT_MS) {
            drawn.await()
            // The empty frame is handed over now and is on the display with the next one.
            repeat(2) { nextFrame() }
        }
        if (emptied == null) {
            // Without a sign that it was drawn, only taking the window away is certain.
            detach()
            delay(DETACH_WAIT_MS)
        }
    }

    private suspend fun nextFrame() {
        val frame = CompletableDeferred<Unit>()
        Choreographer.getInstance().postFrameCallback { frame.complete(Unit) }
        frame.await()
    }

    private fun refresh() {
        if (closed || hidden > 0) return
        if (CompanionRuntime.isPaused()) feedback.clear()
        if (feedback.view(reducedMotion()).nextMs == null) detach() else (view ?: attach())?.invalidate()
    }

    private fun attach(): FeedbackView? {
        val wm = service.getSystemService(WindowManager::class.java) ?: return null
        val made = FeedbackView(service)
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS or
                WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
            setFitInsetsTypes(0)
            title = TITLE
        }
        return try {
            wm.addView(made, params)
            made.also { view = it }
        } catch (_: Exception) {
            // The bot's work goes on where Android gives no overlay.
            feedback.clear()
            null
        }
    }

    private fun detach() {
        val shown = view ?: return
        view = null
        main.removeCallbacks(look)
        try {
            service.getSystemService(WindowManager::class.java)?.removeViewImmediate(shown)
        } catch (_: Exception) {
            // Android already took the window away.
        }
    }

    /** "Remove animations" in Android's settings turns animators off. */
    private fun reducedMotion(): Boolean = !ValueAnimator.areAnimatorsEnabled()

    private inner class FeedbackView(context: Context) : View(context) {
        private val painter = FeedbackPainter(context)
        private val corner = IntArray(2)

        init {
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        }

        override fun onSizeChanged(width: Int, height: Int, oldWidth: Int, oldHeight: Int) {
            super.onSizeChanged(width, height, oldWidth, oldHeight)
            // The display turned or folded, so every place on it means something else now.
            if (oldWidth > 0 && oldHeight > 0) clear()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            if (hidden > 0 || CompanionRuntime.isPaused()) return
            val now = feedback.view(reducedMotion())
            getLocationOnScreen(corner)
            canvas.translate(-corner[0].toFloat(), -corner[1].toFloat())
            painter.draw(canvas, now, RectInt(corner[0], corner[1], corner[0] + width, corner[1] + height))
            when (val next = now.nextMs) {
                0L -> postInvalidateOnAnimation()
                else -> {
                    main.removeCallbacks(look)
                    main.postDelayed(look, next ?: 0L)
                }
            }
        }
    }

    companion object {
        private const val EMPTY_WAIT_MS = 300L
        private const val DETACH_WAIT_MS = 50L

        /** Another service's overlay can cover an app. Android tells no more of one than its title. */
        val TITLE = "DroverHand ${UUID.randomUUID()}"

        fun isOwn(window: AccessibilityWindowInfo): Boolean =
            window.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY && window.title?.toString() == TITLE
    }
}
