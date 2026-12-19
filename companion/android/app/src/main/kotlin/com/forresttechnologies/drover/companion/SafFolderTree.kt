package com.forresttechnologies.drover.companion

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import com.forresttechnologies.drover.companion.core.ConnectorFolder
import com.forresttechnologies.drover.companion.core.ConnectorRefusedException
import com.forresttechnologies.drover.companion.core.FolderNode
import com.forresttechnologies.drover.companion.core.FolderTree
import com.forresttechnologies.drover.companion.core.FolderTreePath
import com.forresttechnologies.drover.companion.core.OfferedFolder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream

/**
 * [FolderTree] implementation over Android's Storage Access Framework (`DocumentsContract`).
 * Checks persisted URI permissions on every operation so revoking access in Android Settings
 * takes effect immediately.
 */
class SafFolderTree(
    private val context: Context,
    private val folderProvider: () -> OfferedFolder?,
) : FolderTree {

    override val offered: ConnectorFolder?
        get() {
            val current = folderProvider() ?: return null
            val uri = Uri.parse(current.uri)
            if (!hasPersistedPermission(uri)) return null
            val safeName = FolderTreePath.rootName(current.name)
            return ConnectorFolder(name = safeName, path = safeName)
        }

    override suspend fun find(names: List<String>): FolderNode? = withContext(Dispatchers.IO) {
        val (treeUri, rootDocId) = activeRoot() ?: return@withContext null
        if (names.isEmpty()) {
            return@withContext FolderNode(
                name = offered?.name ?: FolderTreePath.FALLBACK_NAME,
                isFolder = true,
            )
        }
        var currentDocId = rootDocId
        for ((index, segment) in names.withIndex()) {
            val child = findChild(treeUri, currentDocId, segment) ?: return@withContext null
            if (index == names.lastIndex) {
                return@withContext FolderNode(child.name, child.isFolder, child.size)
            }
            if (!child.isFolder) return@withContext null
            currentDocId = child.docId
        }
        null
    }

    override suspend fun list(names: List<String>, limit: Int): List<FolderNode> = withContext(Dispatchers.IO) {
        val (treeUri, rootDocId) = activeRoot() ?: return@withContext emptyList()
        var currentDocId = rootDocId
        for (segment in names) {
            val child = findChild(treeUri, currentDocId, segment) ?: return@withContext emptyList()
            if (!child.isFolder) return@withContext emptyList()
            currentDocId = child.docId
        }
        listChildren(treeUri, currentDocId, limit).map { FolderNode(it.name, it.isFolder, it.size) }
    }

    override suspend fun read(names: List<String>, maxBytes: Int): ByteArray = withContext(Dispatchers.IO) {
        val (treeUri, rootDocId) = activeRoot()
            ?: throw ConnectorRefusedException("The offered folder permission is no longer active.")
        var currentDocId = rootDocId
        for ((index, segment) in names.withIndex()) {
            val child = findChild(treeUri, currentDocId, segment)
                ?: throw ConnectorRefusedException("There is no file at ${names.joinToString("/")}.")
            if (index == names.lastIndex) {
                if (child.isFolder) throw ConnectorRefusedException("${names.joinToString("/")} is a folder.")
                val docUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, child.docId)
                val stream = context.contentResolver.openInputStream(docUri)
                    ?: throw ConnectorRefusedException("Android could not open that file for reading.")
                return@withContext stream.use { input ->
                    val out = ByteArrayOutputStream()
                    val buf = ByteArray(8192)
                    var total = 0
                    while (total < maxBytes) {
                        val read = input.read(buf, 0, minOf(buf.size, maxBytes - total))
                        if (read <= 0) break
                        out.write(buf, 0, read)
                        total += read
                    }
                    out.toByteArray()
                }
            }
            if (!child.isFolder) throw ConnectorRefusedException("A file is in the way of that path.")
            currentDocId = child.docId
        }
        ByteArray(0)
    }

    override suspend fun write(names: List<String>, bytes: ByteArray) = withContext(Dispatchers.IO) {
        val (treeUri, rootDocId) = activeRoot()
            ?: throw ConnectorRefusedException("The offered folder permission is no longer active.")
        var currentDocId = rootDocId
        for (index in 0 until names.lastIndex) {
            val segment = names[index]
            val existing = findChild(treeUri, currentDocId, segment)
            currentDocId = when {
                existing == null -> {
                    val parentUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, currentDocId)
                    val created = DocumentsContract.createDocument(
                        context.contentResolver,
                        parentUri,
                        DocumentsContract.Document.MIME_TYPE_DIR,
                        segment,
                    ) ?: throw ConnectorRefusedException("Android could not create folder $segment.")
                    DocumentsContract.getDocumentId(created)
                }
                existing.isFolder -> existing.docId
                else -> throw ConnectorRefusedException("$segment is a file, not a folder.")
            }
        }
        val fileName = names.last()
        val existingFile = findChild(treeUri, currentDocId, fileName)
        if (existingFile?.isFolder == true) {
            throw ConnectorRefusedException("$fileName is a folder.")
        }
        val targetUri = if (existingFile != null) {
            DocumentsContract.buildDocumentUriUsingTree(treeUri, existingFile.docId)
        } else {
            val parentUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, currentDocId)
            DocumentsContract.createDocument(
                context.contentResolver,
                parentUri,
                "application/octet-stream",
                fileName,
            ) ?: throw ConnectorRefusedException("Android could not create file $fileName.")
        }
        val out = context.contentResolver.openOutputStream(targetUri, "wt")
            ?: throw ConnectorRefusedException("Android could not open $fileName for writing.")
        out.use { it.write(bytes) }
    }

    private data class ChildDoc(
        val docId: String,
        val name: String,
        val isFolder: Boolean,
        val size: Long?,
    )

    private fun activeRoot(): Pair<Uri, String>? {
        val current = folderProvider() ?: return null
        val treeUri = Uri.parse(current.uri)
        if (!hasPersistedPermission(treeUri)) return null
        val rootDocId = DocumentsContract.getTreeDocumentId(treeUri)
        return treeUri to rootDocId
    }

    private fun hasPersistedPermission(treeUri: Uri): Boolean =
        context.contentResolver.persistedUriPermissions.any {
            it.uri == treeUri && it.isReadPermission && it.isWritePermission
        }

    private fun findChild(treeUri: Uri, parentDocId: String, name: String): ChildDoc? =
        listChildren(treeUri, parentDocId, Int.MAX_VALUE).firstOrNull { it.name == name }

    private fun listChildren(treeUri: Uri, parentDocId: String, limit: Int): List<ChildDoc> {
        val childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentDocId)
        val projection = arrayOf(
            DocumentsContract.Document.COLUMN_DOCUMENT_ID,
            DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE,
            DocumentsContract.Document.COLUMN_SIZE,
        )
        val results = mutableListOf<ChildDoc>()
        context.contentResolver.query(childrenUri, projection, null, null, null)?.use { cursor ->
            val idIdx = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DOCUMENT_ID)
            val nameIdx = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DISPLAY_NAME)
            val mimeIdx = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_MIME_TYPE)
            val sizeIdx = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_SIZE)
            while (cursor.moveToNext() && results.size < limit) {
                val docId = cursor.getString(idIdx) ?: continue
                val displayName = cursor.getString(nameIdx) ?: continue
                val mime = cursor.getString(mimeIdx)
                val isFolder = mime == DocumentsContract.Document.MIME_TYPE_DIR
                val size = if (!isFolder && sizeIdx >= 0 && !cursor.isNull(sizeIdx)) {
                    cursor.getLong(sizeIdx)
                } else {
                    null
                }
                results.add(ChildDoc(docId, displayName, isFolder, size))
            }
        }
        return results
    }
}
