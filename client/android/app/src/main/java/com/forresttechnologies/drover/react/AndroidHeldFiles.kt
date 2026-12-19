package com.forresttechnologies.drover.react

import java.io.File
import java.io.RandomAccessFile
import java.util.concurrent.ConcurrentHashMap

/**
 * Holds staged picker files by id so the live host can read them in bounded
 * chunks and drop them on release. Paths never leave this registry.
 */
class AndroidHeldFiles(
    private val stagingDir: File,
    private val savedDir: File,
    private val maxChunkBytes: Int = MAX_CHUNK_BYTES,
    private val maxSaveBytes: Int = MAX_SAVE_BYTES,
) {
    private val held = ConcurrentHashMap<String, File>()

    fun hold(id: String, file: File) {
        val safeId = requireId(id)
        val canonical = file.canonicalFile
        if (!inside(stagingDir, canonical) || !canonical.isFile) {
            throw IllegalArgumentException(UNREADABLE)
        }
        held[safeId] = canonical
    }

    fun read(id: String, offset: Int, length: Int): ByteArray {
        if (offset < 0 || length <= 0 || length > maxChunkBytes) {
            throw IllegalArgumentException(UNREADABLE)
        }
        val file = held[requireId(id)] ?: throw IllegalStateException(GONE)
        RandomAccessFile(file, "r").use { handle ->
            val size = handle.length()
            if (offset.toLong() > size) throw IllegalArgumentException(UNREADABLE)
            handle.seek(offset.toLong())
            val want = minOf(length.toLong(), size - offset).toInt()
            if (want <= 0) return ByteArray(0)
            val out = ByteArray(want)
            val read = handle.read(out)
            if (read <= 0) return ByteArray(0)
            return if (read == out.size) out else out.copyOf(read)
        }
    }

    fun release(id: String) {
        val file = held.remove(requireId(id)) ?: return
        file.delete()
    }

    fun save(name: String, bytes: ByteArray): File {
        if (bytes.size > maxSaveBytes) throw IllegalArgumentException(OVERSIZE)
        savedDir.mkdirs()
        val target = File(savedDir, AndroidFileStaging.sanitizeDisplayName(name)).canonicalFile
        if (!inside(savedDir, target)) throw IllegalArgumentException(UNSAVED)
        target.writeBytes(bytes)
        return target
    }

    fun clear() {
        for (id in held.keys.toList()) {
            release(id)
        }
    }

    companion object {
        const val MAX_CHUNK_BYTES: Int = 64 * 1024
        const val MAX_SAVE_BYTES: Int = 64 * 1024 * 1024
        const val SAVED_DIR_NAME: String = "drover-saved"
        const val GONE = "The file is no longer available."
        const val UNREADABLE = "The file could not be read."
        const val UNSAVED = "The file could not be saved."
        const val OVERSIZE = "The body is larger than the limit."

        private val ID = Regex("^[A-Za-z0-9._-]{1,80}$")

        fun requireId(id: String): String {
            if (!ID.matches(id) || id == "." || id == "..") throw IllegalArgumentException(UNREADABLE)
            return id
        }

        fun inside(root: File, child: File): Boolean {
            val rootPath = root.canonicalFile.path
            val childPath = child.canonicalFile.path
            return childPath == rootPath || childPath.startsWith(rootPath + File.separator)
        }
    }
}
