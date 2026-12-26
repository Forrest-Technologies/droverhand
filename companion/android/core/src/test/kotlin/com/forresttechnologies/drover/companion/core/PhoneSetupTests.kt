package com.forresttechnologies.drover.companion.core

import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class PhoneSetupTests {
    @Test
    fun theAccessibilityStepNamesItsReason() {
        val blocked = accessibilitySetup(on = false, advancedProtection = true, onACall = true)
        assertEquals(blocked, AccessibilitySetup.ADVANCED_PROTECTION)
        assertTrue(blocked.sentence.contains("Advanced Protection"))
        val calling = accessibilitySetup(on = false, advancedProtection = false, onACall = true)
        assertTrue(calling.sentence.contains("End the call"))
        assertEquals(accessibilitySetup(on = false, advancedProtection = false, onACall = false), AccessibilitySetup.OFF)
        // A bot's own call, or a phone that was enrolled later, takes nothing back that is on.
        assertEquals(accessibilitySetup(on = true, advancedProtection = true, onACall = true), AccessibilitySetup.ON)
    }

    @Test
    fun restrictedSettingsAreNamedOnlyWhereTheyCanBeTheReason() {
        assertTrue(mayNeedRestrictedSettings(33, AccessibilitySetup.OFF))
        assertFalse(mayNeedRestrictedSettings(32, AccessibilitySetup.OFF))
        for (other in AccessibilitySetup.entries - AccessibilitySetup.OFF) {
            assertFalse(mayNeedRestrictedSettings(36, other), "$other")
        }
    }

    @Test
    fun batteryOptimizationIsOptionalAndSaysWhatToChoose() {
        assertTrue(batterySentence(unrestricted = false).startsWith("Optional."))
        assertTrue(batterySentence(unrestricted = false).contains("choose not to optimize it"))
        assertTrue(batterySentence(unrestricted = true).startsWith("On."))
    }

    @Test
    fun callsAreAskedForOnlyAfterSimSetup() {
        assertEquals(
            SimSetup.entries.filter { it.takesCalls },
            listOf(SimSetup.ENABLED, SimSetup.RECHECK),
        )
    }
}
