package com.forresttechnologies.drover.react

import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.concurrent.CopyOnWriteArrayList
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class StreamingHttpLiveContractTest {

    @Test
    fun postsJsonAndDoesNotReplaySignInCookies() {
        val server = LocalHttpServer()
        try {
            server.handler = { request, output, input ->
                if (request.startsWith("POST /api/sign-in")) {
                    val body = readBody(request, input)
                    server.bodies[server.bodies.lastIndex] = body
                    assertTrue(body.contains("ada@example.com"))
                    write(
                        output,
                        "HTTP/1.1 200 OK\r\n" +
                            "Content-Type: application/json\r\n" +
                            "Set-Cookie: XSRF-TOKEN=anti; Path=/; HttpOnly\r\n" +
                            "Set-Cookie: Session=signed; Path=/; HttpOnly\r\n" +
                            "Content-Length: 11\r\n" +
                            "Connection: close\r\n" +
                            "\r\n" +
                            "{\"ok\":true}",
                    )
                } else {
                    write(
                        output,
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}",
                    )
                }
            }
            val sessions = StreamingHttpSessions(StreamingHttpClient(maxChunkBytes = 8))
            val signed = sessions.open(
                "sign-in",
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/sign-in",
                    method = "POST",
                    headers = listOf(
                        "Accept" to "application/json",
                        "Content-Type" to "application/json",
                        "Cookie" to "XSRF-TOKEN=anti",
                        "X-XSRF-TOKEN" to "anti",
                    ),
                    body = "{\"email\":\"ada@example.com\",\"password\":\"secret\"}".toByteArray(StandardCharsets.UTF_8),
                ),
            )
            assertEquals(signed.status, 200)
            assertEquals(
                signed.setCookies,
                listOf(
                    "XSRF-TOKEN=anti; Path=/; HttpOnly",
                    "Session=signed; Path=/; HttpOnly",
                ),
            )
            assertEquals(readAll(sessions, "sign-in"), "{\"ok\":true}")

            val next = sessions.open(
                "session",
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/session",
                    method = "GET",
                    headers = listOf("Authorization" to "Bearer access-1"),
                    body = null,
                ),
            )
            assertEquals(next.status, 200)
            assertEquals(readAll(sessions, "session"), "{}")
            assertEquals(server.requests.size, 2)
            assertTrue(server.requests[0].contains("POST /api/sign-in"))
            assertTrue(server.bodies[0].contains("ada@example.com"))
            assertFalse(server.bodies[0].contains("refresh-"))
            val followUp = server.requests[1]
            assertTrue(followUp.contains("Authorization: Bearer access-1"))
            assertFalse(followUp.contains("Session=signed"))
            assertFalse(followUp.contains("Cookie:"))
        } finally {
            server.close()
        }
    }

    @Test
    fun streamsServerSentEventsUntilTheRunEnds() {
        val server = LocalHttpServer()
        try {
            server.handler = { _, output, _ ->
                val first = "id: 1\nevent: message.delta\ndata: {\"text\":\"Hi\"}\n\n"
                val second = "id: 2\nevent: run.completed\ndata: {\"status\":\"completed\"}\n\n"
                write(
                    output,
                    "HTTP/1.1 200 OK\r\n" +
                        "Content-Type: text/event-stream\r\n" +
                        "Transfer-Encoding: chunked\r\n" +
                        "\r\n",
                )
                writeChunk(output, first)
                writeChunk(output, second)
                write(output, "0\r\n\r\n")
            }
            val sessions = StreamingHttpSessions(StreamingHttpClient(maxChunkBytes = 12))
            val head = sessions.open(
                "events",
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/spaces/space-a/runs/run-9/events",
                    method = "GET",
                    headers = listOf(
                        "Accept" to "text/event-stream",
                        "Authorization" to "Bearer access-1",
                        "Last-Event-ID" to "0",
                    ),
                    body = null,
                ),
            )
            assertEquals(head.status, 200)
            assertEquals(head.headers.first { it.first.equals("Content-Type", ignoreCase = true) }.second, "text/event-stream")
            val body = readAll(sessions, "events")
            assertTrue(body.contains("event: message.delta"))
            assertTrue(body.contains("event: run.completed"))
            assertTrue(server.requests[0].contains("Last-Event-ID: 0"))
            assertTrue(server.requests[0].contains("Authorization: Bearer access-1"))
        } finally {
            server.close()
        }
    }

    @Test
    fun refusesARedirectedLiveCall() {
        val server = LocalHttpServer()
        try {
            server.handler = { _, output, _ ->
                write(
                    output,
                    "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:${server.port}/api/landed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                )
            }
            val sessions = StreamingHttpSessions()
            val head = sessions.open(
                "redirect",
                StreamingRequest(
                    url = "http://127.0.0.1:${server.port}/api/session",
                    method = "GET",
                    headers = emptyList(),
                    body = null,
                ),
            )
            assertEquals(head.status, 302)
            assertEquals(server.requests.size, 1)
            assertFalse(server.requests.any { it.contains("/api/landed") })
        } finally {
            server.close()
        }
    }

    private fun readAll(sessions: StreamingHttpSessions, id: String): String {
        val out = StringBuilder()
        while (true) {
            val chunk = sessions.read(id) ?: break
            out.append(String(chunk, StandardCharsets.UTF_8))
        }
        return out.toString()
    }

    private fun readBody(request: String, input: InputStream): String {
        val length = request.lineSequence()
            .firstOrNull { it.startsWith("Content-Length:", ignoreCase = true) }
            ?.substringAfter(':')
            ?.trim()
            ?.toIntOrNull()
            ?: 0
        if (length <= 0) return ""
        val bytes = ByteArray(length)
        var read = 0
        while (read < length) {
            val next = input.read(bytes, read, length - read)
            if (next == -1) break
            read += next
        }
        return String(bytes, 0, read, StandardCharsets.UTF_8)
    }

    private fun write(output: OutputStream, text: String) {
        output.write(text.toByteArray(StandardCharsets.ISO_8859_1))
        output.flush()
    }

    private fun writeChunk(output: OutputStream, text: String) {
        val bytes = text.toByteArray(StandardCharsets.UTF_8)
        write(output, Integer.toHexString(bytes.size) + "\r\n")
        output.write(bytes)
        write(output, "\r\n")
    }

    private class LocalHttpServer : AutoCloseable {
        private val socket = ServerSocket()
        val requests = CopyOnWriteArrayList<String>()
        val bodies = CopyOnWriteArrayList<String>()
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
            }, "drover-http-live-test").apply { isDaemon = true }.start()
        }

        private fun serve(accepted: Socket) {
            accepted.use { client ->
                try {
                    val input = client.getInputStream()
                    val request = readHeaders(input)
                    requests.add(request)
                    bodies.add("")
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
