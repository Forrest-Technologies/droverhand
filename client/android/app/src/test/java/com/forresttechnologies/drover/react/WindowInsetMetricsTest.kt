package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class WindowInsetMetricsTest {

    @Test
    fun padsSystemBarsWhenKeyboardIsClosed() {
        val closed = RawInsetsPx(
            systemTop = 110,
            systemRight = 0,
            systemBottom = 63,
            systemLeft = 0,
            imeBottom = 0,
            imeVisible = false,
        )
        val padding = WindowInsetCalculator.computeHostPaddingPx(closed)
        assertEquals(padding.left, 0)
        assertEquals(padding.top, 110)
        assertEquals(padding.right, 0)
        assertEquals(padding.bottom, 63)
    }

    @Test
    fun padsFullImeWithoutSubtractingNavigationBar() {
        val openIme = RawInsetsPx(
            systemTop = 110,
            systemRight = 0,
            systemBottom = 63,
            systemLeft = 0,
            imeBottom = 872,
            imeVisible = true,
        )
        val padding = WindowInsetCalculator.computeHostPaddingPx(openIme)
        // SafeAreaView does not consume the navigation bar on Android, so the
        // host must keep the full keyboard height rather than 872-63.
        assertEquals(padding.top, 110)
        assertEquals(padding.bottom, 872)

        val closedIme = openIme.copy(imeBottom = 0, imeVisible = false)
        assertEquals(WindowInsetCalculator.computeHostPaddingPx(closedIme).bottom, 63)

        val smallerThanNav = openIme.copy(imeBottom = 40, imeVisible = true)
        assertEquals(WindowInsetCalculator.computeHostPaddingPx(smallerThanNav).bottom, 63)
    }

    @Test
    fun doesNotStackNavigationAndImeInsets() {
        val openIme = RawInsetsPx(
            systemTop = 74,
            systemRight = 0,
            systemBottom = 84,
            systemLeft = 0,
            imeBottom = 841,
            imeVisible = true,
        )
        val padding = WindowInsetCalculator.computeHostPaddingPx(openIme)
        assertEquals(padding.bottom, 841)
        assertTrue(padding.bottom < openIme.imeBottom + openIme.systemBottom)
    }

    @Test
    fun classifiesNarrowAndUnfoldedFoldableWindowSizes() {
        val narrow = WindowInsetCalculator.computeSnapshot(
            widthPx = 1080,
            heightPx = 2092,
            density = 2.625f,
            insets = RawInsetsPx(110, 0, 63, 0, 0, false),
            foldPosture = FoldPosture.NONE,
        )
        assertEquals(narrow.widthDp, 411.428, 0.01)
        assertEquals(narrow.sizeClass, "compact")
        assertFalse(narrow.imeVisible)
        assertEquals(narrow.hostBottomPaddingPx, 63)

        val unfolded = WindowInsetCalculator.computeSnapshot(
            widthPx = 2208,
            heightPx = 1840,
            density = 2.625f,
            insets = RawInsetsPx(74, 0, 84, 0, 841, true),
            foldPosture = FoldPosture(state = "half-opened", orientation = "vertical", isSeparating = true),
        )
        assertTrue(unfolded.widthDp >= WindowInsetCalculator.EXPANDED_MIN_WIDTH_DP)
        assertEquals(unfolded.sizeClass, "expanded")
        assertTrue(unfolded.imeVisible)
        assertEquals(unfolded.hostBottomPaddingPx, 841)
        assertEquals(unfolded.foldPosture.state, "half-opened")
        assertTrue(unfolded.foldPosture.isSeparating)
    }
}
