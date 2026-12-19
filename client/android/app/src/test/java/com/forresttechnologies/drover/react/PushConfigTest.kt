package com.forresttechnologies.drover.react

import java.util.UUID
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class PushConfigTest {

    private class Values(
        val project: String = UUID.randomUUID().toString(),
        val sender: String = "123456789012",
        val appId: String = "1:123456789012:android:0123456789abcdef",
        val apiKey: String = "AIza" + "a".repeat(35),
        val firebaseProject: String = "drover-sample",
    )

    private fun parse(values: Values) = PushConfig.fromValues(
        expoProjectId = values.project,
        firebaseAppId = values.appId,
        firebaseApiKey = values.apiKey,
        firebaseProjectId = values.firebaseProject,
        firebaseSenderId = values.sender,
    )

    @Test
    fun aCompleteValidSetConfiguresPush() {
        val values = Values()
        val config = parse(values)
        assertNotNull(config)
        assertEquals(config!!.expoProjectId, values.project)
        assertEquals(config.firebaseSenderId, values.sender)
    }

    @Test
    fun emptyAndMissingValuesLeavePushUnconfigured() {
        assertNull(PushConfig.fromValues("", "", "", "", ""))
        assertNull(PushConfig.fromValues(null, null, null, null, null))
        assertNull(PushConfig.fromValues("   ", "  ", " ", " ", " "))
    }

    @Test
    fun everyPartialSetLeavesPushUnconfigured() {
        val values = Values()
        assertNull(PushConfig.fromValues("", values.appId, values.apiKey, values.firebaseProject, values.sender))
        assertNull(PushConfig.fromValues(values.project, "", values.apiKey, values.firebaseProject, values.sender))
        assertNull(PushConfig.fromValues(values.project, values.appId, "", values.firebaseProject, values.sender))
        assertNull(PushConfig.fromValues(values.project, values.appId, values.apiKey, "", values.sender))
        assertNull(PushConfig.fromValues(values.project, values.appId, values.apiKey, values.firebaseProject, ""))
    }

    @Test
    fun malformedValuesLeavePushUnconfigured() {
        assertNull(parse(Values(project = "not-a-uuid")))
        assertNull(parse(Values(appId = "1:123456789012:ios:0123456789abcdef")))
        assertNull(parse(Values(apiKey = "AIza-short")))
        assertNull(parse(Values(firebaseProject = "Bad_Project")))
        assertNull(parse(Values(sender = "12ab", appId = "1:12ab:android:0123456789abcdef")))
    }

    @Test
    fun anApplicationIdFromAnotherProjectLeavesPushUnconfigured() {
        assertNull(parse(Values(sender = "999999999999")))
    }

    @Test
    fun theProjectIdMustBeAUuid() {
        assertTrue(PushConfig.expoProjectIdValid(UUID.randomUUID().toString()))
        assertTrue(PushConfig.expoProjectIdValid("  " + UUID.randomUUID() + " "))
        assertFalse(PushConfig.expoProjectIdValid(""))
        assertFalse(PushConfig.expoProjectIdValid(null))
        assertFalse(PushConfig.expoProjectIdValid("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee-extra"))
    }

    @Test
    fun printingTheConfigRevealsNothing() {
        val values = Values()
        val text = parse(values)!!.toString()
        assertFalse(text.contains(values.apiKey))
        assertFalse(text.contains(values.appId))
    }
}
