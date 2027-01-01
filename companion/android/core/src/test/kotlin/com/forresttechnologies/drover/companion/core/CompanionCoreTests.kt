package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.Assert.expectThrows
import org.testng.annotations.Test

class CompanionCoreTests {
    @Test
    fun connectorHttpRejectsNonLoopbackHttpAndAcceptsHttps() {
        val https = ConnectorHttp.check("https://drover.example/some/path")
        assertEquals(https.origin, "https://drover.example")
        assertNull(https.refusal)

        val loopback = ConnectorHttp.check("http://127.0.0.1:8080")
        assertEquals(loopback.origin, "http://127.0.0.1:8080")
        assertNull(loopback.refusal)

        val remoteHttp = ConnectorHttp.check("http://drover.example")
        assertNull(remoteHttp.origin)
        assertEquals(remoteHttp.refusal, ConnectorHttp.NOT_SECURE_SENTENCE)

        val withUserInfo = ConnectorHttp.check("https://user:pass@drover.example")
        assertNull(withUserInfo.origin)
        assertNotNull(withUserInfo.refusal)
    }

    @Test
    fun pairingTextParsesCommandAndStandaloneInputs() {
        val cmd = PairingText.parse("drover-connector https://drover.example abcd-efgh-jklm")
        assertEquals(cmd.address, "https://drover.example")
        assertEquals(cmd.code, "ABCD-EFGH-JKLM")

        // "Copy address and code" in DroverHand.
        val both = PairingText.parse("https://drover.example ABCD-EFGH-JKLM")
        assertEquals(both.address to both.code, "https://drover.example" to "ABCD-EFGH-JKLM")

        val codeOnly = PairingText.parse("wxyz-1234-5678")
        assertNull(codeOnly.address)
        assertEquals(codeOnly.code, "WXYZ-1234-5678")
    }

    @Test
    fun folderTreePathBlocksTraversalAndNormalizesRootPrefix() {
        assertEquals(FolderTreePath.names("Downloads/notes.txt", "Downloads"), listOf("notes.txt"))
        assertEquals(FolderTreePath.names("notes.txt", "Downloads"), listOf("notes.txt"))
        assertEquals(FolderTreePath.names("Downloads/Downloads/x.txt", "Downloads"), listOf("Downloads", "x.txt"))
        assertEquals(FolderTreePath.shown("Downloads", listOf("sub", "a.txt")), "Downloads/sub/a.txt")

        expectThrows(ConnectorRefusedException::class.java) {
            FolderTreePath.names("../secret.txt", "Downloads")
        }
        expectThrows(ConnectorRefusedException::class.java) {
            FolderTreePath.names("/etc/passwd", "Downloads")
        }
        expectThrows(ConnectorRefusedException::class.java) {
            FolderTreePath.names("sub\\file.txt", "Downloads")
        }
        assertEquals(FolderTreePath.rootName(".."), FolderTreePath.FALLBACK_NAME)
        assertEquals(FolderTreePath.rootName("  My\u0007Folder/Sub  "), "MyFolderSub")
    }

