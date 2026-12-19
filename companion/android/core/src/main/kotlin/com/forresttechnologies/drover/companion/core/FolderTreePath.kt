package com.forresttechnologies.drover.companion.core

/**
 * Pure text path validation for the single SAF folder offered by the phone.
 * Never resolves `..` and rejects absolute paths, backslashes, control characters,
 * or overly long paths so no path can escape the chosen folder.
 */
object FolderTreePath {
    const val OUTSIDE_SENTENCE = "That path is outside the folders offered on this computer."
    const val BACKSLASH_SENTENCE = "Separate the folders of a path with / on this phone."
    const val MALFORMED_SENTENCE = "That path is too long or holds characters a path cannot."
    const val EMPTY_PATH_SENTENCE = "A path is needed."
    const val MAX_NAME_CHARACTERS = 64
    const val FALLBACK_NAME = "Phone folder"

    fun names(path: String?, rootName: String): List<String> {
        refuseMalformed(path)
        val nonNull = path!!
        if (nonNull.startsWith('/')) {
            throw ConnectorRefusedException(OUTSIDE_SENTENCE)
        }
        val parts = mutableListOf<String>()
        for (segment in nonNull.split('/')) {
            if (segment.isEmpty() || segment == ".") continue
            if (segment == "..") {
                throw ConnectorRefusedException(OUTSIDE_SENTENCE)
            }
            if (segment.isBlank()) {
                throw ConnectorRefusedException(MALFORMED_SENTENCE)
            }
            parts.add(segment)
        }
        if (parts.isNotEmpty() && parts[0] == rootName) {
            parts.removeAt(0)
        }
        return parts
    }

    fun shown(rootName: String, names: List<String>): String =
        if (names.isEmpty()) rootName else (listOf(rootName) + names).joinToString("/")

    fun rootName(displayName: String?): String {
        val filtered = (displayName ?: "")
            .filter { !it.isISOControl() && it != '/' }
            .trim()
        val cut = if (filtered.length > MAX_NAME_CHARACTERS) {
            filtered.substring(0, MAX_NAME_CHARACTERS).trimEnd()
        } else {
            filtered
        }
        return if (cut.isEmpty() || cut == "." || cut == "..") FALLBACK_NAME else cut
    }

    private fun refuseMalformed(path: String?) {
        if (path.isNullOrBlank()) {
            throw ConnectorRefusedException(EMPTY_PATH_SENTENCE)
        }
        if (path.length > ConnectorLimits.MAX_PATH_CHARACTERS || path.any { it.isISOControl() }) {
            throw ConnectorRefusedException(MALFORMED_SENTENCE)
        }
        if (path.contains('\\')) {
            throw ConnectorRefusedException(BACKSLASH_SENTENCE)
        }
    }
}
