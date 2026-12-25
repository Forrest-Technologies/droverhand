package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.Assert.expectThrows
import org.testng.annotations.Test
import java.util.Base64
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

class ScreenFeedbackTests {
    private val window = RectInt(0, 0, 1000, 2000)
    private val button = RectInt(400, 300, 600, 400)

    private fun json(text: String): JsonObject = ConnectorApi.wireJson.parseToJsonElement(text).jsonObject

    private fun parse(marks: String, extra: String = "") =
        ScreenShowRequest.parse(json("""{"window":"7","marks":$marks$extra}"""))

    private fun refusal(marks: String, extra: String = ""): String? =
        expectThrows(ConnectorRefusedException::class.java) { parse(marks, extra) }.message

    /** Only what a show may touch works. Anything else fails the test by throwing. */
    private class ShowScreen : ScreenDriver {
        override val displayWidth = 1000
        override val displayHeight = 2000
        override var isLocked = false
        override var isPaused = false
        override val phoneName = "Sam's phone"
        var decision: Boolean? = null
        var refuse: ConnectorRefusedException? = null
        val shown = mutableListOf<Pair<List<ScreenMark>, Int>>()

        override fun conversationDecision(conversationId: String): Boolean? = decision
        override suspend fun showMarks(
            windowId: String,
            marks: List<ScreenMark>,
            seconds: Int,
            choices: ScreenChoices,
        ) {
            refuse?.let { throw it }
            shown += marks to seconds
        }

        private fun never(): Nothing = throw AssertionError("A mark acts on nothing.")
        override suspend fun requestConversationConsent(conversationId: String, botName: String) = never()
        override suspend fun listWindows(choices: ScreenChoices) = never()
        override suspend fun readTree(windowId: String, find: String?, choices: ScreenChoices) = never()
        override suspend fun look(
            windowId: String?, treeOnly: Boolean, find: String?, maxSide: Int, quality: Int?, choices: ScreenChoices,
        ) = never()
        override suspend fun click(
            windowId: String, element: String?, x: Int?, y: Int?, button: String, doubleClick: Boolean,
            choices: ScreenChoices,
        ) = never()
        override suspend fun type(windowId: String, element: String?, text: String, choices: ScreenChoices) = never()
        override suspend fun key(windowId: String?, keyName: String, choices: ScreenChoices) = never()
        override suspend fun scroll(
            windowId: String, direction: String, clicks: Int, element: String?, x: Int?, y: Int?,
            choices: ScreenChoices,
        ) = never()
        override suspend fun prepareOpen(launch: PhoneLaunch, choices: ScreenChoices) = never()
        override suspend fun writeClipboard(text: String) = never()
        override suspend fun readNotifications(choices: ScreenChoices) = never()
    }

    private var controls = 0
    private var shows = 0

    private suspend fun show(screen: ShowScreen, marks: String = """[{"shape":"box","element":"e1"}]"""): JsonObject {
        controls = 0
        shows = 0
        val router = CompanionJobRouter(
            screen = screen,
            folderJobs = null,
            choicesProvider = { ScreenChoices.Safe },
            onControl = { controls++ },
            onShow = { shows++ },
        )
        val outcome = router.execute(
            ConnectorJobAssignment(
                "job", "claim", "screen_show",
                json("""{"window":"7","conversation":"talk","bot":"Atlas","marks":$marks}"""),
            ),
        )
        assertFalse(outcome.isError)
        return outcome.result.jsonObject
    }

    private fun JsonObject.done() = getValue("done").jsonPrimitive.booleanOrNull
    private fun JsonObject.text(key: String) = get(key)?.jsonPrimitive?.content

    @Test
    fun marksAreReadWithTheirDefaultsAndUnknownFieldsAreIgnored() {
        val spec = parse(
            """[{"shape":"circle","element":"e4","color":"red"},
                {"shape":"box","x":1,"y":2,"toX":30,"toY":40,"text":"Here"},
                {"shape":"arrow","x":5,"y":6},{"shape":"label","element":"e2","text":"Tap this"}]""",
            ""","frame":true,"later":{}""",
        )
        assertEquals(spec.window, "7")
        assertEquals(spec.seconds, 10)
        assertEquals(spec.marks[0], ScreenMark("circle", element = "e4"))
        assertEquals(spec.marks[1], ScreenMark("box", x = 1, y = 2, toX = 30, toY = 40, text = "Here"))
        assertEquals(spec.marks.size, 4)
        assertTrue(parse("[]").marks.isEmpty())
        assertEquals(parse("[]", ""","seconds":60""").seconds, 60)
    }

