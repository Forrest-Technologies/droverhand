package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.put
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets

data class FolderNode(
    val name: String,
    val isFolder: Boolean,
    val size: Long? = null,
)

interface FolderTree {
    val offered: ConnectorFolder?
    suspend fun find(names: List<String>): FolderNode?
    suspend fun list(names: List<String>, limit: Int): List<FolderNode>
    suspend fun read(names: List<String>, maxBytes: Int): ByteArray
    suspend fun write(names: List<String>, bytes: ByteArray)
}

@Serializable
data class LocalFileEntry(
    val name: String,
    val kind: String,
    val size: Long? = null,
)

@Serializable
data class LocalListFilesResult(
    val path: String? = null,
    val entries: List<LocalFileEntry>,
    val truncated: Boolean,
)

@Serializable
data class LocalReadFileResult(
    val path: String,
    val content: String? = null,
    val size: Long,
    val binary: Boolean,
)

@Serializable
data class LocalWriteFileResult(
    val path: String,
    val size: Long,
)

/**
 * Handles `list_files`, `read_file`, and `write_file` against the single SAF folder offered by the phone.
 */
class FolderTreeJobs(private val tree: FolderTree) {
    companion object {
        const val NO_FOLDER_SENTENCE =
            "No folder is offered on this computer. On this phone, open the DroverHand Companion app and press Choose folder."
        const val TOO_LARGE_SENTENCE = "That file is larger than 1 MiB."

        fun error(sentence: String): LocalJobOutcome = LocalJobOutcome(
            result = buildJsonObject { put("error", sentence) },
            isError = true,
        )

        fun textOf(bytes: ByteArray): String? {
            if (bytes.any { it == 0.toByte() }) return null
            val decoder = StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
            return try {
                decoder.decode(ByteBuffer.wrap(bytes)).toString()
            } catch (_: CharacterCodingException) {
                null
            }
        }
    }

    suspend fun listFiles(path: String?): LocalJobOutcome {
        val root = root()
        if (path.isNullOrBlank()) {
            val result = LocalListFilesResult(
                path = null,
                entries = listOf(LocalFileEntry(root.name, "folder", null)),
                truncated = false,
            )
            return LocalJobOutcome(ConnectorApi.wireJson.encodeToJsonElement(result))
        }
        val names = FolderTreePath.names(path, root.name)
        val node = tree.find(names)
        if (node == null || !node.isFolder) {
            return error("There is no folder at $path.")
        }
        val entries = tree.list(names, ConnectorLimits.MAX_LIST_ENTRIES + 1)
        val trimmed = entries
            .take(ConnectorLimits.MAX_LIST_ENTRIES)
            .sortedBy { it.name }
            .map { LocalFileEntry(it.name, if (it.isFolder) "folder" else "file", it.size) }
        val result = LocalListFilesResult(
            path = FolderTreePath.shown(root.name, names),
            entries = trimmed,
            truncated = entries.size > ConnectorLimits.MAX_LIST_ENTRIES,
        )
        return LocalJobOutcome(ConnectorApi.wireJson.encodeToJsonElement(result))
    }

    suspend fun readFile(path: String?): LocalJobOutcome {
        val root = root()
        val names = FolderTreePath.names(path, root.name)
        val node = tree.find(names)
        if (node == null || node.isFolder) {
            return error("There is no file at $path.")
        }
        if ((node.size ?: 0L) > ConnectorLimits.MAX_FILE_BYTES) {
            return error(TOO_LARGE_SENTENCE)
        }
        val bytes = tree.read(names, ConnectorLimits.MAX_FILE_BYTES + 1)
        if (bytes.size > ConnectorLimits.MAX_FILE_BYTES) {
            return error(TOO_LARGE_SENTENCE)
        }
        val text = textOf(bytes)
        val result = LocalReadFileResult(
            path = FolderTreePath.shown(root.name, names),
            content = text,
            size = bytes.size.toLong(),
            binary = text == null,
        )
        return LocalJobOutcome(ConnectorApi.wireJson.encodeToJsonElement(result))
    }

    suspend fun writeFile(path: String?, content: String): LocalJobOutcome {
        val root = root()
        val bytes = content.toByteArray(StandardCharsets.UTF_8)
        if (bytes.size > ConnectorLimits.MAX_FILE_BYTES) {
            return error(TOO_LARGE_SENTENCE)
        }
        val names = FolderTreePath.names(path, root.name)
        if (names.isEmpty() || tree.find(names)?.isFolder == true) {
            return error("$path is a folder.")
        }
        tree.write(names, bytes)
        val result = LocalWriteFileResult(
            path = FolderTreePath.shown(root.name, names),
            size = bytes.size.toLong(),
        )
        return LocalJobOutcome(ConnectorApi.wireJson.encodeToJsonElement(result))
    }

    private fun root(): ConnectorFolder =
        tree.offered ?: throw ConnectorRefusedException(NO_FOLDER_SENTENCE)
}
