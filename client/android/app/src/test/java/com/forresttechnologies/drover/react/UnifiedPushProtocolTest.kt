package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class UnifiedPushProtocolTest {
    @Test
    fun installedDistributorsExcludeThisAppAndInvalidIds() {
        val found = listOf(
            UnifiedPushProtocol.Distributor("com.forresttechnologies.drover.react", "DroverHand"),
            UnifiedPushProtocol.Distributor("org.example.distributor", "Example"),
            UnifiedPushProtocol.Distributor("not a package", "Bad"),
            UnifiedPushProtocol.Distributor("org.example.distributor", "Example again"),
        )
        val installed = UnifiedPushProtocol.installed(found, "com.forresttechnologies.drover.react")
        assertEquals(installed.map { it.id }, listOf("org.example.distributor"))
    }

    @Test
    fun endpointsMustBeHttpsWithoutCredentialsOrFragments() {
        assertTrue(UnifiedPushProtocol.isEndpoint("https://push.example.invalid/up/1"))
        assertFalse(UnifiedPushProtocol.isEndpoint("http://push.example.invalid/up/1"))
        assertFalse(UnifiedPushProtocol.isEndpoint("https://user:pass@push.example.invalid/up/1"))
        assertFalse(UnifiedPushProtocol.isEndpoint("https://push.example.invalid/up/1#x"))
        assertFalse(UnifiedPushProtocol.isEndpoint("https://push.example.invalid/up/\n1"))
        assertFalse(UnifiedPushProtocol.isEndpoint(""))
    }

    @Test
    fun aSenderOtherThanTheSavedDistributorIsRefused() {
        assertTrue(UnifiedPushProtocol.acceptsSender("org.example.distributor", null))
        assertTrue(UnifiedPushProtocol.acceptsSender("org.example.distributor", "org.example.distributor"))
        assertFalse(UnifiedPushProtocol.acceptsSender("org.example.distributor", "org.other.distributor"))
    }
}
