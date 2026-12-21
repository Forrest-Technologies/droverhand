package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertNull
import org.testng.annotations.Test

class UnifiedPushWakeTest {
    private val user = "22222222-2222-4222-8222-222222222222"
    private val thread = "11111111-1111-4111-8111-111111111111"

    @Test
    fun aKnownWakeForThisPersonIsAccepted() {
        val wake = UnifiedPushWake.read(
            """{"kind":"run.finished","thread":"$thread","user":"$user","url":"https://evil.example"}""".toByteArray(),
            user,
        )
        assertEquals(wake?.kind, "run.finished")
        assertEquals(wake?.thread, thread)
        assertEquals(wake.toString(), "Wake")
    }

    @Test
    fun anotherPersonOrAnUnknownKindIsIgnored() {
        assertNull(
            UnifiedPushWake.read(
                """{"kind":"run.finished","thread":"$thread","user":"33333333-3333-4333-8333-333333333333"}""".toByteArray(),
                user,
            ),
        )
        assertNull(UnifiedPushWake.read("""{"kind":"chat","thread":"$thread","user":"$user"}""".toByteArray(), user))
        assertNull(UnifiedPushWake.read("""{"kind":"run.finished","thread":"nope","user":"$user"}""".toByteArray(), user))
    }
}