    @Test
    fun folderTreeJobsListReadWriteAndRejectBinaryOrOversized() = runTest {
        val files = linkedMapOf<List<String>, ByteArray>(
            listOf("hello.txt") to "Hello phone".toByteArray(),
            listOf("bin.dat") to byteArrayOf(0, 1, 2, 3),
        )
        val tree = object : FolderTree {
            override val offered = ConnectorFolder("Shared", "Shared")
            override suspend fun find(names: List<String>): FolderNode? = when {
                names.isEmpty() -> FolderNode("Shared", isFolder = true)
                files.containsKey(names) -> FolderNode(names.last(), isFolder = false, size = files[names]!!.size.toLong())
                else -> null
            }
            override suspend fun list(names: List<String>, limit: Int): List<FolderNode> =
                files.entries.map { (k, v) -> FolderNode(k.last(), isFolder = false, size = v.size.toLong()) }
            override suspend fun read(names: List<String>, maxBytes: Int): ByteArray =
                files[names] ?: ByteArray(0)
            override suspend fun write(names: List<String>, bytes: ByteArray) {
                files[names] = bytes
            }
        }
        val jobs = FolderTreeJobs(tree)

        val rootList = jobs.listFiles(null)
        assertFalse(rootList.isError)

        val readText = jobs.readFile("Shared/hello.txt")
        assertFalse(readText.isError)
        assertEquals(readText.result.jsonObject["content"]?.jsonPrimitive?.content, "Hello phone")

        val readBin = jobs.readFile("bin.dat")
        assertFalse(readBin.isError)
        assertEquals(readBin.result.jsonObject["binary"]?.jsonPrimitive?.content, "true")

        val written = jobs.writeFile("notes.md", "Saved")
        assertFalse(written.isError)
        assertEquals(String(files[listOf("notes.md")]!!), "Saved")
    }

    @Test
    fun screenLimitsEnforceAndroidSafeguards() {
        assertEquals(ScreenLimits.limitFor("com.android.systemui"), ScreenAppLimit.SYSTEM)
        assertEquals(ScreenLimits.limitFor("com.android.settings"), ScreenAppLimit.SYSTEM)
        assertEquals(ScreenLimits.limitFor("ai.droverhand.client"), ScreenAppLimit.ITSELF)
        assertEquals(ScreenLimits.limitFor("ai.droverhand.client.companion"), ScreenAppLimit.ITSELF)
        assertEquals(ScreenLimits.limitFor("com.x8bit.bitwarden"), ScreenAppLimit.SECRETS)
        assertEquals(ScreenLimits.limitFor("com.chase.bank.mobile"), ScreenAppLimit.MONEY)
        assertEquals(ScreenLimits.limitFor("com.example.notes"), ScreenAppLimit.NONE)

        // Lifting refuseApps only lifts Secrets and Money on Android; System & Itself stay refused.
        val relaxed = ScreenChoices(refuseApps = false)
        assertFalse(ScreenLimits.isRefused("com.x8bit.bitwarden", choices = relaxed))
        assertFalse(ScreenLimits.isRefused("com.chase.bank.mobile", choices = relaxed))
        assertTrue(ScreenLimits.isRefused("com.android.settings", choices = relaxed))
        assertTrue(ScreenLimits.isRefused("com.android.systemui", choices = relaxed))
        assertTrue(ScreenLimits.isRefused("ai.droverhand.client", choices = relaxed))
    }

    @Test
    fun moneyAndPasswordAppsWithoutATellingNameAreRefused() {
        for ((app, label) in listOf(
            "com.chase.sig.android" to "Chase",
            "com.paypal.android.p2pmobile" to "PayPal",
            "com.venmo" to "Venmo",
            "com.squareup.cash" to "Cash App",
            "com.robinhood.android" to "Robinhood",
            "com.coinbase.android" to "Coinbase",
            "com.revolut.revolut" to "Revolut",
            "com.wf.wellsfargomobile" to "Wells Fargo",
            "com.schwab.mobile" to "Schwab",
        )) {
            assertEquals(ScreenLimits.limitFor(app, label), ScreenAppLimit.MONEY, app)
        }
        for ((app, label) in listOf(
            "com.dashlane" to "Dashlane", "com.callpod.android_apps.keeper" to "Keeper", "proton.android.pass" to "Proton Pass",
        )) {
            assertEquals(ScreenLimits.limitFor(app, label), ScreenAppLimit.SECRETS, app)
        }
    }

    @Test
    fun aRefusalNamesTheSwitchAsTheCompanionShowsIt() {
        for (limit in listOf(ScreenAppLimit.SECRETS, ScreenAppLimit.MONEY)) {
            val sentence = ScreenLimits.refusalSentence(limit, "Chase")
            assertTrue(sentence.contains("\"Allow password and money apps\""), sentence)
        }
    }

