package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertNull
import org.testng.annotations.Test

class PendingShareTest {
    @Test
    fun overlappingOffersWakeOnceSoAnEmptyReadCannotReplaceTheNewestReview() {
        val inbox = PendingShare<String>()
        var wakes = 0
        assertNull(inbox.take())
        inbox.offer("first") { wakes++ }
        inbox.offer("second") { wakes++ }
        assertEquals(1, wakes)
        assertEquals("second", inbox.take())
        inbox.offer("third") { wakes++ }
        assertEquals(2, wakes)
        assertEquals("third", inbox.take())
        assertNull(inbox.take())
    }

    @Test
    fun startupDrainsOnceAndResetDropsBothPendingAndBetweenAccountOffers() {
        val inbox = PendingShare<String>()
        inbox.offer("cold") { error("Startup already takes the share") }
        assertEquals("cold", inbox.take())
        assertNull(inbox.take())
        inbox.offer("old account") {}
        inbox.reset()
        inbox.offer("between accounts") { error("No active listener") }
        assertNull(inbox.take())
        var wakes = 0
        inbox.offer("new account") { wakes++ }
        assertEquals(1, wakes)
        assertEquals("new account", inbox.take())
    }
}
