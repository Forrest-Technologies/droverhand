package com.forresttechnologies.drover.react

import kotlin.math.max

/**
 * Pure window inset, IME padding, and foldable posture calculations.
 * Keeps ReactSafeAreaView responsible for system bars + cutouts while the host
 * applies only the excess IME bottom inset above the navigation bar (zero double padding).
 */
data class RawInsetsPx(
    val systemTop: Int,
    val systemRight: Int,
    val systemBottom: Int,
    val systemLeft: Int,
    val imeBottom: Int,
    val imeVisible: Boolean,
)

data class FoldPosture(
    val state: String,
    val orientation: String,
    val isSeparating: Boolean,
) {
    companion object {
        val NONE = FoldPosture(state = "none", orientation = "none", isSeparating = false)
    }
}

data class WindowMetricsSnapshot(
    val widthDp: Double,
    val heightDp: Double,
    val sizeClass: String,
    val topInsetDp: Double,
    val rightInsetDp: Double,
    val bottomInsetDp: Double,
    val leftInsetDp: Double,
    val imeBottomDp: Double,
    val imeVisible: Boolean,
    val hostImePaddingPx: Int,
    val foldPosture: FoldPosture,
)

object WindowInsetCalculator {
    // Matches App.tsx `wide = width >= 800` breakpoint for rail / unfolded layout.
    const val EXPANDED_MIN_WIDTH_DP = 800.0
    const val MEDIUM_MIN_WIDTH_DP = 600.0

    fun computeHostImePaddingPx(insets: RawInsetsPx): Int {
        if (!insets.imeVisible || insets.imeBottom <= 0) return 0
        return max(0, insets.imeBottom - insets.systemBottom)
    }

    fun classifyWidthDp(widthDp: Double): String = when {
        widthDp >= EXPANDED_MIN_WIDTH_DP -> "expanded"
        widthDp >= MEDIUM_MIN_WIDTH_DP -> "medium"
        else -> "compact"
    }

    fun computeSnapshot(
        widthPx: Int,
        heightPx: Int,
        density: Float,
        insets: RawInsetsPx,
        foldPosture: FoldPosture = FoldPosture.NONE,
    ): WindowMetricsSnapshot {
        val safeDensity = if (density > 0f) density.toDouble() else 1.0
        val widthDp = max(0, widthPx) / safeDensity
        val heightDp = max(0, heightPx) / safeDensity
        return WindowMetricsSnapshot(
            widthDp = widthDp,
            heightDp = heightDp,
            sizeClass = classifyWidthDp(widthDp),
            topInsetDp = max(0, insets.systemTop) / safeDensity,
            rightInsetDp = max(0, insets.systemRight) / safeDensity,
            bottomInsetDp = max(0, insets.systemBottom) / safeDensity,
            leftInsetDp = max(0, insets.systemLeft) / safeDensity,
            imeBottomDp = max(0, insets.imeBottom) / safeDensity,
            imeVisible = insets.imeVisible && insets.imeBottom > 0,
            hostImePaddingPx = computeHostImePaddingPx(insets),
            foldPosture = foldPosture,
        )
    }
}
