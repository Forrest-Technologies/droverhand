package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class PushWakeTest {

    @Test
    fun aWakeKindPassesThroughAlone() {
        val data = mapOf("kind" to "wake", "url" to "https://example.invalid/x", "threadId" to "t-1")
        assertEquals(PushWake.kindOf(data), "wake")
    }

    @Test
    fun anExpoBodyCarriesTheKindAsJson() {
        val body = """{"kind":"wake","threadId":"t-1","url":"https://example.invalid/x"}"""
        assertEquals(PushWake.kindOf(mapOf("body" to body, "message" to "hello")), "wake")
    }

    @Test
    fun aPayloadWithoutAKindIsNotAWake() {
        assertNull(PushWake.kindOf(emptyMap()))
        assertNull(PushWake.kindOf(mapOf("url" to "https://example.invalid/x", "threadId" to "t-1")))
        assertNull(PushWake.kindOf(mapOf("body" to "{}")))
        assertNull(PushWake.kindOf(mapOf("body" to "not json")))
    }

    @Test
    fun aMalformedKindIsRefusedAndDoesNotFallBackToTheBody() {
        assertNull(PushWake.kindOf(mapOf("kind" to "")))
        assertNull(PushWake.kindOf(mapOf("kind" to "Wake")))
        assertNull(PushWake.kindOf(mapOf("kind" to "wake now")))
        assertNull(PushWake.kindOf(mapOf("kind" to "x".repeat(33))))
        assertNull(PushWake.kindOf(mapOf("kind" to "../etc", "body" to """{"kind":"wake"}""")))
        assertNull(PushWake.kindOf(mapOf("body" to """{"kind":"https://example.invalid/x"}""")))
    }

    @Test
    fun nullValuesAreIgnored() {
        assertNull(PushWake.kindOf(mapOf("kind" to null, "body" to null)))
    }

    @Test
    fun displayTextIsBoundedAndFreeOfControlCharacters() {
        assertEquals(PushWake.displayText(null, "fallback", 10), "fallback")
        assertEquals(PushWake.displayText("   ", "fallback", 10), "fallback")
        assertEquals(PushWake.displayText("a\u0000b\nc", "fallback", 10), "abc")
        assertEquals(PushWake.displayText("abcdefghijkl", "fallback", 5), "abcde")
    }

    @Test
    fun permissionNamesFollowTheAndroidRules() {
        assertEquals(PushPermission.name(34, notificationsEnabled = true, requestedBefore = false), "granted")
        assertEquals(PushPermission.name(34, notificationsEnabled = false, requestedBefore = false), "undetermined")
        assertEquals(PushPermission.name(34, notificationsEnabled = false, requestedBefore = true), "denied")
        assertEquals(PushPermission.name(32, notificationsEnabled = false, requestedBefore = false), "denied")
        assertEquals(PushPermission.name(26, notificationsEnabled = true, requestedBefore = false), "granted")
    }
}

class PushWakeHubTest {

    private class Listener(var running: Boolean) : PushWakeListener {
        val wakes = mutableListOf<String>()
        var rotations = 0

        override fun deliverWake(kind: String): Boolean {
            if (!running) return false
            wakes.add(kind)
            return true
        }

        override fun deliverRotated() {
            rotations += 1
        }
    }

    @Test
    fun aColdStartTapIsKeptUntilCleared() {
        val hub = PushWakeHub()
        assertTrue(hub.pendingWake().isEmpty())
        hub.tapped("wake")
        assertEquals(hub.pendingWake(), mapOf("kind" to "wake"))
        hub.clearPendingWake()
        assertTrue(hub.pendingWake().isEmpty())
    }

    @Test
    fun aLiveTapIsDeliveredAndNotKept() {
        val hub = PushWakeHub()
        val listener = Listener(running = true)
        hub.attach(listener)
        hub.tapped("wake")
        assertEquals(listener.wakes, listOf("wake"))
        assertTrue(hub.pendingWake().isEmpty())
    }

    @Test
    fun aTapWhileJavaScriptIsNotRunningIsKept() {
        val hub = PushWakeHub()
        val listener = Listener(running = false)
        hub.attach(listener)
        hub.tapped("wake")
        assertTrue(listener.wakes.isEmpty())
        assertEquals(hub.pendingWake(), mapOf("kind" to "wake"))
    }

    @Test
    fun aReceivedWakeIsNeverKept() {
        val hub = PushWakeHub()
        hub.received("wake")
        assertTrue(hub.pendingWake().isEmpty())
        val listener = Listener(running = true)
        hub.attach(listener)
        hub.received("wake")
        assertEquals(listener.wakes, listOf("wake"))
        assertTrue(hub.pendingWake().isEmpty())
    }

    @Test
    fun rotationReachesOnlyAnAttachedListener() {
        val hub = PushWakeHub()
        hub.rotated()
        val listener = Listener(running = true)
        hub.attach(listener)
        hub.rotated()
        assertEquals(listener.rotations, 1)
    }

    @Test
    fun aDetachedListenerHearsNothing() {
        val hub = PushWakeHub()
        val first = Listener(running = true)
        val second = Listener(running = true)
        hub.attach(first)
        hub.attach(second)
        hub.detach(first)
        hub.rotated()
        assertEquals(second.rotations, 1)
        hub.detach(second)
        hub.rotated()
        assertEquals(second.rotations, 1)
        assertFalse(hub.pendingWake().containsKey("kind"))
    }
}
