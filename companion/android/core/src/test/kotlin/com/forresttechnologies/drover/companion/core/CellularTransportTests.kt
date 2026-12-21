package com.forresttechnologies.drover.companion.core

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.IOException
import java.net.ServerSocket
import java.net.Socket
import java.time.Instant
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.testng.Assert.assertEquals
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.Assert.expectThrows
import org.testng.annotations.Test

class CellularTransportTests {
    @Test
    fun offerMustMatchThePhoneBuildAndTimeWindow() {
        val json = """{"requestId":"10000000-0000-0000-0000-000000000001","connectorId":"phone",
            "spaceId":"space","connectionId":"model","model":"live","voice":"voice",
            "destination":"+14155550123","verifiedBuild":"build","expiresAt":"2026-01-01T00:10:00+00:00"}"""
        val now = Instant.parse("2026-01-01T00:00:00Z")
        val offer = ConnectorApi.wireJson.decodeFromString<CellularOffer>(json)
        assertEquals(offer.remainingMillis("phone", "build", now), 600_000L)
        expectThrows(IllegalArgumentException::class.java) { offer.remainingMillis("other", "build", now) }
        expectThrows(IllegalArgumentException::class.java) { offer.remainingMillis("phone", "other", now) }
        expectThrows(IllegalArgumentException::class.java) { offer.remainingMillis("phone", "build", now.plusSeconds(600)) }
        expectThrows(IllegalArgumentException::class.java) { offer.remainingMillis("phone", "build", now.minusSeconds(1)) }
        for (bad in listOf(json.replace("+1415", "+1900"), json.replace("10000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000000"),
            json.replace("{", """{"fromBot":false,"""))) {
            expectThrows(IllegalArgumentException::class.java) {
                ConnectorApi.wireJson.decodeFromString<CellularOffer>(bad).remainingMillis("phone", "build", now)
            }
        }
    }

    @Test
    fun refusalOrLostPairingNeverReleasesDial() {
        for ((signal, allowed) in listOf(4 to true, 2 to false)) {
            val output = ByteArrayOutputStream()
            val frames = Channel<ByteArray>(1)
            frames.trySend(byteArrayOf(signal.toByte()))
            expectThrows(IllegalStateException::class.java) {
                runBlocking {
                    carryCellular(DataInputStream(ByteArrayInputStream(byteArrayOf())), output,
                        frames, { allowed }, { error("Unexpected send") }, {})
                }
            }
            assertEquals(output.size(), 0)
        }
    }

    @Test
    fun truncatedPhoneAudioCannotBeSentAsSilenceOrNormalHangup() {
        val sent = mutableListOf<ByteArray>()
        val frames = Channel<ByteArray>(1)
        frames.trySend(byteArrayOf(2))
        expectThrows(IOException::class.java) {
            runBlocking {
                carryCellular(DataInputStream(ByteArrayInputStream(byteArrayOf(3, 0, 42))),
                    ByteArrayOutputStream(), frames, { true }, {
                        sent.add(it)
                        frames.trySend(byteArrayOf(4))
                    }, {})
            }
        }
        assertEquals(sent.single(), byteArrayOf(3))
    }

    @Test(timeOut = 15_000)
    fun websocketDeliversBothAudioDirectionsFlushAndConfirmedDisconnect() = runBlocking {
        val caller = ByteArray(960) { (it % 121).toByte() }
        val voice = ByteArray(960) { (255 - it).toByte() }
        val received = Channel<ByteArray>(2)
        MockWebServer().use { server ->
            server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (text == "offer") webSocket.send(byteArrayOf(2).toByteString())
                }
                override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                    received.trySend(bytes.toByteArray())
                    if (bytes.size == 1) {
                        webSocket.send(byteArrayOf(4).toByteString())
                    } else {
                        webSocket.send(voice.toByteString())
                        webSocket.send(byteArrayOf(1).toByteString())
                        webSocket.send(byteArrayOf(6).toByteString())
                    }
                }
                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(code, null)
                }
            }))
            server.start()
            ServerSocket(0, 1, java.net.InetAddress.getLoopbackAddress()).use { listener ->
                Socket(listener.inetAddress, listener.localPort).use { device ->
                    device.soTimeout = 5_000
                    listener.accept().use { pipe ->
                        val uri = java.net.URI("ws://localhost:${server.port}/api/connector/cellular/v1/call")
                        val socket = CellularSocket(uri, mapOf("Drover-Prior-Consent" to "ask"))
                        val running = async(Dispatchers.IO) {
                            socket.runCall("offer", DataInputStream(pipe.getInputStream()), pipe.getOutputStream(),
                                { true }, { pipe.close() })
                        }
                        val input = DataInputStream(device.getInputStream())
                        val output = device.getOutputStream()
                        assertEquals(input.readUnsignedByte(), 2)
                        output.write(3)
                        assertEquals(input.readUnsignedByte(), 4)
                        output.write(0)
                        output.write(caller)
                        assertEquals(input.readUnsignedByte(), 0)
                        assertEquals(ByteArray(960).also(input::readFully), voice)
                        assertEquals(input.readUnsignedByte(), 1)
                        assertEquals(input.readUnsignedByte(), 6)
                        output.write(5)
                        withTimeout(5_000) { running.await() }
                        assertEquals(received.receive(), byteArrayOf(3))
                        assertEquals(received.receive(), caller)
                        val request = server.takeRequest(1, TimeUnit.SECONDS)!!
                        assertNull(request.getHeader("Origin"))
                        assertEquals(request.getHeader("Drover-Prior-Consent"), "ask")
                        assertTrue(socket.isClosed)
                    }
                }
            }
        }
    }
}
