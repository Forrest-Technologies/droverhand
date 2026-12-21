package com.forresttechnologies.drover.companion.core

import org.testng.Assert.assertEquals
import org.testng.annotations.Test

class SimSetupTests {
    @Test
    fun setup_remains_available_before_provider_connection_and_after_pause() {
        assertEquals(simSetup(37, false, false, false, false), SimSetup.OFF)
        assertEquals(simSetup(36, false, false, true, true), SimSetup.PAUSED)
        assertEquals(simSetup(37, false, false, false, true), SimSetup.RECHECK)
    }

    @Test
    fun older_android_and_active_setup_do_not_offer_another_setup() {
        assertEquals(simSetup(35, false, false, false, false), SimSetup.UNAVAILABLE)
        assertEquals(simSetup(37, true, true, false, true), SimSetup.CHECKING)
        assertEquals(simSetup(36, false, true, false, true), SimSetup.ENABLED)
    }
}
