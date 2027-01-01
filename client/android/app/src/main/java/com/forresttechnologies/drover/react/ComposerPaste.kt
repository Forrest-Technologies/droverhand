package com.forresttechnologies.drover.react

import android.content.ClipData
import android.content.res.AssetFileDescriptor
import android.view.View
import androidx.core.util.Predicate
import androidx.core.view.ContentInfoCompat
import androidx.core.view.OnReceiveContentListener
import java.io.Closeable
import java.io.IOException

/** A pasted picture that the composer has not accepted yet. The descriptor stays open until it does. */
class PendingPaste(val descriptor: AssetFileDescriptor, val format: String) : Closeable {
    override fun close() {
        try {
            descriptor.close()
        } catch (_: IOException) {
            // Nothing is left to release.
        }
    }
}

/**
 * Receives pictures that reach the chat composer through the system Paste action or a keyboard
 * that inserts images. Text, and anything without a picture, goes on to the field untouched.
 * The listener only runs for content the person chose to insert. It never reads the clipboard itself.
 */
class ComposerPasteListener(private val module: DroverModule) : OnReceiveContentListener {
    override fun onReceiveContent(view: View, payload: ContentInfoCompat): ContentInfoCompat? {
        val description = payload.clip.description
        val offered = (0 until description.mimeTypeCount).map { description.getMimeType(it) }
        if (offered.none { it.startsWith("image/") }) return payload
        // Take the items that carry a picture. Any text beside them still reaches the field.
        val split = payload.partition(Predicate<ClipData.Item> { it.uri != null })
        val rest = split.second
        val clip = split.first?.clip ?: return payload
        val uris = (0 until clip.itemCount).mapNotNull { clip.getItemAt(it).uri }
        module.receivePastedImage(view, uris, offered)
        // The picture is consumed, so the field never inserts its address as text.
        return rest
    }

    companion object {
        /** What the field advertises to keyboards. Text keeps its normal paste path. */
        val MIME_TYPES: Array<String> = AndroidPasteImage.FORMATS.keys.toTypedArray()
    }
}
