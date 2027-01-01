package com.forresttechnologies.drover.react

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Rect
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import androidx.core.view.ViewCompat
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
import java.io.File
import java.lang.ref.WeakReference
import java.util.WeakHashMap
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.atomic.AtomicBoolean

@ReactModule(name = DroverModule.NAME)
class DroverModule(
    private val reactContext: ReactApplicationContext,
    private val secureStorage: SecureStorageStore,
    private val heldFiles: AndroidHeldFiles,
) : ReactContextBaseJavaModule(reactContext) {

    private val shares = AndroidShares(reactContext, heldFiles)
    private val ioExecutor = Executors.newSingleThreadExecutor()
    // A paste copies another app's stream. A slow provider must not hold up secure storage or uploads.
    private val pasteExecutor = Executors.newCachedThreadPool()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val pasteSlot = AndroidPasteSlot<PendingPaste>()
    private val pasteListener = ComposerPasteListener(this)

    @Volatile
    private var pasteSession = 0
    private var pasteField: WeakReference<EditText>? = null

    init {
        activeInstance = WeakReference(this)
    }

    override fun getName(): String = NAME

    override fun invalidate() {
        if (activeInstance.get() === this) {
            activeInstance = WeakReference(null)
        }
        shares.close()
        UiThreadUtil.runOnUiThread { detachPasteField() }
        ioExecutor.shutdownNow()
        pasteExecutor.shutdownNow()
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

    /**
     * Turns composer paste on for the field with React tag [tag] while [session] is live, and off at 0.
     * A new session drops any picture still waiting for the old one.
     */
    @ReactMethod
    fun setPasteSession(session: Int, tag: Int) {
        UiThreadUtil.runOnUiThread {
            detachPasteField()
            pasteSession = session
            if (session != 0) attachPasteField(session, tag, 0)
        }
    }

    // The composer asks from its mount effect, and React mounts a new view on its next frame.
    // Look again for a moment while this session is still the live one.
    private fun attachPasteField(session: Int, tag: Int, attempt: Int) {
        if (session != pasteSession) return
        val field = try {
            UIManagerHelper.getUIManagerForReactTag(reactContext, tag)?.resolveView(tag) as? EditText
        } catch (_: Exception) {
            null
        }
        if (field == null) {
            if (attempt < PASTE_ATTACH_TRIES) {
                mainHandler.postDelayed({ attachPasteField(session, tag, attempt + 1) }, PASTE_ATTACH_MILLIS)
            }
            return
        }
        pasteField = WeakReference(field)
        ViewCompat.setOnReceiveContentListener(field, ComposerPasteListener.MIME_TYPES, pasteListener)
        // A keyboard learns which content types a field takes when it starts input.
        if (field.hasFocus()) {
            (field.context.getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager)
                ?.restartInput(field)
        }
    }

    private fun detachPasteField() {
        pasteSlot.clear()
        pasteSession = 0
        val field = pasteField?.get()
        pasteField = null
        if (field != null) ViewCompat.setOnReceiveContentListener(field, null, null)
    }

    /** Called on the UI thread by [ComposerPasteListener] for a picture the person pasted. */
    fun receivePastedImage(view: View, uris: List<Uri>, offered: List<String>) {
        val session = pasteSession
        if (session == 0 || view !== pasteField?.get()) return
        if (uris.size != 1) {
            emitPaste(session, problem = AndroidPasteImage.ONE_AT_A_TIME)
            return
        }
        val uri = uris[0]
        // The clipboard is another app's data. Never read a file path or this app's own staged files.
        if (!AndroidPasteImage.isForeignContent(uri.scheme, uri.authority, reactContext.packageName)) {
            emitPaste(session, problem = AndroidPasteImage.UNREADABLE)
            return
        }
        val resolver = reactContext.contentResolver
        val reported = try {
            resolver.getType(uri)
        } catch (_: Exception) {
            null
        }
        val format = AndroidPasteImage.format(offered + reported)
        if (format == null) {
            emitPaste(session, problem = AndroidPasteImage.NOT_SUPPORTED)
            return
        }
        // Keyboards revoke their grant when this returns. An open descriptor keeps reading afterwards.
        val descriptor = try {
            resolver.openAssetFileDescriptor(uri, "r")
        } catch (_: Exception) {
            null
        }
        if (descriptor == null) {
            emitPaste(session, problem = AndroidPasteImage.UNREADABLE)
            return
        }
        val pending = PendingPaste(descriptor, format)
        val ticket = pasteSlot.offer(pending)
        if (ticket == null) {
            pending.close()
            emitPaste(session, problem = AndroidPasteImage.ONE_AT_A_TIME)
            return
        }
        emitPaste(session, ticket = ticket)
        mainHandler.postDelayed({ pasteSlot.expire(ticket) }, PASTE_TICKET_MILLIS)
    }

    private fun emitPaste(session: Int, ticket: Int? = null, problem: String? = null) {
        emitEvent("composerPaste", Arguments.createMap().apply {
            putInt("session", session)
            if (ticket != null) putInt("ticket", ticket)
            if (problem != null) putString("problem", problem)
        })
    }

    /** Stages the picture behind [ticket] once. Rejects with "Paste the image again." if the composer changed meanwhile. */
    @ReactMethod
    fun takePaste(ticket: Int, promise: Promise) {
        val session = pasteSession
        val paste = pasteSlot.take(ticket)
        if (paste == null || session == 0) {
            paste?.close()
            promise.reject("PASTE_GONE", AndroidPasteImage.PASTE_AGAIN)
            return
        }
        // Whichever of the copy and the watchdog finishes first answers. A provider that never
        // answers cannot leave the composer waiting.
        val settled = AtomicBoolean(false)
        val watchdog = Runnable {
            if (settled.compareAndSet(false, true)) {
                promise.reject("PASTE_TIMEOUT", AndroidPasteImage.UNREADABLE)
                paste.close()
            }
        }
        mainHandler.postDelayed(watchdog, PASTE_STAGE_MILLIS)
        try {
            pasteExecutor.execute {
                val outcome = try {
                    Result.success(stagePaste(paste, session))
                } catch (ex: Exception) {
                    Result.failure(ex)
                }
                mainHandler.removeCallbacks(watchdog)
                if (!settled.compareAndSet(false, true)) {
                    // Answered already: drop the copy the caller will never see.
                    outcome.getOrNull()?.getString("id")?.takeIf { it.isNotEmpty() }?.let {
                        runCatching { heldFiles.release(it) }
                    }
                    return@execute
                }
                outcome.fold(
                    onSuccess = { promise.resolve(it) },
                    onFailure = {
                        // The composer changed while the picture loaded. Say so if it is still on screen.
                        if (it is StalePasteException) promise.reject("PASTE_GONE", AndroidPasteImage.PASTE_AGAIN)
                        else promise.reject("PASTE_UNREADABLE", AndroidPasteImage.UNREADABLE, it)
                    },
                )
            }
        } catch (_: RejectedExecutionException) {
            // Shutting down. Close the picture and tell the composer to paste again.
            mainHandler.removeCallbacks(watchdog)
            if (settled.compareAndSet(false, true)) {
                promise.reject("PASTE_GONE", AndroidPasteImage.PASTE_AGAIN)
                paste.close()
            }
        }
    }

    /** Copies, checks and holds one pasted picture. A refusal is a map with `problem`; a stale session throws. */
    private fun stagePaste(paste: PendingPaste, session: Int): WritableMap {
        var staged: File? = null
        try {
            val result = paste.use { source ->
                source.descriptor.createInputStream().use { input ->
                    AndroidFileStaging.stageStream(
                        stagingDir = File(reactContext.cacheDir, AndroidFileStaging.STAGED_DIR_NAME),
                        rawName = AndroidPasteImage.fileName(source.format),
                        rawMime = source.format,
                        declaredSize = source.descriptor.length.takeIf { it >= 0 },
                        maxBytes = AndroidFileStaging.DEFAULT_MAX_UPLOAD_BYTES,
                        purpose = "paste",
                        stream = input,
                    )
                }
            }
            staged = result.stagedPath?.let(::File)
            val file = staged
            if (result.problem != null || file == null) return result.toWritableMap()
            // Believe the bytes, not the label the clip gave.
            val header = AndroidPasteImage.header(file)
            val problem = when {
                header == null -> AndroidPasteImage.UNREADABLE
                header.mimeType !in AndroidPasteImage.FORMATS -> AndroidPasteImage.NOT_SUPPORTED
                AndroidPasteImage.exceedsPixels(header.width, header.height) -> AndroidPasteImage.TOO_MANY_PIXELS
                else -> null
            }
            if (header == null || problem != null) {
                file.delete()
                return Arguments.createMap().apply { putString("problem", problem) }
            }
            val thumbnail = AndroidPasteImage.thumbnail(file)
            if (session != pasteSession) {
                file.delete()
                throw StalePasteException()
            }
            heldFiles.hold(result.id, file)
            val type = header.mimeType!!
            return result.copy(name = AndroidPasteImage.fileName(type), contentType = type)
                .toWritableMap(width = header.width, height = header.height)
                .apply { if (thumbnail != null) putString("thumbnail", thumbnail) }
        } catch (ex: Exception) {
            staged?.delete()
            throw ex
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

    private class StalePasteException : Exception()

    companion object {
        const val NAME = "Drover"

        /** How long a pasted picture waits for the composer to accept it. */
        const val PASTE_TICKET_MILLIS = 5_000L

        /** How long copying one pasted picture may take before the composer is told it failed. */
        const val PASTE_STAGE_MILLIS = 30_000L

        /** React mounts the composer field a frame after its effect runs: look again for one second. */
        const val PASTE_ATTACH_TRIES = 20
        const val PASTE_ATTACH_MILLIS = 50L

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