    @Test
    fun notificationSecretsRedactOtpAndResetLinksAndShapeFiltersRefused() {
        assertTrue(NotificationSecrets.looksSecret("Sign-in code", "Your verification code is 482910"))
        assertTrue(NotificationSecrets.looksSecret("Auth", "Click https://example.com/reset?token=abc"))
        assertFalse(NotificationSecrets.looksSecret("Calendar", "Standup in 10 minutes"))

        val shaped = ScreenNotifications.shape(
            showing = listOf(
                ScreenNotification("com.android.systemui", "System UI", "Private", "Hidden", 300L),
                ScreenNotification("com.sms.app", "Messages", "Login code", "Use 992811 to verify", 200L),
                ScreenNotification("com.mail.app", "Mail", "Hello", "Line 1\n\tLine 2", 100L),
            ),
            isRefused = { ScreenLimits.isRefused(it.packageName, it.app) },
        )
        assertEquals(shaped.notifications.size, 2)
        assertEquals(shaped.notifications[0].title, NotificationSecrets.HIDDEN_SENTENCE)
        assertNull(shaped.notifications[0].text)
        assertEquals(shaped.notifications[1].text, "Line 1 Line 2")
    }

    @Test
    fun phoneKeysPictureSwipeAndUpdatesBehaveAsSpecified() {
        assertEquals(PhoneKeys.normalize(listOf("home")).getOrThrow(), "super")
        assertTrue(PhoneKeys.normalize(listOf("ctrl", "c")).isFailure)
        assertTrue(PhoneKeys.normalize(listOf("f12")).isFailure)

        val scale = PhonePicture.computeScale(RectInt(0, 0, 1080, 2400), maxSide = 1200)
        assertEquals(scale.pictureWidth, 540)
        assertEquals(scale.pictureHeight, 1200)
        val (px, py) = PhonePicture.inPicture(540, 1200, scale)
        assertEquals(px, 270)
        assertEquals(py, 600)
        val (dx, dy) = PhonePicture.onDisplay(px, py, scale)
        assertEquals(dx, 540)
        assertEquals(dy, 1200)

        val swipe = PhoneSwipe.compute(1080, 2400, RectInt(0, 0, 1080, 2400), "down", clicks = 3)
        assertTrue(swipe.startY > swipe.endY)
        assertTrue(swipe.startY <= 2160 && swipe.endY >= 240)

        assertTrue(CompanionUpdates.compareVersions("0.2.0", "0.1.9") > 0)
        assertTrue(CompanionUpdates.compareVersions("android-v0.1.3001", "0.1.3000") > 0)
        assertEquals(
            CompanionUpdates.buildDownloadUrl("v1.2.3"),
            "https://github.com/Forrest-Technologies/droverhand/releases/download/v1.2.3/droverhand-companion.apk",
        )
        assertEquals(
            CompanionUpdates.buildDownloadUrl("android-v0.1.3001"),
            "https://github.com/Forrest-Technologies/droverhand/releases/download/android-v0.1.3001/droverhand-companion.apk",
        )
        assertNull(CompanionUpdates.buildDownloadUrl("../evil"))
        val newer = CompanionUpdates.Release(
            tag = "android-v0.1.3001",
            draft = false,
            prerelease = false,
            assetNames = listOf(CompanionUpdates.ASSET_NAME),
        )
        val selected = CompanionUpdates.select(
            listOf(
                CompanionUpdates.Release("v0.1.9999", draft = true, prerelease = false, assetNames = listOf(CompanionUpdates.ASSET_NAME)),
                CompanionUpdates.Release("android-v0.1.3002", draft = false, prerelease = false, assetNames = listOf("other.apk")),
                newer,
            ),
            currentVersion = "0.1.3000",
        )
        assertEquals(selected?.version, "0.1.3001")
        assertEquals(
            selected?.downloadUrl,
            "https://github.com/Forrest-Technologies/droverhand/releases/download/android-v0.1.3001/droverhand-companion.apk",
        )
        assertNull(CompanionUpdates.select(listOf(newer), currentVersion = "0.1.3001"))
        val fixed = newer.copy(tag = "companion", title = "DroverHand Companion 0.1.45")
        assertEquals(
            CompanionUpdates.select(listOf(fixed), "0.1.44")?.downloadUrl,
            "https://github.com/Forrest-Technologies/droverhand/releases/download/companion/droverhand-companion.apk",
        )
        assertNull(CompanionUpdates.select(listOf(fixed), "0.1.45"))
        assertNull(CompanionUpdates.select(listOf(fixed.copy(draft = true)), "0.1.44"))
        val appPrerelease = newer.copy(tag = "android-play-v0.1.0-internal.178", prerelease = true)
        assertNull(CompanionUpdates.select(listOf(appPrerelease), "0.1.44"))
        assertEquals(CompanionUpdates.select(listOf(appPrerelease, fixed), "0.1.44")?.version, "0.1.45")
    }

