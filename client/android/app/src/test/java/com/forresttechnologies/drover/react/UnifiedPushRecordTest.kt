package com.forresttechnologies.drover.react

import javax.crypto.KeyGenerator
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.annotations.Test

class UnifiedPushRecordTest {
    @Test
    fun aStoredRecordRoundTripsAndHidesSecrets() {
        val record = sample()
        val read = UnifiedPushRecord.read(record.store())
        assertNotNull(read)
        assertEquals(read!!.distributor, record.distributor)
        assertEquals(read.endpoint, record.endpoint)
        assertEquals(record.toString(), "UnifiedPushRecord")
        assertFalse(record.toString().contains(record.privateKey))
        assertFalse(record.toString().contains(record.authSecret))
    }

    @Test
    fun aCorruptOrForeignEndpointIsRefused() {
        assertNull(UnifiedPushRecord.read("not-a-record"))
        val bad = sample().copy(endpoint = "http://push.example.invalid/x")
        assertNull(UnifiedPushRecord.read(bad.store()))
    }

    @Test
    fun theStoreKeepsOneSessionScopedRegistration() {
        val secret = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        val cipher = AesGcmCipher { secret }
        val backing = MemoryBacking()
        val storage = SecureStorageStore(cipher, backing, true)
        val store = UnifiedPushStore(storage)
        store.write(sample())
        assertEquals(store.current()?.userId, "user-1")
        store.clear("https://one.example.invalid", "user-1")
        assertNull(store.current())
        assertFalse(backing.entries.values.any { it.contains("private") })
    }

    private fun sample() = UnifiedPushRecord(
        token = "abcdefghijklmnopqrstuvwxyz012345",
        distributor = "org.example.distributor",
        origin = "https://one.example.invalid",
        userId = "user-1",
        privateKey = "private-key",
        publicKey = "public-key",
        authSecret = "auth-secret",
        endpoint = "https://push.example.invalid/up/1",
        reported = "https://push.example.invalid/up/1",
    )

    private class MemoryBacking : KeyValueBacking {
        val entries = LinkedHashMap<String, String>()
        override fun get(key: String): String? = entries[key]
        override fun put(key: String, value: String) {
            entries[key] = value
        }
        override fun remove(key: String) {
            entries.remove(key)
        }
        override fun keysWithPrefix(prefix: String): List<String> =
            entries.keys.filter { it.startsWith(prefix) }
    }
}