    @Test
    fun marksOutsideTheirLimitsAreRefusedWithASentence() {
        val one = """{"shape":"box","element":"e1"}"""
        assertEquals(parse(List(8) { one }.toString()).marks.size, 8)
        assertEquals(refusal(List(9) { one }.toString()), PhoneGuide.MARK_COUNT_SENTENCE)
        for (seconds in listOf(0, 61, -1)) {
            assertEquals(refusal("[]", ""","seconds":$seconds"""), PhoneGuide.MARK_SECONDS_SENTENCE)
        }
        assertEquals(refusal("[]", ""","seconds":"10""""), PhoneGuide.INCOMPLETE_SENTENCE)
        assertEquals(refusal("""{"shape":"box"}"""), PhoneGuide.INCOMPLETE_SENTENCE)
        assertEquals(refusal("""["box"]"""), PhoneGuide.INCOMPLETE_SENTENCE)
        assertEquals(refusal("""[{"element":"e1"}]"""), PhoneGuide.INCOMPLETE_SENTENCE)
        assertEquals(refusal("""[{"shape":"star","element":"e1"}]"""), PhoneGuide.MARK_SHAPE_SENTENCE)
        val noWindow = expectThrows(ConnectorRefusedException::class.java) {
            ScreenShowRequest.parse(json("""{"marks":[]}"""))
        }
        assertEquals(noWindow.message, PhoneGuide.INCOMPLETE_SENTENCE)
    }

    @Test
    fun aMarkHasOnePlace() {
        assertEquals(refusal("""[{"shape":"box"}]"""), PhoneGuide.NO_PLACE_SENTENCE)
        assertEquals(refusal("""[{"shape":"box","element":"e1","x":1,"y":2}]"""), PhoneGuide.ONE_PLACE_SENTENCE)
        assertEquals(refusal("""[{"shape":"box","element":"e1","toX":1,"toY":2}]"""), PhoneGuide.ONE_PLACE_SENTENCE)
        assertEquals(refusal("""[{"shape":"box","x":1}]"""), PhoneGuide.WHOLE_POINT_SENTENCE)
        assertEquals(refusal("""[{"shape":"box","x":1,"y":2,"toX":3}]"""), PhoneGuide.MARK_CORNER_SENTENCE)
        assertEquals(refusal("""[{"shape":"arrow","x":1,"y":2,"toX":3,"toY":4}]"""), PhoneGuide.MARK_CORNER_SENTENCE)
    }

    @Test
    fun markTextIsOneShortLineAndALabelNeedsIt() {
        fun label(text: String) = """[{"shape":"label","element":"e1","text":"$text"}]"""
        assertEquals(refusal("""[{"shape":"label","element":"e1"}]"""), PhoneGuide.MARK_TEXT_SENTENCE)
        assertEquals(parse(label("a".repeat(80))).marks.single().text?.length, 80)
        for (text in listOf("", "  ", "a".repeat(81), "two\\nlines", "bell\\u0007", "line\\u2028line")) {
            assertEquals(refusal(label(text)), PhoneGuide.MARK_TEXT_SENTENCE, text)
        }
    }

    @Test
    fun aMarkCannotAskForAPasswordOrACode() {
        for (text in listOf(
            "Enter your password", "TYPE THE PASSCODE HERE", "Tell me your PIN", "send the verification code",
            "Share your security code", "confirm the one-time code", "Give Atlas the one time code",
            "Provide your new password", "Enter your pass\u200Bword", "Enter  your\u00A0 pin",
        )) {
            assertTrue(ScreenMarkText.asksForSecret(text), text)
        }
        for (text in listOf(
            "Tap here to open Mail", "Forgot password is here", "Type your name", "Enter the shipping address",
            "Share the pinned note", "Type the name of the file you want to open, then the password",
        )) {
            assertFalse(ScreenMarkText.asksForSecret(text), text)
        }
        assertEquals(
            refusal("""[{"shape":"box","element":"e1","text":"Enter your password"}]"""),
            "A mark cannot ask for a password or a code.",
        )
    }

    /** The desktop apps and the add-on are tested with the same texts. */
    @Test
    fun marksFollowTheRulesThatEveryDeviceHas() = runTest {
        val texts = ConnectorApi.wireJson
            .parseToJsonElement(java.io.File("../../../contracts/connectors/marks.json").readText()).jsonObject
        fun words(value: JsonElement) = value.jsonArray.map { it.jsonPrimitive.content }
        suspend fun refused(said: List<String>) =
            refusal(said.joinToString(",", "[", "]") { """{"shape":"label","element":"e1","text":${JsonPrimitive(it)}}""" })
        for (text in words(texts.getValue("refused"))) assertEquals(refused(listOf(text)), PhoneGuide.MARK_SECRET_SENTENCE)
        for (said in texts.getValue("refusedTogether").jsonArray) {
            assertEquals(refused(words(said)), PhoneGuide.MARK_SECRET_SENTENCE)
        }
        for (text in words(texts.getValue("hidden"))) assertEquals(refused(listOf(text)), PhoneGuide.MARK_TEXT_SENTENCE)
        for (text in words(texts.getValue("allowed"))) assertFalse(ScreenMarkText.asksForSecret(text), text)
        for (said in texts.getValue("allowedTogether").jsonArray) {
            assertFalse(ScreenMarkText.askForSecret(words(said)), said.toString())
        }
    }

    @Test
    fun showingMarksAsksNobodyAndTakesNoControl() = runTest {
        val screen = ShowScreen()
        assertEquals(show(screen).done(), true)
        assertEquals(screen.shown.single().second, 10)
        assertEquals(controls, 0)
        assertEquals(shows, 1)
        assertEquals(show(screen, "[]").done(), true)
        assertTrue(screen.shown.last().first.isEmpty())
        // The app takes a touch as taking the screen back only while a bot is in control.
        assertFalse(PhoneSettings().shouldPauseForTouch(controls > 0, false) { "example.mail" })
        assertTrue(PhoneSettings().shouldPauseForTouch(true, false) { "example.mail" })
    }

    @Test
    fun marksAreRefusedWhereReadingIs() = runTest {
        val screen = ShowScreen()
        suspend fun refused(note: String, reason: String?) {
            val result = show(screen)
            assertEquals(result.done(), false)
            assertEquals(result.text("note"), note)
            assertEquals(result.text("reason"), reason)
            assertTrue(screen.shown.isEmpty())
        }
        screen.isPaused = true
        refused(PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
        screen.isPaused = false
        screen.isLocked = true
        refused("Sam's phone is locked.", ConnectorRefusalCodes.NEEDS_PERSON)
        screen.isLocked = false
        screen.decision = false
        refused("You did not allow Atlas to use Sam's phone.", ConnectorRefusalCodes.NEEDS_PERSON)
        assertEquals(shows, 0)
        screen.decision = null
        screen.refuse = ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
        refused(PhoneGuide.STALE_ELEMENT_SENTENCE, null)
    }

    @Test
    fun marksLieAroundWhatTheyShow() {
        fun draw(mark: ScreenMark, target: ScreenMarkTarget, density: Float = 2f) =
            MarkGeometry.drawing(mark, target, window, density)
        assertEquals(draw(ScreenMark("box"), ScreenMarkTarget(element = button)).area, RectInt(388, 288, 612, 412))
        assertEquals(draw(ScreenMark("circle"), ScreenMarkTarget(point = 500 to 500)).area, RectInt(444, 444, 556, 556))
        assertEquals(
            draw(ScreenMark("box"), ScreenMarkTarget(point = 300 to 90, corner = 100 to 250)).area,
            RectInt(100, 90, 300, 250),
        )
    }

    @Test
    fun anArrowEndsAtTheNearestEdgeOrAtThePointAndStaysInTheWindow() {
        val toButton = MarkGeometry.drawing(ScreenMark("arrow"), ScreenMarkTarget(element = button), window, 2f)
        assertEquals(toButton.tip, 500 to 400)
        assertEquals(toButton.tail, 500 to 512)
        val toPoint = MarkGeometry.drawing(ScreenMark("arrow"), ScreenMarkTarget(point = 500 to 1900), window, 2f)
        assertEquals(toPoint.tip, 500 to 1900)
        assertEquals(toPoint.tail, 500 to 1788)
        for (place in listOf(window, RectInt(0, 0, 1000, 60), RectInt(0, 1900, 100, 2000))) {
            val arrow = MarkGeometry.drawing(ScreenMark("arrow"), ScreenMarkTarget(element = place), window, 2f)
            assertTrue(window.contains(arrow.tail!!.first, arrow.tail!!.second), "$place ${arrow.tail}")
        }
    }

    @Test
    fun aLabelStaysOnTheScreenAndOffItsMark() {
        for (area in listOf(button, RectInt(0, 0, 80, 80), RectInt(920, 1920, 1000, 2000))) {
            for (shape in listOf("box", "label")) {
                val (left, top) = MarkGeometry.labelPlace(MarkDrawing(shape, area, "Here"), 300, 60, 8, window)
                val label = RectInt(left, top, left + 300, top + 60)
                assertTrue(label.left >= 0 && label.top >= 0 && label.right <= 1000 && label.bottom <= 2000, "$label")
                assertFalse(label.overlaps(area), "$shape $area $label")
            }
        }
        val full = MarkGeometry.labelPlace(MarkDrawing("box", window, "Here"), 300, 60, 8, window)
        assertEquals(full, 350 to 1940)
    }

    @Test
    fun stepWordsNameTheBotAndNeverHoldMoreThanOneShortLine() {
        assertEquals(ScreenStepWords.label("Atlas", ScreenStepWords.named("Click", "Send\n now")), "Atlas: Click Send now")
        assertEquals(ScreenStepWords.named("Click", null), "Click")
        assertEquals(ScreenStepWords.named("Open", "x".repeat(50)), "Open " + "x".repeat(40))
        assertEquals(ScreenStepWords.label(" \u0007", "Type"), "A bot: Type")
        assertEquals(ScreenStepWords.key("enter"), "Press enter")
        assertEquals(ScreenStepWords.key("super"), "Press home")
    }

    @Test
    fun thePointerFliesRingsFadesAndIsGone() {
        var now = 0L
        val feedback = ScreenFeedback { now }
        assertNull(feedback.view(false).nextMs)
        feedback.step("Atlas: Read the window", null, 500 to 1000, press = false)
        assertEquals(feedback.view(false).pointer!!.x, 500)
        now = 100
        feedback.step("Atlas: Click Send", 100 to 200, 500 to 1000, press = true)
        assertEquals(feedback.view(false).pointer!!.x, 500)
        assertNotNull(feedback.view(false).pointer!!.ring)
        assertEquals(feedback.view(false).nextMs, 0L)
        now = 600
        val still = feedback.view(false)
        assertEquals(still.pointer!!.x to still.pointer!!.y, 100 to 200)
        assertNull(still.pointer!!.ring)
        assertEquals(still.nextMs, 1700L)
        // A step with no place of its own leaves the pointer where it is.
        feedback.step("Atlas: Press enter", null, 500 to 1000, press = false)
        assertEquals(feedback.view(false).pointer!!.x, 100)
        now = 600 + 2350
        assertEquals(feedback.view(false).pointer!!.alpha, 0.5f, 0.01f)
        now = 600 + 2500
        assertNull(feedback.view(false).pointer)
        assertTrue(feedback.isEmpty)
    }

    @Test
    fun withAnimationsRemovedNothingMoves() {
        var now = 0L
        val feedback = ScreenFeedback { now }
        feedback.step("a", 500 to 500, 0 to 0, press = false)
        feedback.step("b", 100 to 100, 0 to 0, press = true)
        val rings = listOf(0L, 100L, 300L).map { at ->
            now = at
            val view = feedback.view(true)
            assertEquals(view.pointer!!.x, 100)
            assertTrue(view.nextMs!! > 0)
            view.pointer!!.ring
        }
        assertEquals(rings.toSet().size, 1)
        now = 2499
        assertEquals(feedback.view(true).pointer!!.alpha, 1f)
        now = 2500
        assertNull(feedback.view(true).pointer)
    }

    @Test
    fun marksAreReplacedFadeAndGoWithTheirWindow() {
        var now = 0L
        val feedback = ScreenFeedback { now }
        val mark = MarkDrawing("box", button, null)
        feedback.show(7, window, listOf(mark, mark), 10)
        feedback.show(7, window, listOf(mark), 10)
        assertEquals(feedback.view(false).marks!!.marks.size, 1)
        assertEquals(feedback.view(false).nextMs, 10_000L)
        now = 10_150
        assertEquals(feedback.view(false).marks!!.alpha, 0.5f, 0.01f)
        now = 10_300
        assertNull(feedback.view(false).marks)

        feedback.show(7, window, listOf(mark), 10)
        feedback.windowNow(7, window)
        assertEquals(feedback.markedWindow, 7)
        feedback.windowNow(7, RectInt(0, 0, 2000, 1000))
        assertNull(feedback.markedWindow)
        feedback.show(7, window, listOf(mark), 10)
        feedback.windowNow(7, null)
        assertNull(feedback.markedWindow)
        // Another window beside the mark leaves it, and one over it takes it away.
        feedback.show(7, window, listOf(mark), 10)
        feedback.windowNow(7, window, listOf(RectInt(0, 1500, 1000, 2000)))
        assertEquals(feedback.markedWindow, 7)
        feedback.windowNow(7, window, listOf(RectInt(0, 0, 1000, 2000)))
        assertNull(feedback.markedWindow)
        feedback.show(7, window, listOf(mark), 10)
        feedback.show(7, window, emptyList(), 10)
        assertTrue(feedback.isEmpty)
        feedback.show(7, window, listOf(mark), 10)
        feedback.step("a", 1 to 1, 1 to 1, press = true)
        feedback.clear()
        assertTrue(feedback.isEmpty)
        assertNull(feedback.view(false).nextMs)
    }

    @Test
    fun aPictureHoldsItsOwnStepAndOnlyTheMarksOfItsWindow() {
        var now = 0L
        val feedback = ScreenFeedback { now }
        feedback.step("Atlas: Type", 500 to 350, 0 to 0, press = false)
        feedback.show(7, window, listOf(MarkDrawing("box", button, null)), 10)
        now = 5000
        assertNotNull(feedback.forPicture(7, window, sinceMs = 0).pointer)
        assertNull(feedback.forPicture(7, window, sinceMs = 1).pointer)
        assertNull(feedback.forPicture(7, RectInt(0, 1000, 1000, 2000), sinceMs = 0).pointer)
        assertNotNull(feedback.forPicture(7, window, 0).marks)
        assertNull(feedback.forPicture(8, window, 0).marks)
        feedback.clear()
        assertNull(feedback.forPicture(7, window, 0).pointer)
    }

    @Test
    fun onlyTheBarsOfTheSystemMayLieOverAPicturedWindow() {
        fun bar(left: Int, top: Int, right: Int, bottom: Int) =
            ScreenFrames.isSystemBar(RectInt(left, top, right, bottom), RectInt(0, 0, 1080, 2400), 2.625f)
        assertTrue(bar(0, 0, 1080, 90))
        assertTrue(bar(0, 2274, 1080, 2400))
        assertTrue(bar(954, 0, 1080, 2400))
        // The notifications, one that has just come, and the keyboard.
        assertFalse(bar(0, 0, 1080, 2400))
        assertFalse(bar(0, 0, 1080, 320))
        assertFalse(bar(40, 90, 1040, 250))
        assertFalse(bar(0, 1500, 1080, 2400))
    }

    @Test
    fun onlyAStepThatWasDoneIsFollowedByAPicture() {
        fun wanted(kind: String, request: String, result: String = "{}", error: Boolean = false) = ScreenFrames.wanted(
            ConnectorJobAssignment("j", "c", kind, json(request)), LocalJobOutcome(json(result), error),
        )
        val asks = """{"window":"7","frame":true}"""
        assertTrue(wanted("screen_click", asks, """{"done":true}"""))
        assertTrue(wanted("screen_look", asks))
        assertTrue(wanted("screen_queue", asks, """{"ran":2,"stop":"done"}"""))
        assertFalse(wanted("screen_queue", asks, """{"ran":0,"stop":"refused"}"""))
        assertFalse(wanted("screen_show", asks, """{"done":false,"note":"No."}"""))
        assertFalse(wanted("screen_click", asks, error = true))
        for (kind in listOf("screen_windows", "screen_open", "screen_clipboard_write", "screen_notifications", "read_file")) {
            assertFalse(wanted(kind, asks), kind)
        }
        for (request in listOf(
            """{"window":"7"}""", """{"window":"7","frame":false}""", """{"window":"7","frame":"true"}""", """{"frame":true}""",
        )) {
            assertFalse(wanted("screen_look", request), request)
        }
    }

    /** Runs the real loop against a server with two jobs and answers the paths it saw. */
    private fun runLoop(
        frameAnswer: Int = 204,
        /** The second job comes when the first one's picture has arrived, or already while it is taken. */
        overtake: Boolean = false,
        frame: suspend (ConnectorJobAssignment) -> ByteArray?,
        until: suspend (List<RecordedRequest>) -> Boolean,
    ): List<RecordedRequest> = runBlocking {
        val seen = CopyOnWriteArrayList<RecordedRequest>()
        val claims = AtomicInteger()
        val firstFrame = CompletableDeferred<Unit>()
        val firstSent = CompletableDeferred<Unit>()
        val server = MockWebServer()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                seen += request
                val path = request.path.orEmpty()
                return when {
                    path.endsWith("/refresh") -> MockResponse().setBody(
                        """{"accessToken":"a","expiresIn":900,"refreshToken":"r"}""",
                    )
                    path.endsWith("/claim") -> when (val number = claims.incrementAndGet()) {
                        1, 2 -> {
                            if (number == 2) {
                                runBlocking { withTimeout(5_000) { (if (overtake) firstFrame else firstSent).await() } }
                            }
                            MockResponse().setBody(
                                """{"id":"job-$number","claimId":"claim-$number","kind":"screen_look","request":{"window":"7","frame":true}}""",
                            )
                        }
                        else -> MockResponse().setResponseCode(204)
                            .setHeadersDelay(100, TimeUnit.MILLISECONDS)
                    }
                    path.endsWith("/frame") -> MockResponse().setResponseCode(frameAnswer)
                        .also { firstSent.complete(Unit) }
                    else -> MockResponse().setResponseCode(204)
                }
            }
        }
        server.start()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val origin = server.url("").toString().removeSuffix("/")
            val credential = ConnectorCredential(origin, "r", "id", "Phone", "Sam", "Home")
            val store = object : ConnectorTokenStore {
                override suspend fun load() = credential
                override suspend fun save(credential: ConnectorCredential) = Unit
                override suspend fun delete() = Unit
            }
            val loop = ConnectorLoop(
                api = ConnectorApi(origin, store),
                stateProvider = { ConnectorStateRequest(emptyList()) },
                executor = { LocalJobOutcome(json("{}")) },
                frame = { job ->
                    firstFrame.complete(Unit)
                    frame(job)
                },
            )
            scope.launch { loop.run(this) }
            withTimeout(10_000) { while (!until(seen)) delay(10) }
        } finally {
            scope.cancel()
            server.shutdown()
        }
        seen.toList()
    }

