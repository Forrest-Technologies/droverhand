package com.forresttechnologies.drover.react

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Rect
import android.view.View
import android.widget.EditText
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.ReadableMap
import com.facebook.react.bridge.UiThreadUtil
import com.facebook.react.bridge.WritableMap
import com.facebook.react.module.annotations.ReactModule
import com.facebook.react.modules.core.DeviceEventManagerModule
import com.facebook.react.uimanager.UIManagerHelper
import java.lang.ref.WeakReference
import java.util.WeakHashMap
import java.util.concurrent.Executors

@ReactModule(name = DroverModule.NAME)
class DroverModule(
    private val reactContext: ReactApplicationContext,
    private val secureStorage: SecureStorageStore,
    private val heldFiles: AndroidHeldFiles,
) : ReactContextBaseJavaModule(reactContext) {

    private val shares = AndroidShares(reactContext, heldFiles)
    private val ioExecutor = Executors.newSingleThreadExecutor()

    init {
        activeInstance = WeakReference(this)
    }

    override fun getName(): String = NAME

    override fun invalidate() {
        if (activeInstance.get() === this) {
            activeInstance = WeakReference(null)
        }
        shares.close()
        ioExecutor.shutdownNow()
        super.invalidate()
    }

    @ReactMethod
    fun setPrivateInputVisible(visible: Boolean) {
        UiThreadUtil.runOnUiThread {
            (reactContext.currentActivity as? MainActivity)?.setPrivateInputVisible(visible)
        }
    }

    @ReactMethod
    fun appBuild(promise: Promise) {
        promise.resolve(Arguments.createMap().apply {
            putString("version", BuildConfig.VERSION_NAME)
            putString("build", BuildConfig.VERSION_CODE.toString())
        })
    }

    @ReactMethod
    fun thirdPartyNotices(promise: Promise) {
        ioExecutor.execute {
            try {
                val notices = reactContext.assets.open("THIRD-PARTY-NOTICES.txt").bufferedReader().use { it.readText() }
                promise.resolve(notices)
            } catch (ex: java.io.IOException) {
                promise.reject("NOTICES_UNAVAILABLE", "Couldn’t read the bundled notices.", ex)
            }
        }
    }

    @ReactMethod
    fun copyText(text: String, promise: Promise) {
        UiThreadUtil.runOnUiThread {
            try {
                val manager = reactContext.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                if (manager == null) {
                    promise.reject("CLIPBOARD_UNAVAILABLE", "Clipboard service is unavailable.")
                    return@runOnUiThread
                }
                manager.setPrimaryClip(ClipData.newPlainText("DroverHand", text))
                promise.resolve(null)
            } catch (ex: Exception) {
                promise.reject("CLIPBOARD_FAILED", "Couldn’t copy text.", ex)
            }
        }
    }

    @ReactMethod
    fun revealComposerCaret() {
        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity ?: return@runOnUiThread
            val focused = activity.currentFocus as? EditText ?: return@runOnUiThread
            val layout = focused.layout ?: return@runOnUiThread
            val selection = focused.selectionStart.coerceAtLeast(0)
            val line = layout.getLineForOffset(selection.coerceAtMost(focused.text?.length ?: 0))
            val top = layout.getLineTop(line)
            val bottom = layout.getLineBottom(line)
            val rect = Rect(0, top, focused.width.coerceAtLeast(1), bottom)
            focused.requestRectangleOnScreen(rect, false)
        }
    }

    @ReactMethod
    fun setSystemBarStyle(light: Boolean) {
        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity as? MainActivity ?: return@runOnUiThread
            activity.updateSystemBarContrast(light)
        }
    }

    @ReactMethod
    fun setBackHandlingEnabled(enabled: Boolean) {
        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity as? MainActivity ?: return@runOnUiThread
            activity.updateBackHandlingEnabled(enabled)
        }
    }

    @ReactMethod
    fun secureStatus(promise: Promise) {
        ioExecutor.execute {
            val status = secureStorage.status()
            val map = Arguments.createMap().apply {
                putBoolean("available", status.available)
                putBoolean("sessionOnly", status.sessionOnly)
            }
            promise.resolve(map)
        }
    }

    @ReactMethod
    fun secureGet(key: String, promise: Promise) {
        ioExecutor.execute {
            try {
                promise.resolve(secureStorage.get(key))
            } catch (ex: Exception) {
                promise.reject("SECURE_GET_FAILED", "Couldn’t read secure storage.", ex)
            }
        }
    }

    @ReactMethod
    fun secureSet(key: String, value: String, promise: Promise) {
        ioExecutor.execute {
            try {
                secureStorage.set(key, value)
                promise.resolve(null)
            } catch (ex: Exception) {
                promise.reject("SECURE_SET_FAILED", "Couldn’t update secure storage.", ex)
            }
        }
    }

    @ReactMethod
    fun secureRemove(key: String, promise: Promise) {
        ioExecutor.execute {
            try {
                secureStorage.remove(key)
                promise.resolve(null)
            } catch (ex: Exception) {
                promise.reject("SECURE_REMOVE_FAILED", "Couldn’t clear secure storage entry.", ex)
            }
        }
    }

    @ReactMethod
    fun secureClearPrefix(prefix: String, promise: Promise) {
        ioExecutor.execute {
            try {
                secureStorage.clearPrefix(prefix)
                promise.resolve(null)
            } catch (ex: Exception) {
                promise.reject("SECURE_CLEAR_FAILED", "Couldn’t clear scoped secure storage.", ex)
            }
        }
    }

    @ReactMethod
    fun pickFile(options: ReadableMap, promise: Promise) {
        val mimeTypes = mutableListOf<String>()
        if (options.hasKey("mimeTypes")) {
            val array = options.getArray("mimeTypes")
            if (array != null) {
                for (i in 0 until array.size()) {
                    val value = array.getString(i)
                    if (!value.isNullOrBlank()) mimeTypes.add(value)
                }
            }
        }
        if (mimeTypes.isEmpty()) mimeTypes.add("*/*")
        val maxBytes = if (options.hasKey("maxBytes")) {
            options.getDouble("maxBytes").toLong().coerceAtLeast(1L)
        } else {
            AndroidFileStaging.DEFAULT_MAX_UPLOAD_BYTES
        }
        val purpose = if (options.hasKey("purpose")) {
            options.getString("purpose") ?: "attachment"
        } else {
            "attachment"
        }

        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity as? MainActivity
            if (activity == null) {
                promise.reject("ACTIVITY_UNAVAILABLE", "No active Android window for file selection.")
                return@runOnUiThread
            }
            activity.launchDocumentPicker(mimeTypes.toTypedArray(), maxBytes, purpose, promise)
        }
    }

    @ReactMethod
    fun readFile(localId: String, offset: Double, length: Double, promise: Promise) {
        ioExecutor.execute {
            try {
                val bytes = heldFiles.read(localId, offset.toInt(), length.toInt())
                promise.resolve(android.util.Base64.encodeToString(bytes, android.util.Base64.NO_WRAP))
            } catch (ex: IllegalStateException) {
                promise.reject("FILE_GONE", AndroidHeldFiles.GONE, ex)
            } catch (ex: Exception) {
                promise.reject("FILE_UNREADABLE", AndroidHeldFiles.UNREADABLE, ex)
            }
        }
    }

    @ReactMethod
    fun releaseFile(localId: String, promise: Promise) {
        ioExecutor.execute {
            try {
                heldFiles.release(localId)
                promise.resolve(null)
            } catch (ex: Exception) {
                promise.reject("FILE_UNREADABLE", AndroidHeldFiles.UNREADABLE, ex)
            }
        }
    }

    @ReactMethod
    fun saveFile(name: String, bytesBase64: String, promise: Promise) {
        ioExecutor.execute {
            try {
                val bytes = AndroidHttpBody.decode(null, bytesBase64)
                    ?: throw IllegalArgumentException(AndroidHeldFiles.UNSAVED)
                heldFiles.save(name, bytes)
                promise.resolve(null)
            } catch (ex: Exception) {
                promise.reject("FILE_UNSAVED", AndroidHeldFiles.UNSAVED, ex)
            }
        }
    }

    @ReactMethod
    fun getWindowMetrics(promise: Promise) {
        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity as? MainActivity
            val snapshot = activity?.currentWindowMetrics()
            if (snapshot == null) {
                promise.resolve(null)
            } else {
                promise.resolve(snapshot.toWritableMap())
            }
        }
    }

    @ReactMethod
    fun addListener(@Suppress("UNUSED_PARAMETER") eventName: String) {
        // Required by NativeEventEmitter contract.
    }

    @ReactMethod
    fun removeListeners(@Suppress("UNUSED_PARAMETER") count: Int) {
        // Required by NativeEventEmitter contract.
    }

    @ReactMethod
    fun takeShare(accept: Boolean, promise: Promise) = shares.take(accept, promise)

    @ReactMethod
    fun cancelShareRead() = shares.cancelRead()

    @ReactMethod
    fun resetShares() = shares.reset()

    @ReactMethod
    fun writeShare(name: String?, chunk: String, promise: Promise) = shares.write(name, chunk, promise)

    @ReactMethod
    fun showShare(type: String, promise: Promise) = shares.show(type, promise)

    @ReactMethod
    fun cancelShare() = shares.cancel()

    fun emitShare() = emitEvent("droverShare", null)

    @Volatile
    var composerListOpen = false
        private set

    @ReactMethod
    fun setComposerList(open: Boolean) {
        composerListOpen = open
    }

    private val watchedFields = WeakHashMap<EditText, Boolean>()

    @ReactMethod
    fun watchReferenceInput(tag: Int) {
        UiThreadUtil.runOnUiThread {
            val manager = UIManagerHelper.getUIManagerForReactTag(reactContext, tag)
            val field = manager?.resolveView(tag) as? EditText ?: return@runOnUiThread
            if (watchedFields.put(field, true) != null) return@runOnUiThread
            field.addTextChangedListener(ReferenceWatcher { start, end ->
                emitEvent("referenceReplaced", Arguments.createMap().apply {
                    putInt("target", field.id)
                    putInt("start", start)
                    putInt("end", end)
                })
            })
        }
    }

    fun emitComposerChoice(key: String) = emitEvent("composerChoice", key)

    fun emitComposerReturn(text: String) {
        emitEvent("composerReturn", text)
    }

    fun emitHardwareKey(key: String) {
        emitEvent("droverHardwareKey", key)
    }

    fun emitWindowMetrics(snapshot: WindowMetricsSnapshot) {
        emitEvent("droverWindowMetricsChanged", snapshot.toWritableMap())
    }

    private fun emitEvent(name: String, payload: Any?) {
        if (!reactContext.hasActiveReactInstance()) return
        try {
            reactContext
                .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
                .emit(name, payload)
        } catch (_: Exception) {
            // Host may be tearing down during lifecycle transitions.
        }
    }

    companion object {
        const val NAME = "Drover"

        @Volatile
        private var activeInstance: WeakReference<DroverModule?> = WeakReference(null)

        fun current(): DroverModule? = activeInstance.get()

        fun WindowMetricsSnapshot.toWritableMap(): WritableMap = Arguments.createMap().apply {
            putDouble("widthDp", widthDp)
            putDouble("heightDp", heightDp)
            putString("sizeClass", sizeClass)
            putDouble("topInsetDp", topInsetDp)
            putDouble("rightInsetDp", rightInsetDp)
            putDouble("bottomInsetDp", bottomInsetDp)
            putDouble("leftInsetDp", leftInsetDp)
            putDouble("imeBottomDp", imeBottomDp)
            putBoolean("imeVisible", imeVisible)
            putString("foldState", foldPosture.state)
            putString("foldOrientation", foldPosture.orientation)
            putBoolean("isSeparating", foldPosture.isSeparating)
        }

        fun StagedFileResult.toWritableMap(width: Int? = null, height: Int? = null): WritableMap =
            Arguments.createMap().apply {
                putString("id", id)
                putString("name", name)
                putDouble("size", size.toDouble())
                putString("contentType", contentType)
                putString("kind", kind)
                if (width != null && width > 0) putInt("width", width)
                if (height != null && height > 0) putInt("height", height)
                if (previewDataUri != null) putString("previewDataUri", previewDataUri)
                if (previewText != null) putString("previewText", previewText)
                putBoolean("previewCut", previewCut)
                if (problem != null) putString("problem", problem)
            }
    }
}
