package com.forresttechnologies.drover.react

import java.io.IOException
import java.nio.charset.StandardCharsets
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import okhttp3.CookieJar
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString

/**
 * Authenticated device WebSocket for a live call on Android.
 * Cookies are never stored or replayed, redirects are disabled, Origin is never sent,
 * and inbound frames larger than 1 MB disconnect the call.
 */
class CallSocketCancelled : IOException(CallSocketClient.CANCELLED)

data class CallSocketRequest(
    val url: String,
    val headers: List<Pair<String, String>>,
)

data class CallSocketMessage(
    val text: String? = null,
    val data: ByteArray? = null,
)

class CallSocketClient(
    private val client: OkHttpClient = createClient(),
    private val maxInboundFrameBytes: Int = MAX_INBOUND_FRAME_BYTES,
    private val maxOutboundBinaryBytes: Int = MAX_OUTBOUND_BINARY_BYTES,
) {
    fun open(request: CallSocketRequest): CallSocketConnection {
        val rawUrl = request.url.trim()
        val httpEquivalent = when {
            rawUrl.startsWith("wss://", ignoreCase = true) -> "https://" + rawUrl.substring(6)
            rawUrl.startsWith("ws://", ignoreCase = true) -> "http://" + rawUrl.substring(5)
            else -> throw IllegalArgumentException(UNOPENABLE)
        }
        val parsed = try {
            httpEquivalent.toHttpUrl()
        } catch (_: IllegalArgumentException) {
            throw IllegalArgumentException(UNOPENABLE)
        }
        if (parsed.username.isNotEmpty() || parsed.password.isNotEmpty()) {
            throw IllegalArgumentException(UNOPENABLE)
        }

        val builder = Request.Builder().url(rawUrl)
        for ((name, value) in request.headers) {
            if (name.equals("Origin", ignoreCase = true)) {
                throw IllegalArgumentException(UNOPENABLE)
            }
            try {
                builder.addHeader(name, value)
            } catch (_: IllegalArgumentException) {
                throw IllegalArgumentException(UNOPENABLE)
            }
        }
        val built = try {
            builder.build()
        } catch (_: IllegalArgumentException) {
            throw IllegalArgumentException(UNOPENABLE)
        }
        return CallSocketConnection(
            client = client,
            request = built,
            maxInboundFrameBytes = maxInboundFrameBytes,
            maxOutboundBinaryBytes = maxOutboundBinaryBytes,
        )
    }

    companion object {
        const val MAX_OUTBOUND_BINARY_BYTES = 256 * 1024
        const val MAX_INBOUND_FRAME_BYTES = 1024 * 1024
        const val UNOPENABLE = "The socket could not be opened."
        const val CONNECT_FAILED = "Couldn’t connect."
        const val READ_FAILED = "The socket could not be read."
        const val SEND_FAILED = "The socket could not be sent."
        const val CANCELLED = "The socket was cancelled."

        fun createClient(): OkHttpClient = OkHttpClient.Builder()
            .cookieJar(CookieJar.NO_COOKIES)
            .followRedirects(false)
            .followSslRedirects(false)
            .retryOnConnectionFailure(false)
            .connectTimeout(30, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.SECONDS)
            .writeTimeout(0, TimeUnit.SECONDS)
            .callTimeout(0, TimeUnit.SECONDS)
            .build()
    }
}

