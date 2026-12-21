package com.forresttechnologies.drover.react

import android.content.ClipData
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.CancellationSignal
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import android.util.Base64
import androidx.core.content.FileProvider
import androidx.core.content.IntentCompat
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.WritableMap
import com.forresttechnologies.drover.react.DroverModule.Companion.toWritableMap
import java.io.File
import java.util.concurrent.Executors

/** Only a fresh launch or a new intent can populate this single-use inbox. */
object ShareInbox {
    private var pending: Intent? = null
    // Keep the cold launch for session restoration. Between two workspaces retain no payload.
    private var listening = true

    @Synchronized
    fun offer(intent: Intent?): Boolean {
        if (intent == null || (intent.action != Intent.ACTION_SEND && intent.action != Intent.ACTION_SEND_MULTIPLE)) {
            return false
        }
        if (BuildConfig.LIVE_TRANSPORT && intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) {
            if (listening) pending = intent
            DroverModule.current()?.emitShare()
        }
        return true
    }

    @Synchronized
    fun take(): Intent? {
        listening = true
        return pending.also { pending = null }
    }

    @Synchronized
    fun reset() {
        listening = false
        pending = null
    }
}

class AndroidShares(private val context: ReactApplicationContext, private val held: AndroidHeldFiles) {
    private val reader = Executors.newSingleThreadExecutor()
    private val writer = Executors.newSingleThreadExecutor()
    private val outgoing = ShareFiles(context.cacheDir)
    private val main = Handler(Looper.getMainLooper())
    private val authority = "${context.packageName}.files"
    private var reading: CancellationSignal? = null
    @Volatile private var cancelled = false

    fun take(accept: Boolean, promise: Promise) {
        val intent = ShareInbox.take()
        if (intent == null || !accept) {
            promise.resolve(if (intent == null) null else Arguments.createMap())
            return
        }
        reading?.cancel()
        val signal = CancellationSignal()
        reading = signal
        val timeout = Runnable { signal.cancel() }
        main.postDelayed(timeout, 60_000)
        reader.execute {
            val ids = mutableListOf<String>()
            try {
                signal.throwIfCanceled()
                val result = stage(intent, signal, ids)
                signal.throwIfCanceled()
                promise.resolve(result)
            } catch (_: Exception) {
                ids.forEach(held::release)
                promise.reject("SHARE_UNREADABLE", "Couldn’t read this share. Share it again.")
            } finally {
                main.removeCallbacks(timeout)
            }
        }
    }

    fun cancelRead() {
        reading?.cancel()
        reading = null
    }

    fun reset() {
        ShareInbox.reset()
        cancelRead()
        cancel()
    }

    fun close() {
        reset()
        reader.shutdownNow()
        writer.shutdown()
    }

    private fun stage(intent: Intent, signal: CancellationSignal, ids: MutableList<String>): WritableMap {
        val clip = intent.clipData
        require((clip?.itemCount ?: 0) <= ShareFiles.MAX_FILES)
        val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)
            ?: clip?.takeIf { it.itemCount == 1 }?.getItemAt(0)?.text
        require((text?.length ?: 0) <= ShareFiles.MAX_TEXT)
        val uris = linkedSetOf<Uri>()
        if (intent.hasExtra(Intent.EXTRA_STREAM)) {
            if (intent.action == Intent.ACTION_SEND_MULTIPLE) {
                val list = requireNotNull(IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
                require(list.size <= ShareFiles.MAX_FILES)
                uris.addAll(list)
            } else {
                uris.add(requireNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)))
            }
        }
        if (clip != null) {
            for (index in 0 until clip.itemCount) clip.getItemAt(index).uri?.let(uris::add)
        }
        require(uris.size <= ShareFiles.MAX_FILES)
        val files = Arguments.createArray()
        var remaining = ShareFiles.MAX_BYTES
        for (uri in uris) {
            signal.throwIfCanceled()
            require(ShareFiles.readable(uri.scheme, uri.authority, authority))
            val resolver = context.contentResolver
            val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null, signal)?.use {
                val column = it.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (column >= 0 && it.moveToFirst()) it.getString(column)?.take(1024) else null
            }
            val mime = resolver.getType(uri)?.take(128)
            signal.throwIfCanceled()
            val descriptor = requireNotNull(resolver.openAssetFileDescriptor(uri, "r", signal))
            val staged = descriptor.use {
                val stream = descriptor.createInputStream()
                signal.setOnCancelListener { runCatching { stream.close() } }
                try {
                    stream.use {
                        AndroidFileStaging.stageStream(
                            File(context.cacheDir, AndroidFileStaging.STAGED_DIR_NAME),
                            ShareFiles.safeName(name), mime, descriptor.length,
                            minOf(AndroidFileStaging.DEFAULT_MAX_UPLOAD_BYTES, remaining), "share", it,
                            checkCancelled = { signal.throwIfCanceled() },
                        )
                    }
                } finally {
                    signal.setOnCancelListener(null)
                }
            }
            val path = requireNotNull(staged.stagedPath)
            held.hold(staged.id, File(path))
            ids.add(staged.id)
            remaining -= staged.size
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            if (staged.kind == "image") BitmapFactory.decodeFile(path, bounds)
            files.pushMap(staged.toWritableMap(bounds.outWidth, bounds.outHeight))
        }
        require(!text.isNullOrBlank() || ids.isNotEmpty())
        return Arguments.createMap().apply {
            putString("text", text?.toString().orEmpty())
            putArray("files", files)
        }
    }

    fun cancel() {
        cancelled = true
        writer.execute { outgoing.cancel() }
    }

    fun write(name: String?, encoded: String, promise: Promise) {
        if (name != null) cancelled = false
        writer.execute {
            try {
                check(!cancelled)
                if (name != null) outgoing.begin(name)
                require(encoded.length <= ((AndroidHeldFiles.MAX_CHUNK_BYTES + 2) / 3) * 4)
                outgoing.append(Base64.decode(encoded, Base64.NO_WRAP))
                promise.resolve(null)
            } catch (_: Exception) {
                outgoing.cancel()
                promise.reject("SHARE_WRITE", "Couldn’t prepare this file.")
            }
        }
    }

    fun show(type: String, promise: Promise) {
        writer.execute {
            val file = runCatching { outgoing.finish() }.getOrNull()
            main.post {
                try {
                    val activity = checkNotNull(context.currentActivity)
                    check(!cancelled && activity.hasWindowFocus() && !activity.isFinishing)
                    val uri = FileProvider.getUriForFile(activity, authority, checkNotNull(file))
                    val send = Intent(Intent.ACTION_SEND).apply {
                        this.type = type
                        putExtra(Intent.EXTRA_STREAM, uri)
                        clipData = ClipData.newRawUri(null, uri)
                        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    activity.startActivity(Intent.createChooser(send, null))
                    main.postDelayed({
                        context.revokeUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        file.parentFile?.deleteRecursively()
                    }, ShareFiles.LIFETIME_MS)
                    promise.resolve(null)
                } catch (_: Exception) {
                    file?.parentFile?.deleteRecursively()
                    promise.reject("SHARE_OPEN", "Couldn’t open the share sheet.")
                }
            }
        }
    }
}
