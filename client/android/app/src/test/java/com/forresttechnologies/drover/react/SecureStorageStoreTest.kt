package com.forresttechnologies.drover.react

import java.nio.charset.StandardCharsets
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotEquals
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class SecureStorageStoreTest {

    private class FakeBacking : KeyValueBacking {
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

    private fun testKey(): SecretKey =
        KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()

    @Test
    fun encryptsValuesAndBindsCiphertextToStorageKey() {
        val key = testKey()
        val cipher = AesGcmCipher(keyProvider = { key })
        val backing = FakeBacking()
        val store = SecureStorageStore(cipher = cipher, backing = backing, persistentReady = true)

        assertTrue(store.status().available)
        assertFalse(store.status().sessionOnly)

        store.set("origin:a:token", "sample-session-value")
        val rawStored = backing.entries["origin:a:token"]!!
        assertNotEquals(rawStored, "sample-session-value")
        assertFalse(rawStored.contains("sample-session-value"))
        assertEquals(store.get("origin:a:token"), "sample-session-value")

        // Moving ciphertext to another key must fail AAD verification and evict the entry.
        backing.entries["origin:b:token"] = rawStored
        assertNull(store.get("origin:b:token"))
        assertFalse(backing.entries.containsKey("origin:b:token"))
    }

    @Test
    fun clearsScopedPrefixWithoutTouchingOtherTenants() {
        val key = testKey()
        val backing = FakeBacking()
        val store = SecureStorageStore(
            cipher = AesGcmCipher(keyProvider = { key }),
            backing = backing,
            persistentReady = true,
        )

        store.set("scope:origin1:spaceA:draft:t1", "draft A1")
        store.set("scope:origin1:spaceA:draft:t2", "draft A2")
        store.set("scope:origin1:spaceB:draft:t1", "draft B1")

        store.clearPrefix("scope:origin1:spaceA:")

        assertNull(store.get("scope:origin1:spaceA:draft:t1"))
        assertNull(store.get("scope:origin1:spaceA:draft:t2"))
        assertEquals(store.get("scope:origin1:spaceB:draft:t1"), "draft B1")
    }

    @Test
    fun failsClosedToSessionOnlyMemoryWhenCipherFails() {
        val backing = FakeBacking()
        val failingCipher = object : SecureCipher {
            override fun encrypt(associatedKey: String, plaintext: ByteArray): ByteArray {
                throw IllegalStateException("Keystore unavailable")
            }
            override fun decrypt(associatedKey: String, payload: ByteArray): ByteArray {
                throw IllegalStateException("Keystore unavailable")
            }
        }
        val store = SecureStorageStore(cipher = failingCipher, backing = backing, persistentReady = true)

        store.set("origin:a:session", "sample-ephemeral")

        assertFalse(store.status().available)
        assertTrue(store.status().sessionOnly)
        // Plaintext must never touch persistent backing.
        assertTrue(backing.entries.isEmpty())
        assertEquals(store.get("origin:a:session"), "sample-ephemeral")
    }

    @Test
    fun rejectsCorruptedCiphertextGracefully() {
        val key = testKey()
        val backing = FakeBacking()
        val store = SecureStorageStore(
            cipher = AesGcmCipher(keyProvider = { key }),
            backing = backing,
            persistentReady = true,
        )
        backing.put("origin:a:corrupt", "not-valid-base64-@@")
        assertNull(store.get("origin:a:corrupt"))
        assertFalse(backing.entries.containsKey("origin:a:corrupt"))

        val cipher = AesGcmCipher(keyProvider = { key })
        val valid = cipher.encrypt("k", "hello".toByteArray(StandardCharsets.UTF_8))
        valid[valid.lastIndex] = (valid.last().toInt() xor 0xFF).toByte()
        backing.put("k", java.util.Base64.getEncoder().encodeToString(valid))
        assertNull(store.get("k"))
        assertFalse(backing.entries.containsKey("k"))
    }

    @Test
    fun generatesAFreshIvForEachEncryption() {
        val key = testKey()
        val cipher = AesGcmCipher(keyProvider = { key })
        val first = cipher.encrypt("k", "hello".toByteArray(StandardCharsets.UTF_8))
        val second = cipher.encrypt("k", "hello".toByteArray(StandardCharsets.UTF_8))
        assertFalse(first.contentEquals(second))
        assertEquals("hello", cipher.decrypt("k", first).toString(StandardCharsets.UTF_8))
        assertEquals("hello", cipher.decrypt("k", second).toString(StandardCharsets.UTF_8))
        // Version byte plus a 12-byte IV sit in front of the ciphertext.
        assertFalse(first.copyOfRange(1, 13).contentEquals(second.copyOfRange(1, 13)))
    }
}
