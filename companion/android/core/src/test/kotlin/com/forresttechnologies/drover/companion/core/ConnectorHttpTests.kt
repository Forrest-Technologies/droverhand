package com.forresttechnologies.drover.companion.core

import com.sun.net.httpserver.HttpServer
import org.testng.Assert.assertEquals
import org.testng.annotations.Test
import java.net.InetAddress
import java.net.InetSocketAddress
import java.util.concurrent.ConcurrentHashMap

class ConnectorHttpTests {
    @Test
    fun requestsToOneServerShareAConnection() {
        val callers = ConcurrentHashMap.newKeySet<Int>()
        val server = HttpServer.create(InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0)
        server.createContext("/") { exchange ->
            callers += exchange.remoteAddress.port
            exchange.requestBody.readBytes()
            val answer = "{}".toByteArray()
            exchange.sendResponseHeaders(if (exchange.requestURI.path == "/no") 409 else 200, answer.size.toLong())
            exchange.responseBody.use { it.write(answer) }
        }
        server.start()
        try {
            val origin = "http://127.0.0.1:${server.address.port}"
            for (path in listOf("/a", "/no", "/b")) {
                assertEquals(ConnectorHttp.request("POST", "$origin$path", "{}").body, "{}")
            }
        } finally {
            server.stop(0)
        }
        assertEquals(callers.size, 1)
    }
}
