package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.cancel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class ScreenQueueTests {
    private companion object {
        const val RUN = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        const val TALK = "cccccccccccccccccccccccccccccccc"
        val JPEG = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0xE0.toByte(), 0x00)
        val TREE = "window \"Inbox (sample)\"\nbutton \"Reply\" [e12]\nbutton \"Search\" [e13]"
    }

    private class FakeScreen : ScreenDriver {
        override val displayWidth: Int = 1080
        override val displayHeight: Int = 2400
        override var setupProblem: String? = null
        var locked: Boolean = false
        var paused: Boolean = false
        override val isLocked: Boolean get() = locked
        override val isPaused: Boolean get() = paused
        override val phoneName: String = "Sam's phone"

        val calls = mutableListOf<String>()
        val actions = mutableListOf<String>()
        val cleared = mutableListOf<String>()
        val consent = mutableListOf<Boolean>()
        var consentCalls = 0
        var decision: Boolean? = null
        var onConsent: () -> Unit = {}

        override fun conversationDecision(conversationId: String): Boolean? =
            if (conversationId == TALK) decision else null

        var treeReads = 0
        var onTree: (Int) -> String = { TREE }
        var onAction: suspend (String) -> Unit = {}
        var noTouch = false
        var lookBytes: ByteArray? = null
        var lookSide = -1
        var lookQuality: Int? = null
        var lookWidth = 0
        var lookHeight = 0

        override suspend fun requestConversationConsent(conversationId: String, botName: String): Boolean {
            consentCalls++
            onConsent()
            return if (consent.isEmpty()) true else consent.removeAt(0)
        }

        override suspend fun listWindows(choices: ScreenChoices): List<ScreenWindowInfo> = emptyList()

        override suspend fun readTree(windowId: String, find: String?, choices: ScreenChoices): String {
            calls += "tree"
            treeReads++
            return onTree(treeReads)
        }

        override suspend fun look(
            windowId: String?,
            treeOnly: Boolean,
            find: String?,
            maxSide: Int,
            quality: Int?,
            choices: ScreenChoices,
        ): ScreenLookResult {
            calls += "look"
            lookSide = maxSide
            lookQuality = quality
            val bytes = if (treeOnly) null else lookBytes
            return ScreenLookResult(
                windowId = windowId,
                width = lookWidth,
                height = lookHeight,
                tree = onTree(treeReads),
                pictureBytes = bytes,
                mediaType = if (quality != null) "image/jpeg" else "image/png",
            )
        }

        override suspend fun click(
            windowId: String,
            element: String?,
            x: Int?,
            y: Int?,
            button: String,
            doubleClick: Boolean,
            choices: ScreenChoices,
        ): String {
            calls += "click"
            val target = when {
                element != null -> element
                x != null && y != null -> "$x,$y"
                else -> "?"
            }
            onAction("click")
            actions += "click:$target:$button:${if (doubleClick) "double" else "single"}"
            return "Clicked."
        }

        override suspend fun type(windowId: String, element: String?, text: String, choices: ScreenChoices): String {
            calls += "type"
            onAction("type")
            actions += "type:${element.orEmpty()}:$text"
            return "Typed."
        }

        override suspend fun key(windowId: String?, keyName: String, choices: ScreenChoices): String {
            calls += "key"
            onAction("key")
            actions += "key:$keyName"
            return "Pressed $keyName."
        }

        override suspend fun scroll(
            windowId: String,
            direction: String,
            clicks: Int,
            element: String?,
            x: Int?,
            y: Int?,
            choices: ScreenChoices,
        ): String {
            calls += "scroll"
            onAction("scroll")
            actions += "scroll:$direction:$clicks:${element.orEmpty()}:${x ?: ""}:${y ?: ""}"
            return "Scrolled $direction."
        }

        override suspend fun touch(windowId: String, strokes: List<ScreenStroke>, choices: ScreenChoices): String {
            calls += "touch"
            if (noTouch) throw ConnectorRefusedException(PhoneGuide.NO_TOUCH_SENTENCE)
            val detail = strokes.joinToString(" | ") { stroke ->
                val points = stroke.points.joinToString(",") { point ->
                    buildString {
                        if (point.element != null) append(point.element)
                        if (point.x != null && point.y != null) append("${point.x},${point.y}")
                        if (point.dx != 0.0 || point.dy != 0.0) append("${point.dx},${point.dy}")
                    }
                }
                "$points ${stroke.startMs}/${stroke.holdMs}/${stroke.ms}"
            }
            onAction("touch")
            actions += "touch:$detail"
            return "Touched."
        }

        override suspend fun prepareOpen(launch: PhoneLaunch, choices: ScreenChoices): suspend () -> String = {
            actions += "open:${launch.target}"
            "Opened."
        }

        override suspend fun writeClipboard(text: String): String = "Copied."

        override suspend fun readNotifications(choices: ScreenChoices): LocalScreenNotificationsResult =
            LocalScreenNotificationsResult(emptyList(), false)

        override suspend fun clearPicture(windowId: String) {
            cleared += windowId
        }
    }

    private class Harness(private val choices: ScreenChoices = ScreenChoices.Safe) {
        val screen = FakeScreen()
        var controlStarts = 0
        var now = 0L
        var onSleep: () -> Unit = {}
        private val memory = ScreenMemory()

        /** The app makes a new router for every job. */
        val router get() = CompanionJobRouter(
            screen = screen,
            folderJobs = null,
            choicesProvider = { choices },
            nowMs = { now },
            onControl = { controlStarts++ },
            sleep = { milliseconds -> now += milliseconds; onSleep() },
            memory = memory,
        )
    }

    private suspend fun open(harness: Harness, kind: String = "screen_open") = harness.router.execute(
        ConnectorJobAssignment(
            id = "job-open",
            claimId = "claim-open",
            kind = kind,
            request = ConnectorApi.wireJson.parseToJsonElement(
                """{"conversation":"$TALK","bot":"Helper","app":"Mail"}""",
            ),
        ),
    )

    @Test
    fun answeringPermissionAndChattingDoNotPauseControl() {
        val settings = PhoneSettings()
        assertFalse(settings.shouldPauseForTouch(false, false) { error("Idle") })
        assertFalse(settings.shouldPauseForTouch(false, true) { error("Waiting") })
        assertFalse(settings.shouldPauseForTouch(true, true) { error("Answering") })
        for (pkg in listOf("ai.droverhand.client", "com.forresttechnologies.drover.companion", "com.android.systemui")) {
            assertFalse(settings.shouldPauseForTouch(true, false) { pkg })
        }
        assertTrue(settings.shouldPauseForTouch(true, false) { null })
        assertTrue(settings.copy(fullAuto = true).shouldPauseForTouch(true, false) { "example.mail" })
        assertFalse(settings.copy(pauseOnTouch = false).shouldPauseForTouch(true, false) { "example.mail" })
    }

    @Test
    fun listingWindowsDoesNotTakeControlAndOpenWaitsForApproval() = runTest {
        val harness = Harness()
        assertFalse(open(harness, "screen_windows").isError)
        assertEquals(harness.controlStarts, 0)
        assertEquals(harness.screen.consentCalls, 0)
        harness.screen.onConsent = {
            assertEquals(harness.controlStarts, 0)
            assertTrue(harness.screen.actions.isEmpty())
        }
        assertFalse(open(harness).isError)
        assertEquals(harness.screen.consentCalls, 1)
        assertEquals(harness.controlStarts, 1)
        assertEquals(harness.screen.actions, listOf("open:Mail"))
        harness.screen.decision = true
        assertFalse(open(harness).isError)
        assertEquals(harness.screen.consentCalls, 1)
    }

    @Test
    fun fullAutoSkipsPromptButRespectsRefusalAndPause() = runTest {
        val harness = Harness(PhoneSettings(fullAuto = true).toScreenChoices())
        harness.screen.paused = true
        assertTrue(open(harness).isError)
        harness.screen.paused = false
        harness.screen.decision = false
        assertTrue(open(harness).isError)
        assertEquals(harness.controlStarts, 0)
        harness.screen.decision = null
        assertFalse(open(harness).isError)
        assertEquals(harness.screen.consentCalls, 0)
        assertEquals(harness.screen.actions, listOf("open:Mail"))
    }

    @Test
    fun pauseOrLockDuringApprovalPreventsOpeningAndQueuedActions() = runTest {
        for (pause in listOf(true, false)) {
            val harness = Harness()
            harness.screen.onConsent = {
                if (pause) harness.screen.paused = true else harness.screen.locked = true
            }
            assertTrue(open(harness).isError)
            harness.screen.paused = false
            harness.screen.locked = false
            val result = runQueue(harness, """[{"do":"click","element":"e12"}]""")
            assertEquals(harness.screen.consentCalls, 2)
            assertEquals(number(result, "ran"), 0)
            assertEquals(harness.controlStarts, 0)
            assertTrue(harness.screen.actions.isEmpty())
        }
    }

    @Test
    fun conversationOwnsTargetsUntilReleaseOrTwoMinutesOfInactivity() {
        var time = 0L
        val session = PhoneSession { time }
        assertTrue(session.begin(TALK))
        time += 90_000
        session.finish(TALK)
        time += 119_999
        assertFalse(session.available("other"))
        assertFalse(session.begin(TALK))
        time += 120_000
        assertTrue(session.begin("other"))
        session.release()
        assertTrue(session.begin(TALK))
    }

    @Test
    fun launchResolvesExactIconsAndPackagesAndNeverPicksBetweenApps() {
        val apps = listOf(
            PhoneApp("Mail", "one.mail", "Inbox"),
            PhoneApp("Mail", "one.mail"),
            PhoneApp("Mail Plus", "two.mail"),
        )
        assertEquals(PhoneLaunch.parse("mail", null).namedApp(apps).activity, "Inbox")
        assertEquals(PhoneLaunch.parse("two.mail", null).namedApp(apps), apps.last())
        assertTrue(runCatching { PhoneLaunch.parse("mai", null).namedApp(apps) }.isFailure)
        assertTrue(runCatching { PhoneLaunch.parse("Mail", "https://example.org") }.isFailure)
        for (link in listOf("file:///path", "intent://example.org", "https://", "http://bad address")) {
            assertTrue(runCatching { PhoneLaunch.parse(null, link) }.isFailure)
        }
    }

    @Test
    fun openLinkAndScrollUseServerFieldNamesAndReportCompletion() = runTest {
        val harness = Harness()
        suspend fun send(kind: String, fields: String) = harness.router.execute(
            ConnectorJobAssignment(
                "job", "claim", kind,
                ConnectorApi.wireJson.parseToJsonElement("""{"conversation":"$TALK","bot":"Helper",$fields}"""),
            ),
        )
        assertTrue(send("screen_open", """"link":"file:///path"""").isError)
        assertEquals(harness.screen.consentCalls, 0)
        val result = send("screen_open", """"link":"https://example.org"""")
        assertTrue(json(result).getValue("done").jsonPrimitive.booleanOrNull == true)
        assertEquals(harness.screen.actions.single(), "open:https://example.org")
        assertFalse(send("screen_scroll", """"window":"7","direction":"down","amount":6""").isError)
        assertTrue(harness.screen.actions.last().startsWith("scroll:down:6:"))
        assertTrue(send("screen_scroll", """"window":"7","direction":"down","amount":21""").isError)
        assertEquals(harness.screen.actions.size, 2)
    }

    private suspend fun runQueue(
        harness: Harness,
        steps: String,
        extra: String = "",
        window: String = "w-1",
    ): LocalJobOutcome = harness.router.execute(
        ConnectorJobAssignment(
            id = "job-1",
            claimId = "claim-1",
            kind = "screen_queue",
            request = ConnectorApi.wireJson.parseToJsonElement(
                """{"run":"$RUN","conversation":"$TALK","window":"$window","bot":"Helper","steps":$steps$extra}""",
            ),
        ),
    )

    private suspend fun runRepeat(
        harness: Harness,
        keys: String = """["page_down"]""",
        repeat: String = "4",
        extra: String = "",
    ): LocalJobOutcome = harness.router.execute(
        ConnectorJobAssignment(
            id = "job-2",
            claimId = "claim-2",
            kind = "screen_repeat",
            request = ConnectorApi.wireJson.parseToJsonElement(
                """{"run":"$RUN","conversation":"$TALK","window":"w-1","bot":"Helper","keys":$keys,"repeat":$repeat$extra}""",
            ),
        ),
    )

    private fun json(outcome: LocalJobOutcome): JsonObject = outcome.result.jsonObject
    private fun text(outcome: LocalJobOutcome, key: String): String? =
        json(outcome)[key]?.jsonPrimitive?.content
    private fun number(outcome: LocalJobOutcome, key: String): Int? =
        json(outcome)[key]?.jsonPrimitive?.intOrNull
    private fun flag(outcome: LocalJobOutcome, key: String): Boolean =
        json(outcome)[key]?.jsonPrimitive?.booleanOrNull ?: false

    @Test(groups = ["ScreenQueueTests"])
    fun losingScreenSetupBetweenStepsStopsActionsAndCapture() = runTest {
        val harness = Harness()
        harness.screen.onAction = { harness.screen.setupProblem = "Turn notifications back on." }
        val result = runQueue(
            harness,
            """[{"do":"click","element":"e12"},{"do":"click","element":"e13"}]""",
            ""","picture":true""",
        )
        assertEquals(number(result, "ran"), 1)
        assertEquals(text(result, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertEquals(harness.screen.calls, listOf("click"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun cancellationBetweenImmediateActionsStopsTheQueue() = runTest {
        val harness = Harness()
        harness.screen.onAction = { currentCoroutineContext().cancel() }
        val work = launch {
            runQueue(harness, """[{"do":"click","element":"e12"},{"do":"click","element":"e13"}]""")
        }
        work.join()
        assertTrue(work.isCancelled)
        assertEquals(harness.screen.calls, listOf("click"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun lockDuringWaitStopsEvenWithoutAFinalRead() = runTest {
        val harness = Harness()
        harness.onSleep = { harness.screen.locked = true }
        val result = runQueue(harness, """[{"do":"wait","ms":200}]""", ""","read":false""")
        assertEquals(number(result, "ran"), 0)
        assertEquals(text(result, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertEquals(harness.now, 80L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun pythonPilotQueueRunsWithoutTranslatingTheSteps() = runTest {
        val fixture = java.io.File("../../../contracts/connectors/pilot.json").readText()
        val request = ConnectorApi.wireJson.parseToJsonElement(fixture).jsonObject
        val harness = Harness()
        harness.screen.onTree = { """button "Filters" [e12]""" }
        val result = runQueue(harness, request.getValue("steps").toString(), window = "7")
        assertEquals(number(result, "ran"), 2)
        assertEquals(text(result, "stop"), ScreenQueueStops.DONE)
        assertTrue(harness.screen.actions.single().startsWith("click:e12:"))
        assertEquals(harness.now, 50L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun lockDuringTargetLookupBlocksEvenTheFirstAction() = runTest {
        val harness = Harness()
        harness.screen.onTree = { harness.screen.locked = true; TREE }
        val result = runQueue(harness, """[{"do":"click","on":"Reply"}]""")
        assertEquals(number(result, "ran"), 0)
        assertEquals(text(result, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertTrue(harness.screen.actions.isEmpty())
        assertNull(text(result, "tree"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun pauseDuringSettlePreventsCapture() = runTest {
        val harness = Harness()
        harness.onSleep = { harness.screen.paused = true }
        val result = runQueue(harness, """[{"do":"click","element":"e12"}]""", ""","settleMs":50,"picture":true""")
        assertEquals(number(result, "ran"), 1)
        assertEquals(text(result, "reason"), ConnectorRefusalCodes.PAUSED)
        assertEquals(harness.screen.lookSide, -1)
        assertNull(result.pictureBytes)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun pauseDuringFinalTreeReadDiscardsEvidence() = runTest {
        val harness = Harness()
        harness.screen.onTree = { harness.screen.paused = true; TREE }
        val result = runQueue(harness, """[{"do":"click","element":"e12"}]""")
        assertEquals(number(result, "ran"), 1)
        assertEquals(text(result, "reason"), ConnectorRefusalCodes.PAUSED)
        assertNull(text(result, "tree"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun everyStepIsDoneInOrderAndTheScreenComesBack() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"type","element":"e13","text":"sample"},
              {"do":"key","keys":["enter"]},
              {"do":"scroll","direction":"down","amount":2}
            ]""",
        )
        assertFalse(outcome.isError)
        assertEquals(number(outcome, "ran"), 4)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
        assertEquals(text(outcome, "tree"), TREE)
        assertEquals(
            harness.screen.actions,
            listOf(
                "click:e12:left:single",
                "type:e13:sample",
                "key:enter",
                "scroll:down:2:::",
            ),
        )
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aStepFindsItsControlByTheTextItShows() = runTest {
        val harness = Harness()
        val outcome = runQueue(harness, """[{"do":"click","on":"reply"}]""")
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
        assertTrue(harness.screen.actions.single().startsWith("click:e12:"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aStepActsTheMomentTheScreenShowsWhatItWatchesFor() = runTest {
        val harness = Harness()
        harness.screen.onTree = { read -> if (read < 4) "window \"Loading (sample)\"" else TREE }
        val outcome = runQueue(
            harness,
            """[{"do":"click","see":"Inbox","on":"Reply","waitMs":5000}]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
        assertTrue(harness.now < 1000, "it did not wait out its five seconds")
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aStepWaitsForTextToGo() = runTest {
        val harness = Harness()
        harness.screen.onTree = { read ->
            if (read < 3) "$TREE\ntext \"Sending (sample)\"" else TREE
        }
        val outcome = runQueue(
            harness,
            """[{"do":"click","gone":"Sending","element":"e12","waitMs":5000}]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aWaitThatRunsOutEndsTheQueueThere() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"click","see":"Sent (sample)","on":"Reply","waitMs":300},
              {"do":"click","element":"e13"}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.TIMEOUT)
        assertTrue(text(outcome, "note").orEmpty().contains("Step 2"))
        assertTrue(text(outcome, "note").orEmpty().contains("300 ms"))
        assertEquals(text(outcome, "tree"), TREE)
        assertEquals(harness.screen.actions.size, 1)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aFailureAtALaterStepDoesNotHideTheStepsAlreadyDone() = runTest {
        val harness = Harness()
        var clicks = 0
        harness.screen.onAction = { action ->
            if (action == "click") {
                clicks++
                if (clicks == 2) throw IllegalStateException("typed text (sample)")
            }
        }
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"click","element":"e13"},
              {"do":"click","element":"e12"}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "note"), PhoneGuide.FAILED_SENTENCE)
        assertEquals(harness.screen.actions.size, 1)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun stepsThatTogetherTakeTooLongEndTheQueue() = runTest {
        val harness = Harness()
        val pause = """{"do":"wait","ms":${ConnectorLimits.MAX_QUEUE_WAIT_MS}}"""
        val outcome = runQueue(harness, "[$pause,$pause,$pause,$pause]")
        assertEquals(text(outcome, "stop"), ScreenQueueStops.TIMEOUT)
        assertEquals(number(outcome, "ran"), ConnectorLimits.MAX_QUEUE_MS / ConnectorLimits.MAX_QUEUE_WAIT_MS)
        assertEquals(text(outcome, "note"), PhoneGuide.QUEUE_TIME_SENTENCE)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aQuotedNameTakesOnlyTheControlNamedExactlyThat() = runTest {
        val harness = Harness()
        harness.screen.onTree = { "button \"Save and send\" [e1]" }
        val other = runQueue(harness, """[{"do":"click","on":"\"Save\"","waitMs":0}]""")
        assertEquals(text(other, "stop"), ScreenQueueStops.TIMEOUT)
        assertTrue(harness.screen.actions.isEmpty())

        harness.screen.onTree = { "button \"Save and send\" [e1]\nbutton \"Save\" [e2]" }
        val exact = runQueue(harness, """[{"do":"click","on":"\"Save\"","waitMs":0}]""")
        assertEquals(text(exact, "stop"), ScreenQueueStops.DONE)
        assertEquals(harness.screen.actions.size, 1)
        assertTrue(harness.screen.actions.single().contains("e2"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun textThatFitsMoreThanOneControlIsNotGuessedAt() = runTest {
        val harness = Harness()
        harness.screen.onTree = { "button \"Save draft\" [e1]\nbutton \"Save and send\" [e2]" }
        val outcome = runQueue(harness, """[{"do":"click","on":"Save","waitMs":0}]""")
        assertEquals(number(outcome, "ran"), 0)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.AMBIGUOUS)
        assertTrue(harness.screen.actions.isEmpty())
    }

    @Test(groups = ["ScreenQueueTests"])
    fun theExactNameWinsOverALongerOne() = runTest {
        val harness = Harness()
        harness.screen.onTree = { "button \"Save\" [e1]\nbutton \"Save and send\" [e2]" }
        val outcome = runQueue(harness, """[{"do":"click","on":"Save"}]""")
        assertEquals(number(outcome, "ran"), 1)
        assertTrue(harness.screen.actions.single().startsWith("click:e1:"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aRefusedStepEndsTheQueueWithTheComputersSentenceAndReason() = runTest {
        val harness = Harness()
        harness.screen.onAction = { action ->
            if (action == "type") {
                throw ConnectorRefusedException(
                    "That is a password field, and a bot never types into one.",
                    ConnectorRefusalCodes.NEEDS_PERSON,
                )
            }
        }
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"type","element":"e13","text":"sample"}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertEquals(text(outcome, "note"), "That is a password field, and a bot never types into one.")
        assertNull(text(outcome, "tree"))
        assertEquals(harness.screen.actions.size, 1)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aPausedScreenDoesNothingOfAQueue() = runTest {
        val harness = Harness()
        harness.screen.paused = true
        val outcome = runQueue(harness, """[{"do":"click","element":"e12"}]""")
        assertEquals(number(outcome, "ran"), 0)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.PAUSED)
        assertTrue(harness.screen.actions.isEmpty())
        assertTrue(harness.screen.calls.isEmpty())
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aQueueDoesNotMixPointsWithWatchingTheTree() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","x":10,"y":10},
              {"do":"click","on":"Reply"}
            ]""",
        )
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(number(outcome, "ran"), 0)
        assertEquals(text(outcome, "note"), PhoneGuide.QUEUE_MIX_SENTENCE)
        assertTrue(harness.screen.calls.isEmpty())
    }

    @Test(groups = ["ScreenQueueTests"])
    fun anUnknownActionIsRefusedBeforeAnythingIsDone() = runTest {
        for (action in listOf("fly", "")) {
            val harness = Harness()
            val outcome = runQueue(
                harness,
                """[{"do":"click","element":"e12"},{"do":"$action"}]""",
            )
            assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
            assertEquals(number(outcome, "ran"), 0)
            assertTrue(harness.screen.actions.isEmpty())
        }
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aQueueOfNoStepsOrTooManyIsRefused() = runTest {
        val harness = Harness()
        val none = runQueue(harness, "[]")
        val manyStep = """{"do":"click","element":"e12"}"""
        val many = runQueue(
            harness,
            "[" + List(ConnectorLimits.MAX_QUEUE_STEPS + 1) { manyStep }.joinToString(",") + "]",
        )
        for (outcome in listOf(none, many)) {
            assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
            assertEquals(number(outcome, "ran"), 0)
            assertFalse(outcome.isError)
        }
        assertTrue(harness.screen.actions.isEmpty())
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aHeldPressAndAPinchReachTheScreenAsFingers() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[
              {"do":"touch","strokes":[{"points":[{"element":"e12"}],"ms":1500}]},
              {"do":"touch","strokes":[
                {"points":[{"dx":-0.05},{"dx":-0.3}],"ms":400},
                {"points":[{"dx":0.05},{"dx":0.3}],"ms":400}
              ]}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 2)
        assertEquals(
            harness.screen.actions,
            listOf(
                "touch:e12 0/0/1500",
                "touch:-0.05,0.0,-0.3,0.0 0/0/400 | 0.05,0.0,0.3,0.0 0/0/400",
            ),
        )
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aDragHoldsStillFirstAndNamesBothEndsByText() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[{"do":"touch","waitMs":0,"strokes":[{"points":[{"on":"Reply"},{"on":"Search"}],"ms":500,"startMs":0,"holdMs":650}]}]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(harness.screen.actions.single(), "touch:e12,e13 0/650/500")
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aScreenThatTakesNoTouchesSaysSo() = runTest {
        val harness = Harness()
        harness.screen.noTouch = true
        val outcome = runQueue(
            harness,
            """[{"do":"touch","strokes":[{"points":[{"element":"e12"}],"ms":300}]}]""",
        )
        assertEquals(number(outcome, "ran"), 0)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "note"), PhoneGuide.NO_TOUCH_SENTENCE)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aTouchOutOfBoundsIsNotSent() = runTest {
        data class Case(val points: Int, val ms: Int, val startMs: Int, val holdMs: Int)
        val cases = listOf(
            Case(0, 100, 0, 0),
            Case(1, 0, 0, 0),
            Case(1, 100, 0, 40_000),
            Case(17, 100, 0, 0),
        )
        for (case in cases) {
            val harness = Harness()
            val places = List(case.points) { """{"element":"e12"}""" }.joinToString(",")
            val outcome = runQueue(
                harness,
                """[{"do":"touch","strokes":[{"points":[$places],"ms":${case.ms},"startMs":${case.startMs},"holdMs":${case.holdMs}}]}]""",
            )
            assertEquals(number(outcome, "ran"), 0)
            assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
            assertEquals(text(outcome, "note"), PhoneGuide.TOUCH_SENTENCE)
            assertTrue(harness.screen.actions.isEmpty())
        }
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aWaitStepTouchesNothingAndTakesItsTime() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[
              {"do":"wait","ms":400},
              {"do":"click","element":"e12"}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 2)
        assertEquals(harness.screen.actions.size, 1)
        assertTrue(harness.now >= 400)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun pauseDuringAWaitEndsTheQueueBeforeItFinishes() = runTest {
        val harness = Harness()
        var wakes = 0
        val router = CompanionJobRouter(
            screen = harness.screen,
            folderJobs = null,
            choicesProvider = { ScreenChoices.Safe },
            nowMs = { harness.now },
            sleep = { milliseconds ->
                harness.now += milliseconds
                wakes++
                if (wakes == 1) harness.screen.paused = true
            },
        )
        val outcome = router.execute(
            ConnectorJobAssignment(
                id = "job-wait",
                claimId = "claim-wait",
                kind = "screen_queue",
                request = ConnectorApi.wireJson.parseToJsonElement(
                    """{"run":"$RUN","conversation":"$TALK","window":"w-1","bot":"Helper","steps":[{"do":"wait","ms":2000}]}""",
                ),
            ),
        )
        assertEquals(number(outcome, "ran"), 0)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.PAUSED)
        assertTrue(harness.now < 2000)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aQueueThatAsksForAPictureBringsOneAtTheSizeAsked() = runTest {
        val harness = Harness()
        harness.screen.lookBytes = JPEG
        harness.screen.lookWidth = 640
        harness.screen.lookHeight = 300
        val outcome = runQueue(
            harness,
            """[{"do":"click","element":"e12"}]""",
            extra = ""","settleMs":5000,"picture":true,"side":640,"quality":70""",
        )
        assertFalse(outcome.isError)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
        assertEquals(text(outcome, "tree"), TREE)
        assertEquals(number(outcome, "width"), 640)
        assertEquals(number(outcome, "height"), 300)
        assertNotNull(outcome.pictureBytes)
        assertEquals(outcome.pictureBytes!!.toList(), JPEG.toList())
        assertEquals(harness.screen.lookSide, 640)
        assertEquals(harness.screen.lookQuality, 70)
        assertTrue(harness.now >= ConnectorLimits.MAX_SETTLE_MS)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aBadPictureKeepsTheStepsDoneAndExplains() = runTest {
        val harness = Harness()
        val outcome = runQueue(
            harness,
            """[{"do":"click","element":"e12"}]""",
            extra = ""","picture":true""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
        assertEquals(text(outcome, "note"), PhoneGuide.BAD_PICTURE_SENTENCE)
        assertNull(outcome.pictureBytes)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aLongTreeIsCutAndMarkedTruncated() = runTest {
        val harness = Harness()
        val long = "x".repeat(ConnectorLimits.MAX_TREE_CHARACTERS + 50)
        harness.screen.onTree = { long }
        val outcome = runQueue(harness, """[{"do":"click","element":"e12"}]""")
        assertTrue(flag(outcome, "truncated"))
        assertEquals(text(outcome, "tree"), "x".repeat(ConnectorLimits.MAX_TREE_CHARACTERS) + "\n" + PhoneGuide.TREE_CUT_LINE)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun pauseBetweenStepsEndsTheQueueAndKeepsThePrefix() = runTest {
        val harness = Harness()
        harness.screen.onAction = { action ->
            if (action == "click") harness.screen.paused = true
        }
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"click","element":"e13"}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.PAUSED)
        assertEquals(harness.screen.actions.size, 1)
        assertNull(text(outcome, "tree"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun consentIsCheckedForEveryStepAndDenialStopsTheQueue() = runTest {
        val harness = Harness()
        harness.screen.consent.addAll(listOf(true, false))
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"click","element":"e13"}
            ]""",
        )
        assertEquals(harness.screen.consentCalls, 2)
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertTrue(text(outcome, "note").orEmpty().contains("You did not allow"))
        assertEquals(harness.screen.actions.size, 1)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun lockBetweenStepsEndsTheQueueAsNeedsPerson() = runTest {
        val harness = Harness()
        harness.screen.onAction = { action ->
            if (action == "click") harness.screen.locked = true
        }
        val outcome = runQueue(
            harness,
            """[
              {"do":"click","element":"e12"},
              {"do":"click","element":"e13"}
            ]""",
        )
        assertEquals(number(outcome, "ran"), 1)
        assertEquals(text(outcome, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertEquals(text(outcome, "note"), PhoneGuide.LOCKED_QUEUE_SENTENCE)
        assertEquals(harness.screen.actions.size, 1)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun navigationRepeatsInOneJobAndRefusesInvalidCountsAndChords() = runTest {
        val harness = Harness()
        val done = runRepeat(harness, repeat = "4")
        assertFalse(done.isError)
        assertTrue(flag(done, "done"))
        assertEquals(harness.screen.actions, List(4) { "key:page_down" })
        harness.screen.actions.clear()

        val invalidRequests = listOf(
            """["page_down"]""" to "null",
            """["page_down"]""" to "0",
            """["page_down"]""" to "1",
            """["page_down"]""" to "${ConnectorLimits.MAX_NAVIGATION_PRESSES + 1}",
            """["ctrl","down"]""" to "4",
            """["enter"]""" to "4",
            """["a"]""" to "4",
        )
        for ((keys, repeat) in invalidRequests) {
            val invalid = runRepeat(harness, keys = keys, repeat = repeat)
            assertFalse(invalid.isError)
            assertFalse(flag(invalid, "done"), "keys=$keys repeat=$repeat")
        }
        val unsupported = runRepeat(harness, keys = """["down"]""", repeat = "4")
        assertFalse(flag(unsupported, "done"))
        assertTrue(harness.screen.actions.isEmpty())
    }

    @Test(groups = ["ScreenQueueTests"])
    fun navigationStopsBetweenPressesWhenThePersonPausesOrLocks() = runTest {
        for (pause in listOf(true, false)) {
            val harness = Harness()
            harness.screen.onAction = { action ->
                if (action == "key") {
                    if (pause) harness.screen.paused = true else harness.screen.locked = true
                }
            }
            val outcome = runRepeat(harness, keys = """["page_down"]""", repeat = "5")
            assertFalse(flag(outcome, "done"))
            assertEquals(harness.screen.actions, listOf("key:page_down"))
            assertEquals(
                text(outcome, "reason"),
                if (pause) ConnectorRefusalCodes.PAUSED else ConnectorRefusalCodes.NEEDS_PERSON,
            )
        }
    }

    @Test(groups = ["ScreenQueueTests"])
    fun repeatRefusesBeforeTheScreenWhenPausedOrNotAllowed() = runTest {
        val paused = Harness()
        paused.screen.paused = true
        val pausedOutcome = runRepeat(paused)
        assertFalse(flag(pausedOutcome, "done"))
        assertEquals(text(pausedOutcome, "reason"), ConnectorRefusalCodes.PAUSED)
        assertTrue(paused.screen.actions.isEmpty())

        val denied = Harness()
        denied.screen.consent.add(false)
        val deniedOutcome = runRepeat(denied)
        assertFalse(flag(deniedOutcome, "done"))
        assertEquals(text(deniedOutcome, "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        assertTrue(denied.screen.actions.isEmpty())
        assertEquals(denied.screen.consentCalls, 1)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun singleKeyJobWithRepeatFieldIsRefusedWithoutPressing() = runTest {
        val harness = Harness()
        val outcome = harness.router.execute(
            ConnectorJobAssignment(
                id = "job-3",
                claimId = "claim-3",
                kind = "screen_key",
                request = ConnectorApi.wireJson.parseToJsonElement(
                    """{"run":"$RUN","conversation":"$TALK","window":"w-1","bot":"Helper","keys":["page_down"],"repeat":4}""",
                ),
            ),
        )
        assertFalse(flag(outcome, "done"))
        assertTrue(harness.screen.actions.isEmpty())
    }

    @Test(groups = ["ScreenQueueTests"])
    fun anElementIsFoundByTheTextOfItsLine() {
        assertEquals(ScreenTreeText.read("- [3] button Send\n- [7] textfield Name").element("send"), TreeElementMatch("3", false))
        assertEquals(
            ScreenTreeText.read("button \"Play\" [e4] at 120,300\nbutton \"Quit\" [e5] at 400,300").element("Quit"),
            TreeElementMatch("e5", false),
        )
        assertEquals(
            ScreenTreeText.read("e12 Button \"Reply\" at 12,30").element("Reply"),
            TreeElementMatch("e12", false),
        )
        assertEquals(
            ScreenTreeText.read("text \"Play\"\nbutton \"Play\" [e4]").element("Play"),
            TreeElementMatch("e4", false),
        )
        assertEquals(ScreenTreeText.read("button \"Play\" [e4]").element("Stop"), TreeElementMatch(null, false))
        assertEquals(
            ScreenTreeText.read("button \"Save draft\" [e1]\nbutton \"Save and send\" [e2]").element("Save"),
            TreeElementMatch(null, true),
        )
        assertEquals(
            ScreenTreeText.read("button \"Save\" [e1]\nbutton \"Save and send\" [e2]").element("Save"),
            TreeElementMatch("e1", false),
        )
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aControlNamedByItsKindAndWholeNameIsNoOther() {
        fun found(line: String) = ScreenTreeText.read(line).element("Button \"Next\"").element
        assertEquals(found("e1 Button \"Next\" at 1,2"), "e1")
        assertEquals(found("e1 Button \"Next\" [focused] at 1,2"), "e1")
        assertNull(found("e1 RadioButton \"Next\" at 1,2"))
        assertNull(found("e1 Button \"Pay Next\" at 1,2"))
        assertNull(found("e1 Button \"Next\" or \"Pay\"\" at 1,2"))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aStepThatMayNotWaitDoesNotWaitForTheNextWindow() = runTest {
        val harness = Harness()
        harness.screen.onTree = { read ->
            if (read < 4) throw ConnectorRefusedException("Not there yet.", passing = true) else TREE
        }
        val outcome = runQueue(harness, """[{"do":"click","on":"Reply","waitMs":0}]""")
        assertEquals(number(outcome, "ran"), 0)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun textInALineWithNoIdIsSeenButNamesNoElement() {
        val tree = ScreenTreeText.read("window \"Inbox (sample)\"\n  text \"3 unread\"")
        assertTrue(tree.shows("unread"))
        assertFalse(tree.shows("Sent"))
        assertEquals(tree.element("unread"), TreeElementMatch(null, false))
    }

    @Test(groups = ["ScreenQueueTests"])
    fun theAnswerComesAsSoonAsTheWindowChangedAndStoodStill() = runTest {
        val harness = Harness()
        // Read to find the button, then: not changed yet, loading, sliding in, and at rest.
        val shown = listOf(TREE, TREE, "e1 Bar at 1,90", "e1 Sheet at 1,70", "e1 Sheet at 1,50")
        harness.screen.onTree = { read -> shown[minOf(read, shown.size) - 1] }
        val outcome = runQueue(harness, """[{"do":"click","on":"Reply"}]""", ""","settleMs":2000""")
        // Its words stood still although it was still sliding.
        assertEquals(text(outcome, "tree"), "e1 Sheet at 1,50")
        assertEquals(harness.now, 160L)
        assertEquals(harness.screen.treeReads, 5)

        val pictured = Harness()
        pictured.screen.lookBytes = JPEG
        pictured.screen.onTree = { read -> shown[minOf(read, shown.size) - 1] }
        runQueue(pictured, """[{"do":"click","on":"Reply"}]""", ""","settleMs":2000,"picture":true""")
        assertEquals(pictured.now, 200L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aWindowThatDoesNotChangeIsGivenAllTheTimeAsked() = runTest {
        val harness = Harness()
        runQueue(harness, """[{"do":"click","on":"Reply"}]""", ""","settleMs":400""")
        assertEquals(harness.now, 400L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aServerCanAskForTheStepsAlone() = runTest {
        val harness = Harness()
        val outcome = runQueue(harness, """[{"do":"click","element":"e12"}]""", ""","read":false,"settleMs":400""")
        assertEquals(text(outcome, "stop"), "done")
        assertEquals(text(outcome, "tree"), null)
        assertEquals(harness.screen.treeReads, 0)
        assertEquals(harness.now, 0L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun wordsReadBeforeAnEarlierActionDoNotShortenTheWait() = runTest {
        val harness = Harness()
        harness.screen.onTree = { read -> if (read == 1) TREE else "e1 Text \"First answer\" at 1,1" }
        runQueue(
            harness,
            """[{"do":"click","on":"Reply"},{"do":"key","keys":["enter"]}]""",
            ""","settleMs":400""",
        )
        assertEquals(harness.now, 400L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun theTreeOfTheLastAnswerIsWhatTheNextActionIsMeasuredAgainst() = runTest {
        val harness = Harness()
        runQueue(harness, """[{"do":"click","element":"e12"}]""")
        harness.screen.onTree = { "e1 Text \"Sent\" at 1,1" }
        runQueue(harness, """[{"do":"click","element":"e13"}]""", ""","settleMs":2000""")
        assertEquals(harness.now, 80L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun anOrdinaryActionMakesAnEarlierReadTooOldToMeasureBy() = runTest {
        val harness = Harness()
        runQueue(harness, """[{"do":"click","element":"e12"}]""")
        open(harness)
        harness.screen.onTree = { "e1 Text \"Opened\" at 1,1" }
        runQueue(harness, """[{"do":"click","element":"e13"}]""", ""","settleMs":400""")
        assertEquals(harness.now, 400L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aWindowThatClosesWhileSettlingIsWaitedForAndAPauseEndsTheWait() = runTest {
        val harness = Harness()
        harness.screen.onTree = { read ->
            if (read in 2..4) throw ConnectorRefusedException("That window is no longer on the screen.")
            if (read == 1) TREE else "e1 Text \"Next page\" at 1,1"
        }
        val outcome = runQueue(harness, """[{"do":"click","on":"Reply"}]""", ""","settleMs":2000""")
        assertEquals(text(outcome, "tree"), "e1 Text \"Next page\" at 1,1")
        assertEquals(harness.now, 200L)

        val paused = Harness()
        paused.onSleep = { paused.screen.paused = true }
        val held = runQueue(paused, """[{"do":"click","on":"Reply"}]""", ""","settleMs":2000""")
        assertEquals(text(held, "reason"), ConnectorRefusalCodes.PAUSED)
        assertNull(text(held, "tree"))
        assertEquals(paused.now, 40L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aStepThatWaitsOutlastsTheGapBetweenTwoWindows() = runTest {
        val gap = ConnectorRefusedException("Android did not name the app in this window.", passing = true)
        val harness = Harness()
        harness.screen.onTree = { read -> if (read <= 20) throw gap else TREE }
        val outcome = runQueue(harness, """[{"do":"click","on":"Reply","waitMs":2000}]""")
        assertEquals(number(outcome, "ran"), 1)

        // A read waits a moment. A window that stays away is said to be gone.
        val away = Harness()
        away.screen.onTree = { throw gap }
        val refused = runQueue(away, """[{"do":"click","on":"Reply"}]""")
        assertEquals(text(refused, "stop"), ScreenQueueStops.REFUSED)
        assertEquals(number(refused, "ran"), 0)
        assertTrue(away.now in 500L..1_200L, "${away.now}")

        // A refusal that will not pass is not tried again.
        val barred = Harness()
        barred.screen.onTree = { throw ConnectorRefusedException("Bots cannot use that app.") }
        runQueue(barred, """[{"do":"click","on":"Reply","waitMs":2000}]""")
        assertEquals(barred.now, 0L)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aPictureThatCouldNotBeTakenStillBringsTheWords() = runTest {
        val harness = Harness()
        val outcome = runQueue(harness, """[{"do":"click","element":"e12"}]""", ""","picture":true""")
        assertEquals(text(outcome, "stop"), ScreenQueueStops.DONE)
        assertEquals(text(outcome, "note"), PhoneGuide.BAD_PICTURE_SENTENCE)
        assertEquals(text(outcome, "tree"), TREE)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aRefusedReadSaysWhetherThePersonHoldsTheScreen() = runTest {
        suspend fun look(harness: Harness) = harness.router.execute(
            ConnectorJobAssignment(
                id = "job-look",
                claimId = "claim-look",
                kind = "screen_tree",
                request = ConnectorApi.wireJson.parseToJsonElement(
                    """{"conversation":"$TALK","window":"w-1","bot":"Helper"}""",
                ),
            ),
        )
        val paused = Harness().also { it.screen.paused = true }
        assertEquals(text(look(paused), "reason"), ConnectorRefusalCodes.PAUSED)
        val locked = Harness().also { it.screen.locked = true }
        assertEquals(text(look(locked), "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        val refused = Harness().also { it.screen.consent.add(false) }
        assertEquals(text(look(refused), "reason"), ConnectorRefusalCodes.NEEDS_PERSON)
        val empty = Harness()
        empty.screen.onTree = {
            throw ConnectorRefusedException("That window has no readable content.", ConnectorRefusalCodes.NO_TREE)
        }
        val outcome = look(empty)
        assertTrue(outcome.isError)
        assertEquals(text(outcome, "reason"), ConnectorRefusalCodes.NO_TREE)
    }

    @Test(groups = ["ScreenQueueTests"])
    fun aJobFollowsItsAppToTheWindowInFrontAndNoOtherApp() {
        val screen = RectInt(0, 0, 1080, 2400)
        fun window(id: Int, app: String?, layer: Int, active: Boolean = false, bounds: RectInt = screen) =
            PhoneWindow(id, app, layer, active, true, bounds)
        fun follow(known: String?, vararg windows: PhoneWindow) =
            PhoneWindows.follow(1, known, windows.toList())?.id

        assertEquals(follow(null, window(1, "mail", 1, active = true)), 1)
        // The next activity of the app took the first one's place.
        assertEquals(follow("mail", window(2, "mail", 1, active = true)), 2)
        assertNull(follow("mail", window(2, "bank", 1, active = true)))
        assertNull(follow("mail", window(2, null, 1, active = true)))
        assertNull(follow(null, window(2, "mail", 1, active = true)))
        assertNull(follow("mail", window(2, "mail", 1)))
        // A dialog lies over it.
        val dialog = RectInt(100, 800, 980, 1600)
        assertEquals(follow("mail", window(1, "mail", 1), window(2, "mail", 2, true, dialog)), 2)
        assertEquals(follow("mail", window(1, "mail", 1), window(2, "bank", 2, true, dialog)), 1)
        // Split screen: the app's other window is beside it, not over it.
        val top = RectInt(0, 0, 1080, 1200)
        val bottom = RectInt(0, 1200, 1080, 2400)
        assertEquals(follow("mail", window(1, "mail", 1, bounds = top), window(2, "mail", 2, true, bottom)), 1)
        // Another app took the window's id. The job was never about that app.
        assertNull(follow("mail", window(1, "bank", 1, active = true)))
        assertEquals(follow("mail", window(1, "bank", 1), window(2, "mail", 2, active = true)), 2)
    }
}
