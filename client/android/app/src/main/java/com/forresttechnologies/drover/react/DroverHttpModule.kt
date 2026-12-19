package com.forresttechnologies.drover.react

import android.util.Base64
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.module.annotations.ReactModule
import java.io.IOException
import java.util.concurrent.Executors

/**
 * Promise bridge over [StreamingHttpSessions]. It does not interpret API paths,
 * store cookies, or put header values into rejection messages.
 */
@ReactModule(name = DroverHttpModule.NAME)
class DroverHttpModule(
    reactContext: ReactApplicationContext,
) : ReactContextBaseJavaModule(reactContext) {
    private val executor = Executors.newCachedThreadPool()
    private val sessions = StreamingHttpSessions()

    override fun getName(): String = NAME

    override fun getConstants(): Map<String, Any> = mapOf("liveTransport" to BuildConfig.LIVE_TRANSPORT)

    override fun invalidate() {
        executor.shutdownNow()
        sessions.close()
        super.invalidate()
    }

    @ReactMethod
    fun open(request: ReadableMap, promise: Promise) {
        val id = request.string("id")
        val url = request.string("url")
        val method = request.string("method") ?: "GET"
        if (id.isNullOrBlank() || url.isNullOrBlank()) {
            promise.reject("HTTP_OPEN_FAILED", "The request could not be opened.")
            return
        }
        val headers = mutableListOf<Pair<String, String>>()
        val headerMap = request.getMap("headers")
        if (headerMap != null) {
            val names = headerMap.keySetIterator()
            while (names.hasNextKey()) {
                val name = names.nextKey()
                val value = if (headerMap.isNull(name)) null else headerMap.getString(name)
                if (value != null) headers.add(name to value)
            }
        }
        val text = if (request.hasKey("body") && !request.isNull("body")) request.getString("body") else null
        val binary = if (request.hasKey("bodyBase64") && !request.isNull("bodyBase64")) request.getString("bodyBase64") else null
        executor.execute {
            try {
                val body = AndroidHttpBody.decode(text, binary)
                val head = sessions.open(
                    id,
                    StreamingRequest(
                        url = url,
                        method = method,
                        headers = headers,
                        body = body,
                    ),
                )
                val map = Arguments.createMap()
                map.putString("id", id)
                map.putInt("status", head.status)
                val exposed = Arguments.createMap()
                val joined = linkedMapOf<String, String>()
                for ((name, value) in head.headers) {
                    val previous = joined[name]
                    joined[name] = if (previous == null) value else "$previous, $value"
                }
                for ((name, value) in joined) exposed.putString(name, value)
                map.putMap("headers", exposed)
                val cookies = Arguments.createArray()
                for (cookie in head.setCookies) cookies.pushString(cookie)
                map.putArray("setCookies", cookies)
                promise.resolve(map)
            } catch (ex: StreamingCancelled) {
                promise.reject("CANCELLED", safeMessage(ex))
            } catch (ex: IllegalArgumentException) {
                promise.reject("HTTP_OPEN_FAILED", bodyMessage(ex))
            } catch (ex: IOException) {
                promise.reject("HTTP_OPEN_FAILED", safeMessage(ex))
            } catch (_: Exception) {
                promise.reject("HTTP_OPEN_FAILED", "The request could not be opened.")
            }
        }
    }

    @ReactMethod
    fun read(id: String, promise: Promise) {
        executor.execute {
            try {
                val bytes = sessions.read(id)
                val map = Arguments.createMap()
                if (bytes == null) {
                    map.putBoolean("done", true)
                } else {
                    map.putBoolean("done", false)
                    map.putString("chunk", Base64.encodeToString(bytes, Base64.NO_WRAP))
                }
                promise.resolve(map)
            } catch (ex: StreamingCancelled) {
                promise.reject("CANCELLED", safeMessage(ex))
            } catch (_: Exception) {
                promise.reject("HTTP_READ_FAILED", "The response could not be read.")
            }
        }
    }

    @ReactMethod
    fun cancel(id: String, promise: Promise) {
        executor.execute {
            sessions.cancel(id)
            promise.resolve(null)
        }
    }

    private fun ReadableMap.string(name: String): String? =
        if (hasKey(name) && !isNull(name)) getString(name) else null

    companion object {
        const val NAME = "DroverHttp"

        private fun safeMessage(error: IOException): String {
            val message = error.message
            if (message == "The request was cancelled." ||
                message == "Couldn’t connect." ||
                message == "The response could not be read."
            ) {
                return message
            }
            return "Couldn’t connect."
        }

        private fun bodyMessage(error: IllegalArgumentException): String {
            val message = error.message
            if (message == AndroidHttpBody.OVERSIZE || message == AndroidHttpBody.UNOPENABLE) {
                return message
            }
            return AndroidHttpBody.UNOPENABLE
        }
    }
}
