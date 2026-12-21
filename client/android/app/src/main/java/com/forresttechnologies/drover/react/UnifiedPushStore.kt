package com.forresttechnologies.drover.react

/**
 * Session-scoped UnifiedPush registration in the same Keystore-backed store as
 * the rest of the Android host. A missing or corrupt record fails closed.
 */
class UnifiedPushStore(
    private val storage: SecureStorageStore,
) {
    fun current(): UnifiedPushRecord? {
        val pointer = storage.get(CURRENT) ?: return null
        val split = pointer.split('\n')
        if (split.size != 2) return null
        return read(split[0], split[1])
    }

    fun read(origin: String, userId: String): UnifiedPushRecord? {
        val saved = UnifiedPushRecord.read(storage.get(key(origin, userId))) ?: return null
        if (saved.origin != origin || saved.userId != userId) return null
        return saved
    }

    fun write(record: UnifiedPushRecord) {
        storage.set(key(record.origin, record.userId), record.store())
        storage.set(CURRENT, record.origin + "\n" + record.userId)
    }

    fun clear(origin: String, userId: String) {
        storage.remove(key(origin, userId))
        val pointer = storage.get(CURRENT)
        if (pointer == origin + "\n" + userId) storage.remove(CURRENT)
    }

    fun clearCurrent() {
        val saved = current() ?: run {
            storage.remove(CURRENT)
            return
        }
        clear(saved.origin, saved.userId)
    }

    companion object {
        const val CURRENT = "drover.push.unified.current"

        fun key(origin: String, userId: String): String =
            "drover.push.unified:" + origin + ":" + userId
    }
}
