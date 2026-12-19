package com.forresttechnologies.drover.react

import kotlin.math.max

/**
 * Pure window inset, IME padding, and foldable posture calculations.
 * The shared client's React Native SafeAreaView is a no-op View on Android, so
 * this host owns system bars, cutouts, and the IME. Bottom padding is the larger
 * of the navigation bar and the keyboard, which keeps the composer clear without
 * stacking those two insets.
 */
data class RawInsetsPx(
    val systemTop: Int,
    val systemRight: Int,
    val systemBottom: Int,
    val systemLeft: Int,
    val imeBottom: Int,
    val imeVisible: Boolean,
)

data class HostPaddingPx(
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int,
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
    val hostBottomPaddingPx: Int,
    val foldPosture: FoldPosture,
)

object WindowInsetCalculator {
    // Matches App.tsx `wide = width >= 800` breakpoint for rail / unfolded layout.
    const val EXPANDED_MIN_WIDTH_DP = 800.0
    const val MEDIUM_MIN_WIDTH_DP = 600.0

    fun computeHostPaddingPx(insets: RawInsetsPx): HostPaddingPx {
        val imeBottom = if (insets.imeVisible) max(0, insets.imeBottom) else 0
        return HostPaddingPx(
            left = max(0, insets.systemLeft),
            top = max(0, insets.systemTop),
            right = max(0, insets.systemRight),
            bottom = max(max(0, insets.systemBottom), imeBottom),
        )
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
        val hostPadding = computeHostPaddingPx(insets)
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
            hostBottomPaddingPx = hostPadding.bottom,
            foldPosture = foldPosture,
        )
    }
}
