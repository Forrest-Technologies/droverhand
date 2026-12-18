package com.forresttechnologies.drover.react

import java.io.IOException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import okhttp3.CookieJar
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okio.Buffer
import okio.BufferedSource

/**
 * Streaming HTTP for the Android host. Cookies are not stored or replayed.
 * Redirects are left for the caller. Callers read the body in bounded chunks
 * and can cancel a blocked read.
 */
class StreamingCancelled : IOException("The request was cancelled.")

data class StreamingRequest(
    val url: String,
    val method: String,
    val headers: List<Pair<String, String>>,
    val body: ByteArray?,
)

data class StreamingHead(
    val status: Int,
    val headers: List<Pair<String, String>>,
    val setCookies: List<String>,
)

class StreamingHttpClient(
    private val client: OkHttpClient = createClient(),
    private val maxChunkBytes: Int = DEFAULT_CHUNK_BYTES,
) {
    fun open(request: StreamingRequest): StreamingExchange {
        val url = try {
            request.url.toHttpUrl()
        } catch (_: IllegalArgumentException) {
            throw IllegalArgumentException(UNOPENABLE)
        }
        if (url.scheme != "https" && url.scheme != "http") throw IllegalArgumentException(UNOPENABLE)
        if (url.username.isNotEmpty() || url.password.isNotEmpty()) throw IllegalArgumentException(UNOPENABLE)
        val method = request.method.trim().uppercase()
        if (method.isEmpty() || method.any { !it.isLetter() }) throw IllegalArgumentException(UNOPENABLE)

        val builder = Request.Builder().url(url)
        for ((name, value) in request.headers) {
            try {
                builder.addHeader(name, value)
            } catch (_: IllegalArgumentException) {
                throw IllegalArgumentException(UNOPENABLE)
            }
        }
        val needsBody = method == "POST" || method == "PUT" || method == "PATCH"
        val requestBody = when {
            method == "GET" || method == "HEAD" -> null
            request.body != null -> request.body.toRequestBody(null)
            needsBody -> ByteArray(0).toRequestBody(null)
            else -> null
        }
        val call = try {
            client.newCall(builder.method(method, requestBody).build())
        } catch (_: IllegalArgumentException) {
            throw IllegalArgumentException(UNOPENABLE)
        }
        return StreamingExchange(call, maxChunkBytes)
    }

    companion object {
        const val DEFAULT_CHUNK_BYTES = 16 * 1024
        private const val UNOPENABLE = "The request could not be opened."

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

class StreamingExchange(
    private val call: okhttp3.Call,
    private val maxChunkBytes: Int,
) {
    private val lock = Any()
    private var response: Response? = null
    private var source: BufferedSource? = null
    private var finished = false

    fun awaitHead(): StreamingHead {
        if (call.isCanceled()) throw StreamingCancelled()
        val opened = try {
            call.execute()
        } catch (_: IOException) {
            if (call.isCanceled()) throw StreamingCancelled()
            throw IOException(CONNECT_FAILED)
        }
        val setCookies = opened.headers.values("Set-Cookie")
        val headers = mutableListOf<Pair<String, String>>()
        for ((name, value) in opened.headers) {
            if (!name.equals("Set-Cookie", ignoreCase = true)) headers.add(name to value)
        }
        synchronized(lock) {
            if (finished || call.isCanceled()) {
                opened.close()
                throw StreamingCancelled()
            }
            val length = opened.body?.contentLength() ?: 0L
            if (length == 0L) {
                finished = true
                opened.close()
            } else {
                response = opened
                source = opened.body?.source()
            }
        }
        return StreamingHead(status = opened.code, headers = headers, setCookies = setCookies)
    }

    fun read(): ByteArray? {
        val current = synchronized(lock) {
            if (call.isCanceled()) throw StreamingCancelled()
            if (finished) return null
            source
        } ?: return null
        val buffer = Buffer()
        val count = try {
            current.read(buffer, maxChunkBytes.toLong())
        } catch (_: IOException) {
            if (call.isCanceled()) throw StreamingCancelled()
            throw IOException(READ_FAILED)
        }
        if (count == -1L) {
            finishClean()
            return null
        }
        return buffer.readByteArray()
    }

    fun isComplete(): Boolean = synchronized(lock) { finished && source == null }

    fun cancel() {
        call.cancel()
        synchronized(lock) {
            finished = true
            val opened = response
            response = null
            source = null
            try {
                opened?.close()
            } catch (_: Exception) {
                // The caller already asked to stop.
            }
        }
    }

    private fun finishClean() {
        synchronized(lock) {
            if (finished) return
            finished = true
            val opened = response
            response = null
            source = null
            try {
                opened?.close()
            } catch (_: Exception) {
                // The body is already exhausted.
            }
        }
    }

    companion object {
        private const val CONNECT_FAILED = "Couldn’t connect."
        private const val READ_FAILED = "The response could not be read."
    }
}

/**
 * Tracks in-flight exchanges so a cancel that arrives before headers still stops the call.
 */
class StreamingHttpSessions(
    private val client: StreamingHttpClient = StreamingHttpClient(),
) {
    private val exchanges = ConcurrentHashMap<String, StreamingExchange>()
    private val cancelled = ConcurrentHashMap.newKeySet<String>()

    fun open(id: String, request: StreamingRequest): StreamingHead {
        if (id.isBlank()) throw IllegalArgumentException("The request could not be opened.")
        if (cancelled.remove(id)) throw StreamingCancelled()
        val exchange = client.open(request)
        if (cancelled.remove(id)) {
            exchange.cancel()
            throw StreamingCancelled()
        }
        val raced = exchanges.putIfAbsent(id, exchange)
        if (raced != null) {
            exchange.cancel()
            throw IllegalStateException("The request could not be opened.")
        }
        if (cancelled.remove(id)) {
            exchanges.remove(id, exchange)
            exchange.cancel()
            throw StreamingCancelled()
        }
        return try {
            val head = exchange.awaitHead()
            if (exchange.isComplete()) exchanges.remove(id, exchange)
            head
        } catch (ex: StreamingCancelled) {
            exchanges.remove(id, exchange)
            throw ex
        } catch (ex: IOException) {
            exchanges.remove(id, exchange)
            exchange.cancel()
            throw ex
        }
    }

    fun read(id: String): ByteArray? {
        val exchange = exchanges[id] ?: throw IOException("The response could not be read.")
        return try {
            val bytes = exchange.read()
            if (bytes == null) exchanges.remove(id, exchange)
            bytes
        } catch (ex: StreamingCancelled) {
            exchanges.remove(id, exchange)
            throw ex
        }
    }

    fun cancel(id: String) {
        val exchange = exchanges.remove(id)
        if (exchange != null) {
            exchange.cancel()
            return
        }
        cancelled.add(id)
    }

    fun close() {
        val open = exchanges.values.toList()
        exchanges.clear()
        for (exchange in open) exchange.cancel()
    }
}
