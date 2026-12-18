package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class WindowInsetMetricsTest {

    @Test
    fun subtractsSystemBottomFromImeToPreventDoublePadding() {
        val openIme = RawInsetsPx(
            systemTop = 96,
            systemRight = 0,
            systemBottom = 72,
            systemLeft = 0,
            imeBottom = 872,
            imeVisible = true,
        )
        // ReactSafeAreaView already pads 72px for navigation bar; host adds only 800px.
        assertEquals(WindowInsetCalculator.computeHostImePaddingPx(openIme), 800)

        val closedIme = openIme.copy(imeBottom = 0, imeVisible = false)
        assertEquals(WindowInsetCalculator.computeHostImePaddingPx(closedIme), 0)

        val smallerThanNav = openIme.copy(imeBottom = 40, imeVisible = true)
        assertEquals(WindowInsetCalculator.computeHostImePaddingPx(smallerThanNav), 0)
    }

    @Test
    fun classifiesNarrowAndUnfoldedFoldableWindowSizes() {
        val narrow = WindowInsetCalculator.computeSnapshot(
            widthPx = 1080,
            heightPx = 2400,
            density = 3.0f,
            insets = RawInsetsPx(120, 0, 72, 0, 0, false),
            foldPosture = FoldPosture.NONE,
        )
        assertEquals(narrow.widthDp, 360.0, 0.01)
        assertEquals(narrow.sizeClass, "compact")
        assertFalse(narrow.imeVisible)

        val unfolded = WindowInsetCalculator.computeSnapshot(
            widthPx = 2208,
            heightPx = 1840,
            density = 2.625f,
            insets = RawInsetsPx(84, 42, 63, 42, 700, true),
            foldPosture = FoldPosture(state = "half-opened", orientation = "vertical", isSeparating = true),
        )
        assertTrue(unfolded.widthDp >= WindowInsetCalculator.EXPANDED_MIN_WIDTH_DP)
        assertEquals(unfolded.sizeClass, "expanded")
        assertTrue(unfolded.imeVisible)
        assertEquals(unfolded.hostImePaddingPx, 637)
        assertEquals(unfolded.foldPosture.state, "half-opened")
        assertTrue(unfolded.foldPosture.isSeparating)
    }
}