    @Test
    fun connectorApiPairsRefreshesClaimsAndSubmitsResult() = runTest {
        val server = MockWebServer()
        server.start()
        try {
            val origin = server.url("").toString().removeSuffix("/")
            var saved: ConnectorCredential? = null
            val store = object : ConnectorTokenStore {
                override suspend fun load(): ConnectorCredential? = saved
                override suspend fun save(credential: ConnectorCredential) { saved = credential }
                override suspend fun delete() { saved = null }
            }
            server.enqueue(
                MockResponse().setResponseCode(200).setBody(
                    """{"accessToken":"acc1","expiresIn":900,"refreshToken":"ref1","connectorId":"cid-1","connectorName":"Pixel 9","accountName":"Sam","spaceName":"Home"}""",
                ),
            )
            val cred = ConnectorApi.pair(origin, "abcd-efgh-jklm", "Pixel 9", "0.1.0")
            assertEquals(cred.accountName, "Sam")
            assertEquals(cred.spaceName, "Home")
            assertNull(saved)
            store.save(cred)

            val api = ConnectorApi(origin, store)
            // First call refreshes access token, then sends state.
            server.enqueue(
                MockResponse().setResponseCode(200).setBody(
                    """{"accessToken":"acc2","expiresIn":900,"refreshToken":"ref2"}""",
                ),
            )
            server.enqueue(MockResponse().setResponseCode(204))
            api.sendState(
                ConnectorStateRequest(
                    folders = listOf(ConnectorFolder("Shared", "Shared")),
                    screen = ConnectorScreen(1080, 2400, "android"),
                    version = "0.1.0",
                ),
            )
            assertEquals(saved?.refreshToken, "ref2")

            // Claim returns a job, heartbeat returns cancel=false, result submits 204.
            server.enqueue(
                MockResponse().setResponseCode(200).setBody(
                    """{"id":"job-1","claimId":"claim-1","kind":"screen_clipboard_read","request":{}}""",
                ),
            )
            val job = api.claim()
            assertNotNull(job)
            assertEquals(job!!.kind, "screen_clipboard_read")

            server.enqueue(MockResponse().setResponseCode(200).setBody("""{"cancel":false}"""))
            assertTrue(api.heartbeat(job))

            server.enqueue(MockResponse().setResponseCode(204))
            val router = CompanionJobRouter(screen = null, folderJobs = null, choicesProvider = { ScreenChoices.Safe })
            val outcome = router.execute(job)
            assertTrue(outcome.isError)
            assertEquals(outcome.result.jsonObject["error"]?.jsonPrimitive?.content, PhoneGuide.CLIPBOARD_READ_REFUSAL)
            api.submitResult(job, outcome)
        } finally {
            server.shutdown()
        }
    }
}
