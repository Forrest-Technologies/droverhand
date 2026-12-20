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
 * Promise bridge over [CallSocketSessions]. It never interprets API paths,
 * stores cookies, sends Origin, or echoes tokens or URLs into rejection messages.
 */
@ReactModule(name = DroverSocketModule.NAME)
class DroverSocketModule(
    reactContext: ReactApplicationContext,
) : ReactContextBaseJavaModule(reactContext) {
    private val executor = Executors.newCachedThreadPool()
    private val sessions = CallSocketSessions()

    override fun getName(): String = NAME

    override fun invalidate() {
        sessions.closeAll()
        executor.shutdownNow()
        super.invalidate()
    }

    @ReactMethod
    fun open(request: ReadableMap, promise: Promise) {
        val id = request.string("id")
        val url = request.string("url")
        if (id.isNullOrBlank() || url.isNullOrBlank()) {
            promise.reject("SOCKET_OPEN_FAILED", CallSocketClient.UNOPENABLE)
            return
        }
        val headers = mutableListOf<Pair<String, String>>()
        val headerMap = if (request.hasKey("headers") && !request.isNull("headers")) request.getMap("headers") else null
        if (headerMap != null) {
            val names = headerMap.keySetIterator()
            while (names.hasNextKey()) {
                val name = names.nextKey()
                val value = if (headerMap.isNull(name)) null else headerMap.getString(name)
                if (value != null) headers.add(name to value)
            }
        }
        executor.execute {
            try {
                sessions.open(id, CallSocketRequest(url = url, headers = headers))
                val map = Arguments.createMap()
                map.putString("id", id)
                promise.resolve(map)
            } catch (ex: CallSocketCancelled) {
                promise.reject("CANCELLED", safeMessage(ex, CallSocketClient.UNOPENABLE))
            } catch (ex: IllegalArgumentException) {
                promise.reject("SOCKET_OPEN_FAILED", safeMessage(ex, CallSocketClient.UNOPENABLE))
            } catch (ex: IOException) {
                promise.reject("SOCKET_OPEN_FAILED", safeMessage(ex, CallSocketClient.CONNECT_FAILED))
            } catch (_: Exception) {
                promise.reject("SOCKET_OPEN_FAILED", CallSocketClient.UNOPENABLE)
            }
        }
    }

    @ReactMethod
    fun send(request: ReadableMap, promise: Promise) {
        val id = request.string("id")
        val text = request.string("text")
        val dataBase64 = request.string("data")
        if (id.isNullOrBlank() || (text != null) == (dataBase64 != null)) {
            promise.reject("SOCKET_SEND_FAILED", CallSocketClient.SEND_FAILED)
            return
        }
        val binary = if (dataBase64 != null) {
            try {
                AndroidHttpBody.decode(null, dataBase64)
            } catch (_: IllegalArgumentException) {
                promise.reject("SOCKET_SEND_FAILED", CallSocketClient.SEND_FAILED)
                return
            }
        } else {
            null
        }
        executor.execute {
            try {
                sessions.send(id, text, binary)
                promise.resolve(null)
            } catch (ex: IllegalArgumentException) {
                promise.reject("SOCKET_SEND_FAILED", safeMessage(ex, CallSocketClient.SEND_FAILED))
            } catch (ex: IOException) {
                promise.reject("SOCKET_SEND_FAILED", safeMessage(ex, CallSocketClient.SEND_FAILED))
            } catch (_: Exception) {
                promise.reject("SOCKET_SEND_FAILED", CallSocketClient.SEND_FAILED)
            }
        }
    }

    @ReactMethod
    fun receive(id: String, promise: Promise) {
        executor.execute {
            try {
                val message = sessions.receive(id)
                val map = Arguments.createMap()
                if (message == null) {
                    map.putBoolean("done", true)
                } else {
                    map.putBoolean("done", false)
                    if (message.text != null) {
                        map.putString("text", message.text)
                    } else if (message.data != null) {
                        map.putString("data", Base64.encodeToString(message.data, Base64.NO_WRAP))
                    }
                }
                promise.resolve(map)
            } catch (ex: CallSocketCancelled) {
                promise.reject("CANCELLED", safeMessage(ex, CallSocketClient.READ_FAILED))
            } catch (ex: IOException) {
                promise.reject("SOCKET_READ_FAILED", safeMessage(ex, CallSocketClient.READ_FAILED))
            } catch (_: Exception) {
                promise.reject("SOCKET_READ_FAILED", CallSocketClient.READ_FAILED)
            }
        }
    }

    @ReactMethod
    fun close(id: String, promise: Promise) {
        executor.execute {
            sessions.close(id)
            promise.resolve(null)
        }
    }

    private fun ReadableMap.string(name: String): String? =
        if (hasKey(name) && !isNull(name)) getString(name) else null

    companion object {
        const val NAME = "DroverSocket"

        private fun safeMessage(error: Throwable, fallback: String): String {
            val message = error.message
            if (message == CallSocketClient.CANCELLED ||
                message == CallSocketClient.CONNECT_FAILED ||
                message == CallSocketClient.READ_FAILED ||
                message == CallSocketClient.SEND_FAILED ||
                message == CallSocketClient.UNOPENABLE
            ) {
                return message
            }
            return fallback
        }
    }
}
