package com.forresttechnologies.drover.react

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.Base64
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class CallSocketClientTest {

    @Test
    fun upgradesWithBearerNoOriginAndExchangesTextAndBinaryFrames() {
        val server = LocalWebSocketServer()
        try {
            server.onConnected = { input, output ->
                writeServerTextFrame(output, """{"type":"ready","model":"m","voice":"v"}""")
                val botPcm = byteArrayOf(1, 0, 2, 0, 3, 0, 4, 0)
                writeServerBinaryFrame(output, botPcm)

                val clientText = readClientFrame(input)
                server.receivedFrames.add(clientText)
                val clientBinary = readClientFrame(input)
                server.receivedFrames.add(clientBinary)

                writeServerCloseFrame(output)
            }

            val sessions = CallSocketSessions()
            sessions.open(
                "call-1",
                CallSocketRequest(
                    url = "ws://127.0.0.1:${server.port}/api/spaces/space-a/threads/thread-1/call?vf=bin&va=1",
                    headers = listOf("Authorization" to "Bearer secret-call-token"),
                ),
            )

            val first = sessions.receive("call-1")
            assertNotNull(first)
            assertEquals(first!!.text, """{"type":"ready","model":"m","voice":"v"}""")
            assertNull(first.data)

            val second = sessions.receive("call-1")
            assertNotNull(second)
            assertNull(second!!.text)
            assertTrue(second.data!!.contentEquals(byteArrayOf(1, 0, 2, 0, 3, 0, 4, 0)))

            sessions.send("call-1", """{"type":"interrupt","heardMs":120}""", null)
            val micPcm = byteArrayOf(0x10, 0x00, 0x20, 0x00)
            sessions.send("call-1", null, micPcm)

            val end = sessions.receive("call-1")
            assertNull(end)
            sessions.close("call-1")
            sessions.close("call-1")

            assertEquals(server.handshakes.size, 1)
            val handshake = server.handshakes[0]
            assertTrue(handshake.contains("GET /api/spaces/space-a/threads/thread-1/call?vf=bin&va=1"))
            assertTrue(handshake.contains("Authorization: Bearer secret-call-token"))
            assertFalse(handshake.lowercase().contains("\r\norigin:"))
            assertEquals(server.receivedFrames.size, 2)
            assertEquals(server.receivedFrames[0].opcode, 1)
            assertEquals(String(server.receivedFrames[0].payload, StandardCharsets.UTF_8), """{"type":"interrupt","heardMs":120}""")
            assertEquals(server.receivedFrames[1].opcode, 2)
            assertTrue(server.receivedFrames[1].payload.contentEquals(micPcm))
        } finally {
            server.close()
        }
    }

    @Test
    fun rejectsOriginHeaderInvalidUrlsCredentialsAndOversizeOutboundAudio() {
        val client = CallSocketClient()

        fun assertUnopenable(request: CallSocketRequest, secret: String) {
            try {
                client.open(request)
                throw AssertionError("Expected request to be refused.")
            } catch (ex: IllegalArgumentException) {
                assertEquals(ex.message, CallSocketClient.UNOPENABLE)
                assertFalse(ex.message!!.contains(secret))
            }
        }

        assertUnopenable(
            CallSocketRequest("https://example.test/api/spaces/s/threads/t/call", emptyList()),
            "example",
        )
        assertUnopenable(
            CallSocketRequest("ws://user:secret-pass@example.test/api/spaces/s/threads/t/call", emptyList()),
            "secret-pass",
        )
        assertUnopenable(
            CallSocketRequest("ws://example.test/api/spaces/s/threads/t/call", listOf("Origin" to "https://evil.test")),
            "evil",
        )
        assertUnopenable(
            CallSocketRequest("ws://example.test/api/spaces/s/threads/t/call", listOf("X-Bad" to "a\r\nCookie: stolen")),
            "stolen",
        )

        val server = LocalWebSocketServer()
        try {
            server.onConnected = { input, _ ->
                while (input.read() != -1) {
                    // Hold open while testing send validation.
                }
            }
            val sessions = CallSocketSessions()
            sessions.open(
                "limit",
                CallSocketRequest("ws://127.0.0.1:${server.port}/api/spaces/s/threads/t/call", emptyList()),
            )
            var refused = false
            try {
                sessions.send("limit", null, ByteArray(CallSocketClient.MAX_OUTBOUND_BINARY_BYTES + 1))
            } catch (ex: IllegalArgumentException) {
                refused = ex.message == CallSocketClient.SEND_FAILED
            }
            assertTrue(refused)
            sessions.close("limit")
        } finally {
            server.close()
        }
    }

    @Test(timeOut = 10000)
    fun oversizeInboundFrameDisconnectsTheCall() {
        val server = LocalWebSocketServer()
        try {
            server.onConnected = { input, output ->
                // Wait for open() to return before exercising the receive limit.
                readClientFrame(input)
                writeServerBinaryFrame(output, ByteArray(129))
                while (input.read() != -1) {
                    // The client must initiate the disconnect.
                }
            }
            val sessions = CallSocketSessions(CallSocketClient(maxInboundFrameBytes = 128))
            sessions.open(
                "oversize",
                CallSocketRequest("ws://127.0.0.1:${server.port}/api/spaces/s/threads/t/call", emptyList()),
            )
            sessions.send("oversize", "ready", null)
            assertNull(sessions.receive("oversize"))
            sessions.close("oversize")
        } finally {
            server.close()
        }
    }

    @Test
    fun closeBeforeOpenPreventsConnectionAndCloseUnblocksReceive() {
        val server = LocalWebSocketServer()
        try {
            val sessions = CallSocketSessions()
            sessions.close("early")
            var cancelled = false
            try {
                sessions.open(
                    "early",
                    CallSocketRequest("ws://127.0.0.1:${server.port}/api/spaces/s/threads/t/call", emptyList()),
                )
            } catch (_: CallSocketCancelled) {
                cancelled = true
            }
            assertTrue(cancelled)
            assertTrue(server.handshakes.isEmpty())

            server.onConnected = { input, _ ->
                while (input.read() != -1) {
                    // Hold open so receive blocks until close.
                }
            }
            sessions.open(
                "blocking",
                CallSocketRequest("ws://127.0.0.1:${server.port}/api/spaces/s/threads/t/call", emptyList()),
            )
            val done = AtomicBoolean(false)
            val reader = Thread {
                val msg = sessions.receive("blocking")
                if (msg == null) done.set(true)
            }
            reader.isDaemon = true
            reader.start()
            Thread.sleep(60)
            sessions.close("blocking")
            reader.join(5_000)
            assertFalse(reader.isAlive)
            assertTrue(done.get())
        } finally {
            server.close()
        }
    }

    @Test
    fun connectionFailuresNeverEchoSecrets() {
        val closed = ServerSocket()
        val port = closed.use {
            it.bind(InetSocketAddress("127.0.0.1", 0))
            it.localPort
        }
        val sessions = CallSocketSessions()
        try {
            sessions.open(
                "fail",
                CallSocketRequest(
                    url = "ws://127.0.0.1:$port/api/spaces/s/threads/t/call",
                    headers = listOf("Authorization" to "Bearer top-secret-bearer"),
                ),
            )
            throw AssertionError("A closed port must fail.")
        } catch (ex: IOException) {
            assertEquals(ex.message, CallSocketClient.CONNECT_FAILED)
            assertFalse(ex.message!!.contains("top-secret-bearer"))
        }
    }

    private data class ReceivedFrame(val opcode: Int, val payload: ByteArray)

    private inner class LocalWebSocketServer : AutoCloseable {
        private val socket = ServerSocket()
        val handshakes = CopyOnWriteArrayList<String>()
        val receivedFrames = CopyOnWriteArrayList<ReceivedFrame>()
        val port: Int

        @Volatile
        var onConnected: (input: InputStream, output: OutputStream) -> Unit = { _, _ -> }

        init {
            socket.reuseAddress = true
            socket.bind(InetSocketAddress("127.0.0.1", 0))
            port = socket.localPort
            Thread({
                while (!socket.isClosed) {
                    val accepted = try {
                        socket.accept()
                    } catch (_: IOException) {
                        return@Thread
                    }
                    Thread { serve(accepted) }.apply { isDaemon = true }.start()
                }
            }, "drover-ws-test").apply { isDaemon = true }.start()
        }

        private fun serve(accepted: Socket) {
            accepted.use { client ->
                try {
                    val input = client.getInputStream()
                    val output = client.getOutputStream()
                    val request = readHeaders(input)
                    handshakes.add(request)
                    val key = request.lineSequence()
                        .firstOrNull { it.startsWith("Sec-WebSocket-Key:", ignoreCase = true) }
                        ?.substringAfter(':')
                        ?.trim()
                        ?: return
                    val accept = websocketAccept(key)
                    val response = "HTTP/1.1 101 Switching Protocols\r\n" +
                        "Upgrade: websocket\r\n" +
                        "Connection: Upgrade\r\n" +
                        "Sec-WebSocket-Accept: $accept\r\n\r\n"
                    output.write(response.toByteArray(StandardCharsets.ISO_8859_1))
                    output.flush()
                    onConnected(input, output)
                } catch (_: IOException) {
                    // Client closed during test teardown.
                }
            }
        }

        override fun close() {
            socket.close()
        }

        private fun readHeaders(input: InputStream): String {
            val out = StringBuilder()
            while (!out.endsWith("\r\n\r\n")) {
                val next = input.read()
                if (next == -1) break
                out.append(next.toChar())
            }
            return out.toString()
        }
    }

    private fun websocketAccept(key: String): String {
        val digest = MessageDigest.getInstance("SHA-1")
            .digest((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").toByteArray(StandardCharsets.ISO_8859_1))
        return Base64.getEncoder().encodeToString(digest)
    }

    private fun writeServerTextFrame(output: OutputStream, text: String) {
        writeServerFrame(output, 0x81, text.toByteArray(StandardCharsets.UTF_8))
    }

    private fun writeServerBinaryFrame(output: OutputStream, payload: ByteArray) {
        writeServerFrame(output, 0x82, payload)
    }

    private fun writeServerCloseFrame(output: OutputStream) {
        writeServerFrame(output, 0x88, byteArrayOf(0x03, 0xe8.toByte()))
    }

    private fun writeServerFrame(output: OutputStream, headerByte: Int, payload: ByteArray) {
        val out = ByteArrayOutputStream()
        out.write(headerByte)
        when {
            payload.size <= 125 -> out.write(payload.size)
            payload.size <= 65535 -> {
                out.write(126)
                out.write((payload.size shr 8) and 0xff)
                out.write(payload.size and 0xff)
            }
            else -> {
                out.write(127)
                val len = payload.size.toLong()
                for (shift in 56 downTo 0 step 8) {
                    out.write(((len shr shift) and 0xffL).toInt())
                }
            }
        }
        out.write(payload)
        output.write(out.toByteArray())
        output.flush()
    }

    private fun readClientFrame(input: InputStream): ReceivedFrame {
        val b0 = readByte(input)
        val b1 = readByte(input)
        val opcode = b0 and 0x0f
        val masked = (b1 and 0x80) != 0
        var length = (b1 and 0x7f).toLong()
        if (length == 126L) {
            length = ((readByte(input) shl 8) or readByte(input)).toLong()
        } else if (length == 127L) {
            length = 0L
            repeat(8) { length = (length shl 8) or readByte(input).toLong() }
        }
        val mask = if (masked) ByteArray(4) { readByte(input).toByte() } else null
        val payload = ByteArray(length.toInt())
        var read = 0
        while (read < payload.size) {
            val n = input.read(payload, read, payload.size - read)
            if (n == -1) throw IOException("Unexpected EOF reading client frame.")
            read += n
        }
        if (mask != null) {
            for (i in payload.indices) {
                payload[i] = (payload[i].toInt() xor mask[i % 4].toInt()).toByte()
            }
        }
        return ReceivedFrame(opcode, payload)
    }

    private fun readByte(input: InputStream): Int {
        val value = input.read()
        if (value == -1) throw IOException("Unexpected EOF.")
        return value
    }
}