class CallSocketConnection(
    private val client: OkHttpClient,
    private val request: Request,
    private val maxInboundFrameBytes: Int = CallSocketClient.MAX_INBOUND_FRAME_BYTES,
    private val maxOutboundBinaryBytes: Int = CallSocketClient.MAX_OUTBOUND_BINARY_BYTES,
    private val maxQueuedFrames: Int = MAX_QUEUED_FRAMES,
) {
    private sealed interface InboundItem {
        data class Text(val text: String) : InboundItem
        data class Binary(val data: ByteArray) : InboundItem
        data object Done : InboundItem
        data class Failure(val error: IOException) : InboundItem
    }

    private val openLatch = CountDownLatch(1)
    private val closed = AtomicBoolean(false)
    private val terminalEnqueued = AtomicBoolean(false)
    private val inbox = LinkedBlockingQueue<InboundItem>(maxQueuedFrames + 1)

    @Volatile
    private var webSocket: WebSocket? = null

    @Volatile
    private var opened = false

    @Volatile
    private var openError: IOException? = null

    @Volatile
    private var streamEnded = false

    private val listener = object : WebSocketListener() {
        override fun onOpen(webSocket: WebSocket, response: Response) {
            if (closed.get()) {
                webSocket.cancel()
                openError = CallSocketCancelled()
                openLatch.countDown()
                return
            }
            opened = true
            openLatch.countDown()
        }

        override fun onMessage(webSocket: WebSocket, text: String) {
            if (closed.get()) return
            val byteLength = text.toByteArray(StandardCharsets.UTF_8).size
            if (byteLength > maxInboundFrameBytes) {
                disconnectOversizeOrOverflow(webSocket)
                return
            }
            if (!offerData(InboundItem.Text(text))) {
                disconnectOversizeOrOverflow(webSocket)
            }
        }

        override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
            if (closed.get()) return
            if (bytes.size > maxInboundFrameBytes) {
                disconnectOversizeOrOverflow(webSocket)
                return
            }
            if (!offerData(InboundItem.Binary(bytes.toByteArray()))) {
                disconnectOversizeOrOverflow(webSocket)
            }
        }

        override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
            try {
                webSocket.close(NORMAL_CLOSURE_CODE, null)
            } catch (_: Exception) {
                // Closing already in progress.
            }
            enqueueTerminal(InboundItem.Done)
        }

        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
            enqueueTerminal(InboundItem.Done)
        }

        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
            val wasCancelled = closed.get()
            if (!opened) {
                openError = if (wasCancelled) CallSocketCancelled() else IOException(CallSocketClient.CONNECT_FAILED)
                openLatch.countDown()
                enqueueTerminal(InboundItem.Done)
                return
            }
            if (wasCancelled) {
                enqueueTerminal(InboundItem.Done)
            } else {
                enqueueTerminal(InboundItem.Failure(IOException(CallSocketClient.READ_FAILED)))
            }
        }
    }

    fun awaitOpen() {
        if (closed.get()) throw CallSocketCancelled()
        val socket = client.newWebSocket(request, listener)
        webSocket = socket
        if (closed.get()) {
            socket.cancel()
            throw CallSocketCancelled()
        }
        try {
            openLatch.await()
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            close()
            throw CallSocketCancelled()
        }
        val error = openError
        if (error != null) throw error
        if (closed.get() || !opened) throw CallSocketCancelled()
    }

    fun send(text: String?, data: ByteArray?) {
        val hasText = text != null
        val hasData = data != null
        if (hasText == hasData) throw IllegalArgumentException(CallSocketClient.SEND_FAILED)
        if (data != null && data.size > maxOutboundBinaryBytes) {
            throw IllegalArgumentException(CallSocketClient.SEND_FAILED)
        }
        val socket = webSocket
        if (closed.get() || !opened || socket == null) {
            throw IOException(CallSocketClient.SEND_FAILED)
        }
        val accepted = if (text != null) {
            socket.send(text)
        } else {
            socket.send(ByteString.of(*data!!))
        }
        if (!accepted) {
            throw IOException(CallSocketClient.SEND_FAILED)
        }
    }

    fun receive(): CallSocketMessage? {
        if (streamEnded) return null
        val item = try {
            inbox.take()
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            streamEnded = true
            throw CallSocketCancelled()
        }
        return when (item) {
            is InboundItem.Text -> CallSocketMessage(text = item.text)
            is InboundItem.Binary -> CallSocketMessage(data = item.data)
            is InboundItem.Done -> {
                streamEnded = true
                null
            }
            is InboundItem.Failure -> {
                streamEnded = true
                throw item.error
            }
        }
    }

    fun close() {
        if (!closed.compareAndSet(false, true)) return
        if (!opened) {
            openError = openError ?: CallSocketCancelled()
            openLatch.countDown()
        }
        val socket = webSocket
        if (socket != null) {
            try {
                if (opened) socket.close(NORMAL_CLOSURE_CODE, null) else socket.cancel()
            } catch (_: Exception) {
                // The caller already asked to stop.
            }
        }
        enqueueTerminal(InboundItem.Done)
    }

    private fun offerData(item: InboundItem): Boolean {
        if (inbox.size >= maxQueuedFrames) return false
        return inbox.offer(item)
    }

    private fun disconnectOversizeOrOverflow(socket: WebSocket) {
        closed.set(true)
        try {
            socket.cancel()
        } catch (_: Exception) {
            // Disconnect already triggered.
        }
        enqueueTerminal(InboundItem.Done)
    }

    private fun enqueueTerminal(item: InboundItem) {
        if (!terminalEnqueued.compareAndSet(false, true)) return
        while (!inbox.offer(item)) {
            inbox.poll()
        }
    }

    companion object {
        private const val NORMAL_CLOSURE_CODE = 1000
        private const val MAX_QUEUED_FRAMES = 256
    }
}

/**
 * Tracks in-flight and open call sockets so a close before open finishes still cancels the upgrade.
 */
class CallSocketSessions(
    private val client: CallSocketClient = CallSocketClient(),
) {
    private val connections = ConcurrentHashMap<String, CallSocketConnection>()
    private val cancelled = ConcurrentHashMap.newKeySet<String>()

    fun open(id: String, request: CallSocketRequest) {
        if (id.isBlank()) throw IllegalArgumentException(CallSocketClient.UNOPENABLE)
        if (cancelled.remove(id)) throw CallSocketCancelled()
        val connection = client.open(request)
        if (cancelled.remove(id)) {
            connection.close()
            throw CallSocketCancelled()
        }
        val raced = connections.putIfAbsent(id, connection)
        if (raced != null) {
            connection.close()
            throw IllegalStateException(CallSocketClient.UNOPENABLE)
        }
        if (cancelled.remove(id)) {
            connections.remove(id, connection)
            connection.close()
            throw CallSocketCancelled()
        }
        try {
            connection.awaitOpen()
        } catch (ex: IOException) {
            connections.remove(id, connection)
            connection.close()
            throw ex
        }
    }

    fun send(id: String, text: String?, data: ByteArray?) {
        val connection = connections[id] ?: throw IOException(CallSocketClient.SEND_FAILED)
        connection.send(text, data)
    }

    fun receive(id: String): CallSocketMessage? {
        val connection = connections[id] ?: return null
        return try {
            val message = connection.receive()
            if (message == null) connections.remove(id, connection)
            message
        } catch (ex: IOException) {
            connections.remove(id, connection)
            throw ex
        }
    }

    fun close(id: String) {
        val connection = connections.remove(id)
        if (connection != null) {
            connection.close()
            return
        }
        cancelled.add(id)
    }

    fun closeAll() {
        val active = connections.values.toList()
        connections.clear()
        for (connection in active) connection.close()
    }
}
