package com.forresttechnologies.drover.react

import java.io.File
import java.util.UUID

/** A grant names a unique copy. Reusing a filename must never change what an old grant reads. */
class ShareFiles(cacheDir: File) {
    private val root = File(cacheDir, DIRECTORY)
    private var writing: File? = null

    fun begin(name: String) {
        cancel()
        val directory = File(root, UUID.randomUUID().toString())
        val safe = safeName(name)
        require(safe.toByteArray().size <= 255)
        check(directory.mkdirs())
        writing = File(directory, safe)
    }

    fun append(chunk: ByteArray) {
        val file = checkNotNull(writing)
        require(chunk.size <= AndroidHeldFiles.MAX_CHUNK_BYTES)
        require(file.length() + chunk.size <= MAX_BYTES)
        file.appendBytes(chunk)
    }

    fun finish(): File {
        val file = checkNotNull(writing)
        check(file.isFile)
        writing = null
        return file
    }

    fun cancel() {
        writing?.parentFile?.deleteRecursively()
        writing = null
    }

    fun clean(now: Long) {
        root.listFiles()?.forEach {
            if (now - it.lastModified() >= LIFETIME_MS) it.deleteRecursively()
        }
    }

    companion object {
        const val DIRECTORY = "drover-outgoing"
        const val LIFETIME_MS = 15 * 60 * 1000L
        const val MAX_BYTES = 32L * 1024 * 1024
        const val MAX_FILES = 10
        const val MAX_TEXT = 32_768

        fun safeName(name: String?) = AndroidFileStaging.sanitizeDisplayName(
            name?.filterNot { Character.getType(it) == Character.FORMAT.toInt() },
        )

        fun readable(scheme: String?, authority: String?, ownProvider: String): Boolean =
            scheme == "content" && !authority.isNullOrBlank() &&
                '@' !in authority && !authority.equals(ownProvider, ignoreCase = true)
    }
}
