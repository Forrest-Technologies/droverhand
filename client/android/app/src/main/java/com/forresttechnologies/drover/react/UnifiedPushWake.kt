package com.forresttechnologies.drover.react

/**
 * Decrypted UnifiedPush payloads are untrusted. Only a known kind and UUID
 * identifiers may wake the signed-in person. Extra fields are ignored.
 */
object UnifiedPushWake {
    private val kinds = setOf(
        "run.finished",
        "run.failed",
        "approval.waiting",
        "secret_input.waiting",
        "outreach.message",
        "device.test",
    )
    private val uuid = Regex(
        "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
    )
    private val empty = "00000000-0000-0000-0000-000000000000"

    data class Wake(val kind: String, val thread: String, val user: String) {
        override fun toString(): String = "Wake"
    }

    fun read(clear: ByteArray, expectedUser: String): Wake? {
        val text = clear.toString(Charsets.UTF_8)
        val kind = stringField(text, "kind") ?: return null
        val thread = stringField(text, "thread") ?: return null
        val user = stringField(text, "user")
        if (kind !in kinds) return null
        if (!isUuid(thread) || (thread == empty && kind != "device.test")) return null
        if (user != null && (!isUuid(user) || user != expectedUser)) return null
        if (user == null && expectedUser.isBlank()) return null
        return Wake(kind, thread, user ?: expectedUser)
    }

    private fun isUuid(value: String): Boolean = uuid.matches(value) && value != empty || value == empty

    private fun stringField(json: String, name: String): String? {
        val pattern = Regex("\"$name\"\\s*:\\s*\"([^\"\\\\]*)\"")
        return pattern.find(json)?.groupValues?.get(1)
    }
}
