package com.forresttechnologies.drover.react

import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class StreamingHttpClientTest {

    @Test
    fun returnsEachSetCookieAndDoesNotReplayThem() {
        val server = LocalHttpServer()
        try {
            server.handler = { request, output, _ ->
                if (request.startsWith("GET /api/next")) {
                    write(
                        output,
                        "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n",
                    )
                } else {
                    write(
                        output,
                        "HTTP/1.1 200 OK\r\n" +
                            "Content-Type: application/json\r\n" +
                            "Set-Cookie: XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure\r\n" +
                            "Set-Cookie: Session=beta; Path=/; HttpOnly; Secure\r\n" +
                            "Content-Length: 2\r\n" +
                            "Connection: close\r\n" +
                            "\r\n" +
                            "{}",
                    )
                }
            }
            val client = StreamingHttpClient(maxChunkBytes = 8)
            val first = client.open(
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/session",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            val head = first.awaitHead()
            assertEquals(head.status, 200)
            assertEquals(
                head.setCookies,
                listOf(
                    "XSRF-TOKEN=alpha; Path=/; HttpOnly; Secure",
                    "Session=beta; Path=/; HttpOnly; Secure",
                ),
            )
            assertTrue(head.headers.none { it.first.equals("Set-Cookie", ignoreCase = true) })
            assertEquals(head.headers.first { it.first.equals("Content-Type", ignoreCase = true) }.second, "application/json")
            assertEquals(String(readAll(first), StandardCharsets.UTF_8), "{}")

            val second = client.open(
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/next",
                    method = "GET",
                    headers = listOf("Cookie" to "XSRF-TOKEN=alpha"),
                    body = null,
                ),
            )
            assertEquals(second.awaitHead().status, 204)
            assertNull(second.read())

            assertEquals(server.requests.size, 2)
            val followUp = server.requests[1]
            assertTrue(followUp.contains("Cookie: XSRF-TOKEN=alpha"))
            assertFalse(followUp.contains("Session=beta"))
            assertEquals(followUp.split("Cookie:").size - 1, 1)
        } finally {
            server.close()
        }
    }

    @Test
    fun readsResponseBodyInBoundedChunks() {
        val server = LocalHttpServer()
        try {
            server.handler = { _, output, _ ->
                write(
                    output,
                    "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: 10\r\nConnection: close\r\n\r\nabcdefghij",
                )
            }
            val exchange = StreamingHttpClient(maxChunkBytes = 4).open(
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/events",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            assertEquals(exchange.awaitHead().status, 200)
            val parts = mutableListOf<String>()
            while (true) {
                val chunk = exchange.read() ?: break
                assertTrue(chunk.size in 1..4)
                parts.add(String(chunk, StandardCharsets.UTF_8))
            }
            assertTrue(parts.size > 1)
            assertEquals(parts.joinToString(""), "abcdefghij")
        } finally {
            server.close()
        }
    }

    @Test
    fun postsExactBinaryBytesAndDoesNotFollowRedirects() {
        val payload = byteArrayOf(0x00, 0xff.toByte(), 0x80.toByte(), 0xc3.toByte(), 0x28, 0x0a, 0x7f, 0xfe.toByte(), 0x01, 0x00)
        val received = CopyOnWriteArrayList<ByteArray>()
        val server = LocalHttpServer()
        try {
            server.handler = { request, output, input ->
                if (request.startsWith("POST /api/upload")) {
                    received.add(readRawBody(request, input))
                    write(
                        output,
                        "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:${server.port}/api/landed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                    )
                } else {
                    write(
                        output,
                        "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok",
                    )
                }
            }
            val exchange = StreamingHttpClient().open(
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/upload",
                    method = "POST",
                    headers = listOf("Content-Type" to "application/octet-stream"),
                    body = payload,
                ),
            )
            val head = exchange.awaitHead()
            assertEquals(head.status, 302)
            assertEquals(server.requests.size, 1)
            assertTrue(received[0].contentEquals(payload))
            assertFalse(server.requests.any { it.contains("/api/landed") })
        } finally {
            server.close()
        }
    }

    @Test
    fun doesNotFollowRedirects() {
        val server = LocalHttpServer()
        try {
            server.handler = { _, output, _ ->
                write(
                    output,
                    "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:${server.port}/api/landed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                )
            }
            val exchange = StreamingHttpClient().open(
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/start",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            val head = exchange.awaitHead()
            assertEquals(head.status, 302)
            assertEquals(head.headers.first { it.first.equals("Location", ignoreCase = true) }.second, "http://127.0.0.1:${server.port}/api/landed")
            assertEquals(server.requests.size, 1)
            assertTrue(server.requests[0].contains("GET /api/start"))
            assertFalse(server.requests.any { it.contains("/api/landed") })
        } finally {
            server.close()
        }
    }

    @Test
    fun cancelBeforeHeadersStopsTheCall() {
        val server = LocalHttpServer()
        try {
            server.handler = { _, _, input ->
                while (input.read() != -1) {
                    // Hold the socket open until the client cancels.
                }
            }
            val sessions = StreamingHttpSessions()
            val cancelled = AtomicBoolean(false)
            val worker = Thread {
                try {
                    sessions.open(
                        "held",
                        StreamingRequest(
                            url = "http://127.0.0.1:${server.port}/api/events",
                            method = "GET",
                            headers = emptyList(),
                            body = null,
                        ),
                    )
                } catch (_: StreamingCancelled) {
                    cancelled.set(true)
                }
            }
            worker.isDaemon = true
            worker.start()
            val deadline = System.currentTimeMillis() + 5_000
            while (server.requests.isEmpty() && System.currentTimeMillis() < deadline) {
                Thread.sleep(10)
            }
            assertFalse(server.requests.isEmpty())
            sessions.cancel("held")
            worker.join(5_000)
            assertFalse(worker.isAlive)
            assertTrue(cancelled.get())
        } finally {
            server.close()
        }
    }

    @Test
    fun cancelUnblocksAHeldStream() {
        val server = LocalHttpServer()
        try {
            server.handler = { _, output, input ->
                write(
                    output,
                    "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n",
                )
                while (input.read() != -1) {
                    // Keep the chunked body open so the next read blocks.
                }
            }
            val exchange = StreamingHttpClient().open(
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/events",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            assertEquals(exchange.awaitHead().status, 200)
            assertEquals(String(exchange.read()!!, StandardCharsets.UTF_8), "hello")
            val cancelled = AtomicBoolean(false)
            val worker = Thread {
                try {
                    exchange.read()
                } catch (_: StreamingCancelled) {
                    cancelled.set(true)
                }
            }
            worker.isDaemon = true
            worker.start()
            Thread.sleep(100)
            exchange.cancel()
            worker.join(5_000)
            assertFalse(worker.isAlive)
            assertTrue(cancelled.get())
        } finally {
            server.close()
        }
    }

    @Test
    fun emptyResponseReleasesTheExchange() {
        val server = LocalHttpServer()
        try {
            val sessions = StreamingHttpSessions()
            val head = sessions.open(
                "empty",
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/antiforgery",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            assertEquals(head.status, 204)
            var released = false
            try {
                sessions.read("empty")
            } catch (ex: IOException) {
                released = ex.message == "The response could not be read."
            }
            assertTrue(released)
        } finally {
            server.close()
        }
    }

    @Test
    fun cancelRecordedBeforeOpenDoesNotConnect() {
        val server = LocalHttpServer()
        try {
            val sessions = StreamingHttpSessions()
            sessions.cancel("early")
            var cancelled = false
            try {
                sessions.open(
                    "early",
                    StreamingRequest(
                        url = "http://127.0.0.1:${server.port}/api/session",
                        method = "GET",
                        headers = emptyList(),
                        body = null,
                    ),
                )
            } catch (_: StreamingCancelled) {
                cancelled = true
            }
            assertTrue(cancelled)
            Thread.sleep(50)
            assertTrue(server.requests.isEmpty())
        } finally {
            server.close()
        }
    }

    @Test
    fun failuresDoNotEchoSecrets() {
        val closed = ServerSocket()
        val port = closed.use {
            it.bind(InetSocketAddress("127.0.0.1", 0))
            it.localPort
        }
        val exchange = StreamingHttpClient().open(
            StreamingRequest(
                url = "http://127.0.0.1:$port/api/session",
                method = "GET",
                headers = listOf(
                    "Authorization" to "Bearer secret-token",
                    "Cookie" to "Session=secret-cookie",
                ),
                body = null,
            ),
        )
        try {
            exchange.awaitHead()
            throw AssertionError("A closed port must fail.")
        } catch (ex: IOException) {
            assertEquals(ex.message, "Couldn’t connect.")
            assertFalse(ex.message!!.contains("secret"))
        }

        try {
            StreamingHttpClient().open(
                StreamingRequest(
                    url = "https://user:secret-password@example.test/api/session",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            throw AssertionError("A URL with a password must be refused.")
        } catch (ex: IllegalArgumentException) {
            assertEquals(ex.message, "The request could not be opened.")
            assertFalse(ex.message!!.contains("secret-password"))
        }

        try {
            StreamingHttpClient().open(
                StreamingRequest(
                    url = "http://127.0.0.1/api/session",
                    method = "GET",
                    headers = listOf("X-Test" to "bad\r\nCookie: stolen"),
                    body = null,
                ),
            )
            throw AssertionError("A split header must be refused.")
        } catch (ex: IllegalArgumentException) {
            assertEquals(ex.message, "The request could not be opened.")
            assertFalse(ex.message!!.contains("stolen"))
        }
    }

    private fun readAll(exchange: StreamingExchange): ByteArray {
        val out = java.io.ByteArrayOutputStream()
        while (true) {
            val chunk = exchange.read() ?: break
            out.write(chunk)
        }
        return out.toByteArray()
    }

    private fun readRawBody(request: String, input: InputStream): ByteArray {
        val length = request.lineSequence()
            .firstOrNull { it.startsWith("Content-Length:", ignoreCase = true) }
            ?.substringAfter(':')
            ?.trim()
            ?.toIntOrNull()
            ?: 0
        if (length <= 0) return ByteArray(0)
        val bytes = ByteArray(length)
        var read = 0
        while (read < length) {
            val next = input.read(bytes, read, length - read)
            if (next == -1) break
            read += next
        }
        return if (read == bytes.size) bytes else bytes.copyOf(read)
    }

    private fun write(output: OutputStream, text: String) {
        output.write(text.toByteArray(StandardCharsets.ISO_8859_1))
        output.flush()
    }

    private class LocalHttpServer : AutoCloseable {
        private val socket = ServerSocket()
        val requests = CopyOnWriteArrayList<String>()
        val port: Int

        @Volatile
        var handler: (request: String, output: OutputStream, input: InputStream) -> Unit = { _, output, _ ->
            output.write("HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray(StandardCharsets.ISO_8859_1))
            output.flush()
        }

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
            }, "drover-http-test").apply { isDaemon = true }.start()
        }

        private fun serve(accepted: Socket) {
            accepted.use { client ->
                try {
                    val input = client.getInputStream()
                    val request = readHeaders(input)
                    requests.add(request)
                    handler(request, client.getOutputStream(), input)
                } catch (_: IOException) {
                    // The client cancelled or the server is closing.
                }
            }
        }

        override fun close() {
            socket.close()
        }

        private fun readHeaders(input: InputStream): String {
            val text = StringBuilder()
            while (!text.endsWith("\r\n\r\n")) {
                val next = input.read()
                if (next == -1) break
                text.append(next.toChar())
                if (text.length > 65_536) error("Request headers exceeded the test limit.")
            }
            return text.toString()
        }
    }
}
