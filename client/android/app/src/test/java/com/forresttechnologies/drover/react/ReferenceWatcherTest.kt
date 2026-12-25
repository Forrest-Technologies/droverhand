package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.annotations.Test

class ReferenceWatcherTest {
    @Test
    fun replacementsReportOldOffsetsEvenWhenPasteHasMovedTheCaret() {
        val ranges = mutableListOf<Pair<Int, Int>>()
        val text = "Ask @Café 🌱"
        val watcher = ReferenceWatcher { start, end -> ranges.add(start to end) }
        val count = text.length - 4
        watcher.beforeTextChanged(text, 4, count, count)
        watcher.beforeTextChanged(text, 0, text.length, text.length + 7)
        watcher.beforeTextChanged(text, 4, count, 0)
        watcher.beforeTextChanged(text, 4, 0, count)
        assertEquals(ranges, listOf(4 to text.length, 0 to text.length))
    }
}
