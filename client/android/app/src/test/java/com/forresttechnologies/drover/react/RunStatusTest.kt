package com.forresttechnologies.drover.react

import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.module.annotations.ReactModule
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.Assert.expectThrows
import org.testng.annotations.Test

class RunStatusTest {
    private val first = "11111111-1111-4111-8111-111111111111"
    private val second = "22222222-2222-4222-8222-222222222222"

    @Test
    fun bridgeExposesOnlyTheThreePromiseMethods() {
        val module = DroverRunStatusModule::class.java
        assertEquals(module.getAnnotation(ReactModule::class.java)?.name, "DroverRunStatus")
        val exported = module.declaredMethods.filter { it.isAnnotationPresent(ReactMethod::class.java) }
        val string = String::class.java
        val promise = Promise::class.java
        assertEquals(
            exported.associate { it.name to it.parameterTypes.toList() },
            mapOf(
                "show" to listOf(string, string, promise),
                "end" to listOf(string, promise),
                "clear" to listOf(promise),
            ),
        )
    }

    @Test
    fun onlyPhaseChangesRenewTheNotice() {
        val phases = mutableListOf<RunPhase>()
        val status = RunStatus(phases::add) { error("Phase changes update in place.") }
        status.show(first, "running")
        status.show(first, "running")
        status.show(first, "waiting")
        status.show(first, "waiting")
        status.show(first, "running")
        assertEquals(phases, listOf(RunPhase.RUNNING, RunPhase.WAITING, RunPhase.RUNNING))
    }

    @Test
    fun aLateEndCannotDismissTheReplacementEvenInTheSamePhase() {
        var cancellations = 0
        val phases = mutableListOf<RunPhase>()
        val status = RunStatus(phases::add) { cancellations++ }
        status.show(first, "running")
        status.show(second, "running")
        status.end(first)
        assertEquals(cancellations, 0)
        assertEquals(phases.size, 2)
        status.end(second)
        status.end(second)
        assertEquals(cancellations, 1)
    }

    @Test
    fun clearRemovesOrphansAndResetsTheOwner() {
        var cancellations = 0
        val phases = mutableListOf<RunPhase>()
        val status = RunStatus(phases::add) { cancellations++ }
        status.clear()
        status.show(first, "waiting")
        status.clear()
        status.end(first)
        status.show(first, "waiting")
        assertEquals(cancellations, 2)
        assertEquals(phases.size, 2)
    }

    @Test
    fun blockedUpdatesRemoveOldStatusAndAllowRetry() {
        var enabled = true
        var cancellations = 0
        val status = RunStatus({ enabled }) { cancellations++ }
        status.show(first, "running")
        enabled = false
        status.show(second, "waiting")
        status.end(second)
        assertEquals(cancellations, 1)
        enabled = true
        status.show(second, "waiting")
        status.end(second)
        assertEquals(cancellations, 2)
    }

    @Test
    fun invalidInputNeverReachesTheNotification() {
        val phases = mutableListOf<RunPhase>()
        val status = RunStatus(phases::add) { error("Invalid input cannot dismiss a run.") }
        expectThrows(IllegalArgumentException::class.java) { status.show(" ", "running") }
        expectThrows(IllegalArgumentException::class.java) { status.show("first", "running") }
        expectThrows(IllegalArgumentException::class.java) { status.show(first, "other text") }
        expectThrows(IllegalArgumentException::class.java) {
            status.show("00000000-0000-0000-0000-000000000000", "running")
        }
        status.end("first")
        assertTrue(phases.isEmpty())
        assertFalse(RunStatus.isRunId("first"))
        assertTrue(RunStatus.isRunId(first))
    }

    @Test
    fun aRunStatusTapCarriesOnlyTheWakeKind() {
        assertEquals(PushWake.kindOf(mapOf(PushWake.KIND to "wake", "runId" to first, "url" to "https://example.invalid")), "wake")
        assertEquals(DroverRunStatusModule.NOTIFICATION_ID, 0x44_52)
    }
}