    private fun List<RecordedRequest>.at(path: String) = indexOfFirst { it.path.orEmpty().endsWith(path) }

    @Test
    fun theResultGoesFirstAndThenThePicture() {
        val seen = runLoop(frame = { byteArrayOf(1, 2, 3) }) { it.at("/job-2/frame") >= 0 }
        assertTrue(seen.at("/job-1/result") in 0 until seen.at("/job-1/frame"))
        assertTrue(seen.at("/job-2/result") in 0 until seen.at("/job-2/frame"))
        val body = json(seen[seen.at("/job-1/frame")].body.readUtf8())
        assertEquals(body.text("claimId"), "claim-1")
        assertEquals(Base64.getDecoder().decode(body.text("picture")), byteArrayOf(1, 2, 3))
    }

    @Test
    fun aPictureThatTakesLongHoldsUpNeitherTheNextClaimNorItsResult() {
        val cancelled = CompletableDeferred<Unit>()
        val seen = runLoop(
            overtake = true,
            frame = { job ->
                if (job.id == "job-1") {
                    try {
                        awaitCancellation()
                    } finally {
                        cancelled.complete(Unit)
                    }
                }
                byteArrayOf(1)
            },
        ) { it.at("/job-2/frame") >= 0 }
        assertTrue(cancelled.isCompleted)
        assertTrue(seen.at("/job-2/result") >= 0)
        assertEquals(seen.at("/job-1/frame"), -1)
    }

    @Test
    fun aPictureThatFailsIsForgottenWithoutASecondTry() {
        for (answer in listOf(401, 404, 500)) {
            val seen = runLoop(frameAnswer = answer, frame = { byteArrayOf(1) }) { requests ->
                requests.at("/job-2/frame") >= 0 && requests.count { it.path.orEmpty().endsWith("/claim") } > 3
            }
            assertEquals(seen.count { it.path.orEmpty().endsWith("/job-1/frame") }, 1)
            assertEquals(seen.count { it.path.orEmpty().endsWith("/refresh") }, 1)
        }
        val seen = runLoop(
            overtake = true,
            frame = { job -> if (job.id == "job-1") error("No picture") else ByteArray(ScreenFrames.MAX_BYTES + 1) },
        ) { requests -> requests.count { it.path.orEmpty().endsWith("/claim") } > 3 }
        assertTrue(seen.none { it.path.orEmpty().endsWith("/frame") })
    }
}
