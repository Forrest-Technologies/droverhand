package com.forresttechnologies.drover.companion.core

import java.io.DataInputStream
import java.io.IOException
import java.io.OutputStream
import java.net.URI
import java.nio.ByteBuffer
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.Serializable
import org.java_websocket.client.WebSocketClient
import org.java_websocket.drafts.Draft_6455
import org.java_websocket.handshake.ServerHandshake

@Serializable
class CellularOffer(
    val requestId: String,
    val connectorId: String,
    val spaceId: String,
    val connectionId: String,
    val model: String,
    val voice: String,
    val destination: String,
    val verifiedBuild: String,
    val expiresAt: String,
    // The original Python v1 poll returned only bot offers and omitted this discriminator.
    val fromBot: Boolean = true,
) {
    fun remainingMillis(connector: String, build: String, now: Instant): Long {
        require(fromBot && connectorId == connector && verifiedBuild == build && build.isNotBlank())
        require(UUID.fromString(requestId).let { it.toString() == requestId && it != UUID(0, 0) })
        require(destination.matches(Regex("[+][1-9][0-9]{7,14}")))
        require(!destination.startsWith("+1900") && !destination.startsWith("+1976"))
        return (Instant.parse(expiresAt).toEpochMilli() - now.toEpochMilli()).also {
            require(it in 1..600_000)
        }
    }
}

@Serializable
class CellularPoll(
    val build: String,
    val session: String,
    val askBeforeContinuing: Boolean,
    val announceAsAi: Boolean,
    val wait: Boolean = true,
)

private const val PCM_BYTES = 960 // 20 ms, mono signed PCM16 at 24 kHz

/** The private phone pipe prefixes PCM with zero. WebSocket message boundaries replace that byte. */
internal suspend fun carryCellular(
    input: DataInputStream,
    output: OutputStream,
    server: Channel<ByteArray>,
    beforeDial: suspend () -> Boolean,
    send: suspend (ByteArray) -> Unit,
    shutdown: () -> Unit,
) = coroutineScope {
    try {
        withTimeout(15_000) {
            check(server.receive().contentEquals(byteArrayOf(2)) && beforeDial())
            output.write(2)
        }
        val answer = async(Dispatchers.IO) { input.readUnsignedByte() }
        withTimeout(60_000) {
            select<Unit> {
                server.onReceive { throw IOException("Unexpected media before answer") }
                answer.onAwait { check(it == 3) }
            }
        }
        withTimeout(12_000) {
            send(byteArrayOf(3))
            check(server.receive().contentEquals(byteArrayOf(4)))
            output.write(4)
        }
        val phone = async(Dispatchers.IO) {
            while (true) {
                when (input.readUnsignedByte()) {
                    0 -> send(ByteArray(PCM_BYTES).also(input::readFully))
                    5 -> break
                    else -> throw IOException("Invalid phone media record")
                }
            }
        }
        val playback = async(Dispatchers.IO) {
            while (true) {
                val frame = server.receive()
                when {
                    frame.size == PCM_BYTES -> {
                        output.write(0)
                        output.write(frame)
                    }
                    frame.contentEquals(byteArrayOf(1)) -> output.write(1)
                    frame.contentEquals(byteArrayOf(6)) -> {
                        output.write(6)
                        withTimeout(5_000) { phone.await() }
                        break
                    }
                    else -> throw IOException("Invalid server media record")
                }
            }
        }
        try {
            select<Unit> {
                phone.onAwait {}
                playback.onAwait {}
            }
        } finally {
            playback.cancel()
        }
    } finally {
        // Unblock native reads and writes before coroutineScope waits for the two children.
        shutdown()
    }
}

internal class CellularSocket(
    uri: URI,
    headers: Map<String, String>,
) : WebSocketClient(uri, Draft_6455(emptyList(), PCM_BYTES), headers, 10_000) {
    private val opened = CompletableDeferred<Unit>()
    private val frames = Channel<ByteArray>(50)
    private val closed = CompletableDeferred<Unit>()

    init {
        connectionLostTimeout = 4
        isTcpNoDelay = true
    }

    override fun onOpen(handshake: ServerHandshake) { opened.complete(Unit) }
    override fun onMessage(text: String) = fail()
    override fun onMessage(data: ByteBuffer) {
        if ((data.remaining() != 1 && data.remaining() != PCM_BYTES) ||
            !frames.trySend(ByteArray(data.remaining()).also { data.get(it) }).isSuccess
        ) fail()
    }

    override fun onClose(code: Int, reason: String, remote: Boolean) {
        closed.complete(Unit)
        fail()
    }

    override fun onError(error: Exception) = fail()

    private fun fail() {
        val error = IOException("Cellular socket closed")
        opened.completeExceptionally(error)
        frames.cancel()
    }

    suspend fun runCall(
        json: String,
        input: DataInputStream,
        output: OutputStream,
        beforeDial: suspend () -> Boolean,
        shutdown: () -> Unit,
    ) {
        try {
            withTimeout(12_000) {
                connect()
                opened.await()
                send(json)
            }
            carryCellular(input, output, frames, beforeDial, { frame ->
                // The library's writer queue is unbounded. Keep at most one pending audio frame.
                withTimeout(2_000) {
                    while (hasBufferedData()) delay(2)
                    send(frame)
                }
            }, shutdown)
            close(1000)
            withTimeout(2_000) { closed.await() }
        } finally {
            if (!isClosed) closeConnection(1006, "")
        }
    }
}
