package com.forresttechnologies.drover.react

import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.Locale
import java.util.UUID

/**
 * Pure file staging, filename sanitization, size bounds, and preview encoding matching
 * client/src/FilePreview.tsx (PNG/JPEG/WebP/GIF up to 4 MB; text up to 32,768 chars).
 */
data class StagedFileResult(
    val id: String,
    val name: String,
    val size: Long,
    val contentType: String,
    val kind: String,
    val stagedPath: String?,
    val previewDataUri: String? = null,
    val previewText: String? = null,
    val previewCut: Boolean = false,
    val problem: String? = null,
)

object AndroidFileStaging {
    const val DEFAULT_MAX_UPLOAD_BYTES: Long = 10L * 1024L * 1024L
    const val MAX_IMAGE_PREVIEW_BYTES: Long = 4L * 1024L * 1024L
    const val MAX_TEXT_PREVIEW_CHARS: Int = 32_768
    const val STAGED_DIR_NAME: String = "drover-staged"

    private val PREVIEWABLE_IMAGE_TYPES = setOf(
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
    )

    fun sanitizeDisplayName(raw: String?): String {
        val candidate = (raw ?: "")
            .replace('\\', '/')
            .substringAfterLast('/')
            .filter { ch -> ch >= ' ' && ch != '\u007F' }
            .trim()
            .trimStart('.')
        if (candidate.isEmpty() || candidate == "." || candidate == "..") {
            return "file"
        }
        return candidate.take(180)
    }

    fun classifyKind(contentType: String, displayName: String): String {
        val mime = contentType.lowercase(Locale.ROOT)
        if (mime.startsWith("image/")) return "image"
        if (mime.startsWith("text/") ||
            mime == "application/json" ||
            mime == "application/xml" ||
            mime == "application/javascript" ||
            mime == "application/x-yaml"
        ) {
            return "text"
        }
        val ext = displayName.substringAfterLast('.', "").lowercase(Locale.ROOT)
        if (ext in setOf("png", "jpg", "jpeg", "webp", "gif")) return "image"
        if (ext in setOf("txt", "md", "json", "xml", "csv", "log", "kt", "ts", "tsx", "js", "cs", "yml", "yaml")) {
            return "text"
        }
        return "file"
    }

    fun stageStream(
        stagingDir: File,
        rawName: String?,
        rawMime: String?,
        declaredSize: Long?,
        maxBytes: Long,
        purpose: String,
        stream: InputStream,
        checkCancelled: () -> Unit = {},
        idGenerator: () -> String = { "android-file-" + UUID.randomUUID().toString() },
    ): StagedFileResult {
        val safeName = sanitizeDisplayName(rawName)
        val mime = rawMime?.trim()?.lowercase(Locale.ROOT)?.takeIf { it.isNotEmpty() } ?: "application/octet-stream"
        val kind = classifyKind(mime, safeName)

        if (purpose == "portrait" && mime !in PREVIEWABLE_IMAGE_TYPES) {
            return problemResult("Select a PNG, JPEG, WebP, or GIF image up to 4 MB.")
        }
        val effectiveLimit = if (purpose == "portrait") {
            minOf(maxBytes, MAX_IMAGE_PREVIEW_BYTES)
        } else {
            maxBytes
        }
        if (declaredSize != null && declaredSize > effectiveLimit) {
            return problemResult("This file is larger than the ${effectiveLimit / (1024 * 1024)} MB limit.")
        }

        stagingDir.mkdirs()
        val id = idGenerator()
        val targetFile = File(stagingDir, "$id.bin")
        val previewBuffer = ByteArrayOutputStream()
        var totalBytes = 0L
        val chunk = ByteArray(16 * 1024)

        try {
            targetFile.outputStream().use { out ->
                while (true) {
                    checkCancelled()
                    val read = stream.read(chunk)
                    if (read <= 0) break
                    totalBytes += read
                    if (totalBytes > effectiveLimit) break
                    out.write(chunk, 0, read)
                    if (skipsPreview(purpose)) continue
                    if (kind == "image" && totalBytes <= MAX_IMAGE_PREVIEW_BYTES) {
                        previewBuffer.write(chunk, 0, read)
                    } else if (kind == "text" && previewBuffer.size() < MAX_TEXT_PREVIEW_CHARS * 4) {
                        previewBuffer.write(chunk, 0, read)
                    }
                }
            }
        } catch (_: Exception) {
            targetFile.delete()
            return problemResult("Couldn’t read the selected file.")
        }

        if (totalBytes > effectiveLimit) {
            targetFile.delete()
            return problemResult("This file is larger than the ${effectiveLimit / (1024 * 1024)} MB limit.")
        }

        var previewDataUri: String? = null
        var previewText: String? = null
        var previewCut = false

        if (!skipsPreview(purpose) && kind == "image" && mime in PREVIEWABLE_IMAGE_TYPES && totalBytes <= MAX_IMAGE_PREVIEW_BYTES) {
            val encoded = Base64.getEncoder().encodeToString(previewBuffer.toByteArray())
            previewDataUri = "data:$mime;base64,$encoded"
        } else if (!skipsPreview(purpose) && kind == "text") {
            val decoded = String(previewBuffer.toByteArray(), StandardCharsets.UTF_8)
            if (decoded.length > MAX_TEXT_PREVIEW_CHARS || totalBytes > previewBuffer.size()) {
                previewText = decoded.take(MAX_TEXT_PREVIEW_CHARS)
                previewCut = true
            } else {
                previewText = decoded
            }
        }

        return StagedFileResult(
            id = id,
            name = safeName,
            size = totalBytes,
            contentType = mime,
            kind = kind,
            stagedPath = targetFile.absolutePath,
            previewDataUri = previewDataUri,
            previewText = previewText,
            previewCut = previewCut,
        )
    }

    /** Shares and pastes never send a preview across the bridge. A paste makes its own small thumbnail. */
    private fun skipsPreview(purpose: String): Boolean = purpose == "share" || purpose == "paste"

    fun cleanupStaleFiles(cacheDir: File) {
        val dir = File(cacheDir, STAGED_DIR_NAME)
        if (!dir.exists()) return
        dir.listFiles()?.forEach { file ->
            if (file.isFile) {
                file.delete()
            }
        }
    }

    private fun problemResult(message: String): StagedFileResult = StagedFileResult(
        id = "",
        name = "",
        size = 0L,
        contentType = "",
        kind = "file",
        stagedPath = null,
        problem = message,
    )
}
