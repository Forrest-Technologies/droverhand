package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.buildJsonObject
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotSame
import org.testng.Assert.assertSame
import org.testng.Assert.assertTrue
import org.testng.Assert.expectThrows
import org.testng.annotations.Test
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** What a server that restarts, or a phone that stops at a bad moment, may not break. */
class ConnectorRecoveryTests {
    private class Store(origin: String) : ConnectorTokenStore {
        @Volatile var saved: ConnectorCredential? = ConnectorCredential(origin, "r0", "id", "Phone", "Sam", "Home")
        override suspend fun load() = saved
        override suspend fun save(credential: ConnectorCredential) { saved = credential }
        override suspend fun delete() { saved = null }
    }

    private val job = ConnectorJobAssignment("job-1", "claim-1", "screen_windows", buildJsonObject { })
    private val token = MockResponse().setBody("""{"accessToken":"a","expiresIn":900,"refreshToken":"r1"}""")

    /** A server that hands out one job and answers each path with what [answer] says, or with 204. */
    private fun withServer(
        answer: (String) -> MockResponse?,
        test: suspend (origin: String, seen: List<String>) -> Unit,
    ) {
        val seen = CopyOnWriteArrayList<String>()
        val claims = AtomicInteger()
        val server = MockWebServer()
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.path.orEmpty()
                seen += path
                return answer(path) ?: when {
                    path.endsWith("/refresh") -> token
                    path.endsWith("/claim") && claims.getAndIncrement() == 0 -> MockResponse().setBody(
                        """{"id":"job-1","claimId":"claim-1","kind":"screen_windows","request":{}}""",
                    )
                    path.endsWith("/claim") -> MockResponse().setResponseCode(204)
                        .setHeadersDelay(50, TimeUnit.MILLISECONDS)
                    else -> MockResponse().setResponseCode(204)
                }
            }
        }
        server.start()
        try {
            runBlocking { withTimeout(20_000) { test(server.url("").toString().removeSuffix("/"), seen) } }
        } finally {
            server.shutdown()
        }
    }

    /** Runs a job for [workMs] beside heartbeats and answers whether it was left to end. */
    private suspend fun jobEnds(origin: String, workMs: Long, leaseMs: Long = 45_000L): Boolean {
        val ended = CompletableDeferred<Boolean>()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val loop = ConnectorLoop(
            api = ConnectorApi(origin, Store(origin)),
            stateProvider = { ConnectorStateRequest(emptyList()) },
            executor = {
                try {
                    delay(workMs)
                    ended.complete(true)
                } finally {
                    ended.complete(false)
                }
                LocalJobOutcome(buildJsonObject { })
            },
            heartbeatIntervalMs = 20L,
            leaseMs = leaseMs,
        )
        scope.launch { loop.run(this) }
        return ended.await().also { scope.cancel() }
    }

    @Test
    fun aServerThatIsBusyOrRestartingDoesNotEndTheJob() {
        for (code in listOf(400, 403, 429, 500, 502, 503)) {
            withServer({ path -> MockResponse().setResponseCode(code).takeIf { path.endsWith("/heartbeat") } }) { origin, seen ->
                assertTrue(jobEnds(origin, workMs = 200), "$code")
                assertTrue(seen.any { it.endsWith("/heartbeat") }, "$code")
            }
        }
    }

    @Test
    fun aDefiniteAnswerEndsTheJob() {
        for (answer in listOf(404, 409, 410).map { MockResponse().setResponseCode(it) } +
            MockResponse().setBody("""{"cancel":true}""")) {
            withServer({ path -> answer.takeIf { path.endsWith("/heartbeat") } }) { origin, _ ->
                assertFalse(jobEnds(origin, workMs = 10_000), answer.status)
            }
        }
    }

    @Test
    fun aJobWhoseLeaseRanOutEnds() =
        withServer({ path -> MockResponse().setResponseCode(502).takeIf { path.endsWith("/heartbeat") } }) { origin, _ ->
            assertFalse(jobEnds(origin, workMs = 10_000, leaseMs = 100))
        }

    @Test
    fun aPhoneThatWasRemovedEndsItsJob() {
        val refreshes = AtomicInteger()
        withServer({ path ->
            when {
                path.endsWith("/heartbeat") -> MockResponse().setResponseCode(401)
                path.endsWith("/refresh") && refreshes.getAndIncrement() > 0 -> MockResponse().setResponseCode(401)
                else -> null
            }
        }) { origin, _ -> assertFalse(jobEnds(origin, workMs = 10_000)) }
    }

    @Test
    fun aResultIsSentAgainAfterAShortOutage() {
        val results = AtomicInteger()
        withServer({ path ->
            if (path.endsWith("/result") && results.incrementAndGet() < 3) MockResponse().setResponseCode(502) else null
        }) { origin, seen ->
            val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
            val runs = AtomicInteger()
            val loop = ConnectorLoop(
                api = ConnectorApi(origin, Store(origin)),
                stateProvider = { ConnectorStateRequest(emptyList()) },
                executor = {
                    runs.incrementAndGet()
                    LocalJobOutcome(buildJsonObject { })
                },
                retryMs = 10L,
            )
            scope.launch { loop.run(this) }
            while (seen.count { it.endsWith("/claim") } < 2) delay(10)
            scope.cancel()
            assertEquals(results.get(), 3)
            assertEquals(runs.get(), 1)
        }
    }

    @Test
    fun onlyAnUnauthorizedRefreshMeansThatThePhoneWasRemoved() {
        for (code in listOf(400, 403, 404, 429, 500, 503)) {
            withServer({ path -> MockResponse().setResponseCode(code).takeIf { path.endsWith("/refresh") } }) { origin, _ ->
                expectThrows(ConnectorRefusedException::class.java) { runBlocking { ConnectorApi(origin, Store(origin)).claim() } }
            }
        }
        withServer({ path -> MockResponse().setResponseCode(401).takeIf { path.endsWith("/refresh") } }) { origin, _ ->
            expectThrows(ConnectorRemovedException::class.java) { runBlocking { ConnectorApi(origin, Store(origin)).claim() } }
        }
        // The refresh works, so the server knows the phone whatever else it answers.
        withServer({ path -> MockResponse().setResponseCode(401).takeIf { path.endsWith("/claim") } }) { origin, _ ->
            expectThrows(ConnectorRefusedException::class.java) { runBlocking { ConnectorApi(origin, Store(origin)).claim() } }
        }
    }

    @Test
    fun stoppingDuringARefreshKeepsTheNewToken() {
        val asked = CompletableDeferred<Unit>()
        withServer({ path ->
            if (path.endsWith("/refresh")) {
                asked.complete(Unit)
                token.clone().setHeadersDelay(200, TimeUnit.MILLISECONDS)
            } else {
                null
            }
        }) { origin, _ ->
            val store = Store(origin)
            val claiming = CoroutineScope(Dispatchers.Default).launch { ConnectorApi(origin, store).claim() }
            asked.await()
            claiming.cancelAndJoin()
            assertEquals(store.saved?.refreshToken, "r1")
        }
    }

    @Test
    fun aPairingHasOneClientHoweverOftenTheConnectorStarts() {
        val store = Store("https://drover.example")
        val clients = ConnectorClients(store)
        val credential = store.saved!!
        val first = clients.of(credential)
        assertSame(clients.of(credential.copy(refreshToken = "r9")), first)
        assertNotSame(clients.of(credential.copy(connectorId = "other")), first)
    }

    @Test
    fun aRemovedPhoneIsToldWhy() =
        withServer({ path -> MockResponse().setResponseCode(401).takeIf { path.endsWith("/refresh") } }) { origin, _ ->
            val told = CompletableDeferred<String>()
            val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
            val loop = ConnectorLoop(
                api = ConnectorApi(origin, Store(origin)),
                stateProvider = { ConnectorStateRequest(emptyList()) },
                executor = { LocalJobOutcome(buildJsonObject { }) },
                onRemoved = { told.complete(it) },
            )
            scope.launch { loop.run(this) }
            assertEquals(told.await(), "This phone was removed from the server. Pair it again to reconnect.")
            scope.cancel()
        }
}
