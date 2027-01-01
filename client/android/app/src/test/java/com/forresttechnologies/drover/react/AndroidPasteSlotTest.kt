package com.forresttechnologies.drover.react

import java.io.Closeable
import org.testng.Assert.assertEquals
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertSame
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidPasteSlotTest {
    private class Held : Closeable {
        var closed = 0
        override fun close() {
            closed += 1
        }
    }

    @Test
    fun aTicketTakesTheImageOnce() {
        val slot = AndroidPasteSlot<Held>()
        val image = Held()
        val ticket = slot.offer(image)!!

        assertSame(slot.take(ticket), image)
        assertNull(slot.take(ticket))
        assertEquals(image.closed, 0)
    }

    @Test
    fun aSecondPasteWaitsForTheFirstAndKeepsItsTicket() {
        val slot = AndroidPasteSlot<Held>()
        val first = Held()
        val ticket = slot.offer(first)!!

        assertNull(slot.offer(Held()))
        assertSame(slot.take(ticket), first)
    }

    @Test
    fun ticketsAreNeverReusedAfterAnImageIsTaken() {
        val slot = AndroidPasteSlot<Held>()
        val first = slot.offer(Held())!!
        slot.take(first)
        val second = slot.offer(Held())!!

        assertTrue(second != first)
        assertNull(slot.take(first))
        assertNotNull(slot.take(second))
    }

    @Test
    fun aTicketThatExpiresClosesTheImage() {
        val slot = AndroidPasteSlot<Held>()
        val image = Held()
        val ticket = slot.offer(image)!!

        slot.expire(ticket)

        assertEquals(image.closed, 1)
        assertNull(slot.take(ticket))
    }

    @Test
    fun anOldExpiryCannotCloseANewerImage() {
        val slot = AndroidPasteSlot<Held>()
        val old = slot.offer(Held())!!
        slot.take(old)
        val newer = Held()
        val ticket = slot.offer(newer)!!

        slot.expire(old)

        assertEquals(newer.closed, 0)
        assertSame(slot.take(ticket), newer)
    }

    @Test
    fun clearingClosesAWaitingImageOnce() {
        val slot = AndroidPasteSlot<Held>()
        val image = Held()
        val ticket = slot.offer(image)!!

        slot.clear()
        slot.clear()

        assertEquals(image.closed, 1)
        assertNull(slot.take(ticket))
    }
}
