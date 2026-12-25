package com.forresttechnologies.drover.companion

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.util.TypedValue
import com.forresttechnologies.drover.companion.core.LabelSide
import com.forresttechnologies.drover.companion.core.MarkDrawing
import com.forresttechnologies.drover.companion.core.MarkGeometry
import com.forresttechnologies.drover.companion.core.RectInt
import com.forresttechnologies.drover.companion.core.ScreenFeedback
import com.forresttechnologies.drover.companion.core.ScreenMarkShapes
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Draws the bot's pointer and marks in display pixels, the same on the screen and in the picture for
 * the conversation. Made anew for each window or picture, so it holds the density of that moment.
 */
class FeedbackPainter(context: Context) {
    private val metrics = context.resources.displayMetrics
    private val density = metrics.density

    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = BLUE }
    private val shadowed = Paint(fill).apply { setShadowLayer(dp(3f), 0f, dp(1f), SHADOW) }
    private val white = stroke(WHITE, 1.5f)
    private val edge = stroke(WHITE, 6f)
    private val line = stroke(BLUE, 3f)
    private val words = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        color = WHITE
        textSize = TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP, 13f, metrics)
        typeface = Typeface.create(Typeface.DEFAULT, 600, false)
    }

    fun draw(canvas: Canvas, view: ScreenFeedback.View, area: RectInt) {
        view.marks?.let { shown ->
            faded(canvas, shown.alpha) { shown.marks.forEach { drawMark(canvas, it, area) } }
        }
        view.pointer?.let { pointer -> faded(canvas, pointer.alpha) { drawPointer(canvas, pointer, area) } }
    }

    private fun drawMark(canvas: Canvas, mark: MarkDrawing, area: RectInt) {
        val shape = when (mark.shape) {
            ScreenMarkShapes.CIRCLE -> Path().apply { addOval(mark.area.toRectF(), Path.Direction.CW) }
            ScreenMarkShapes.BOX -> Path().apply {
                addRoundRect(mark.area.toRectF(), dp(8f), dp(8f), Path.Direction.CW)
            }
            ScreenMarkShapes.ARROW -> arrow(mark)
            else -> null
        }
        if (shape != null) {
            canvas.drawPath(shape, edge)
            canvas.drawPath(shape, line)
        }
        val text = mark.text ?: return
        val label = layout(text, area)
        val (left, top) = MarkGeometry.labelPlace(
            mark, label.width + 2 * PAD_X.px, label.height + 2 * PAD_Y.px, GAP.px, area,
        )
        drawLabel(canvas, label, left, top)
    }

    private fun arrow(mark: MarkDrawing): Path? {
        val (tailX, tailY) = mark.tail ?: return null
        val (tipX, tipY) = mark.tip ?: return null
        val back = atan2((tailY - tipY).toDouble(), (tailX - tipX).toDouble())
        return Path().apply {
            moveTo(tailX.toFloat(), tailY.toFloat())
            lineTo(tipX.toFloat(), tipY.toFloat())
            for (turn in listOf(-0.55, 0.55)) {
                moveTo(tipX.toFloat(), tipY.toFloat())
                lineTo(tipX + (cos(back + turn) * dp(14f)).toFloat(), tipY + (sin(back + turn) * dp(14f)).toFloat())
            }
        }
    }

    private fun drawPointer(canvas: Canvas, pointer: ScreenFeedback.PointerView, area: RectInt) {
        val x = pointer.x.toFloat()
        val y = pointer.y.toFloat()
        pointer.ring?.let { part ->
            val radius = dp(8f + 20f * part)
            faded(canvas, 1f - part * 0.8f) {
                canvas.drawCircle(x, y, radius, edge)
                canvas.drawCircle(x, y, radius, line)
            }
        }
        val shape = Path().apply {
            moveTo(x, y)
            lineTo(x, y + dp(18f))
            lineTo(x + dp(4.6f), y + dp(13.8f))
            lineTo(x + dp(12.8f), y + dp(12.8f))
            close()
        }
        canvas.drawPath(shape, shadowed)
        canvas.drawPath(shape, white)
        val label = layout(pointer.label, area)
        val (left, top) = MarkGeometry.beside(
            RectInt(pointer.x, pointer.y + 6.px, pointer.x + 13.px, pointer.y + 30.px),
            label.width + 2 * PAD_X.px,
            label.height + 2 * PAD_Y.px,
            4.px,
            area,
            listOf(LabelSide.RIGHT, LabelSide.LEFT, LabelSide.BELOW, LabelSide.ABOVE),
        )
        drawLabel(canvas, label, left, top)
    }

    private fun drawLabel(canvas: Canvas, label: StaticLayout, left: Int, top: Int) {
        val pill = RectF(
            left.toFloat(),
            top.toFloat(),
            (left + label.width + 2 * PAD_X.px).toFloat(),
            (top + label.height + 2 * PAD_Y.px).toFloat(),
        )
        canvas.drawRoundRect(pill, dp(8f), dp(8f), shadowed)
        val saved = canvas.save()
        canvas.translate(pill.left + PAD_X.px, pill.top + PAD_Y.px)
        label.draw(canvas)
        canvas.restoreToCount(saved)
    }

    /** Eighty characters are wider than a phone, so a label may take more than one line. */
    private fun layout(text: String, area: RectInt): StaticLayout {
        val room = min(260.px, area.width - 2 * (PAD_X + GAP).px).coerceAtLeast(1)
        fun build(width: Int) = StaticLayout.Builder.obtain(text, 0, text.length, words, width)
            .setAlignment(Layout.Alignment.ALIGN_NORMAL)
            .setIncludePad(false)
            .build()
        val wrapped = build(room)
        val widest = (0 until wrapped.lineCount).maxOfOrNull { wrapped.getLineWidth(it) } ?: 0f
        return build((widest.toInt() + 1).coerceAtMost(room))
    }

    private inline fun faded(canvas: Canvas, alpha: Float, draw: () -> Unit) {
        if (alpha >= 1f) return draw()
        val saved = canvas.saveLayerAlpha(null, (alpha * 255).roundToInt())
        draw()
        canvas.restoreToCount(saved)
    }

    private fun stroke(ink: Int, width: Float) = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ink
        style = Paint.Style.STROKE
        strokeWidth = dp(width)
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }

    private fun dp(value: Float): Float = value * density
    private val Int.px: Int get() = (this * density).roundToInt()
    private fun RectInt.toRectF() = RectF(left.toFloat(), top.toFloat(), right.toFloat(), bottom.toFloat())

    private companion object {
        const val BLUE = 0xFF2858CD.toInt()
        const val WHITE = 0xFFFFFFFF.toInt()
        const val SHADOW = 0x59000000
        const val PAD_X = 8
        const val PAD_Y = 4
        const val GAP = 8
    }
}
