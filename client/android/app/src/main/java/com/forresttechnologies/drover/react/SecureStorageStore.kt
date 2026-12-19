package com.forresttechnologies.drover.react

import java.nio.charset.StandardCharsets
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Pure AES-256-GCM envelope with key-bound AAD so ciphertext cannot be copied
 * from one storage key or tenant scope to another.
 */
interface SecureCipher {
    fun encrypt(associatedKey: String, plaintext: ByteArray): ByteArray
    fun decrypt(associatedKey: String, payload: ByteArray): ByteArray
}

interface KeyValueBacking {
    fun get(key: String): String?
    fun put(key: String, value: String)
    fun remove(key: String)
    fun keysWithPrefix(prefix: String): List<String>
}

class AesGcmCipher(
    private val keyProvider: () -> SecretKey,
) : SecureCipher {
    override fun encrypt(associatedKey: String, plaintext: ByteArray): ByteArray {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // Android Keystore refuses a caller-supplied GCM nonce when the key
        // requires randomized encryption. Let the provider generate the IV.
        cipher.init(Cipher.ENCRYPT_MODE, keyProvider())
        val iv = cipher.iv
        require(iv != null && iv.size == IV_LENGTH_BYTES) { "Cipher did not produce a 12-byte IV." }
        cipher.updateAAD(associatedKey.toByteArray(StandardCharsets.UTF_8))
        val encrypted = cipher.doFinal(plaintext)
        return ByteArray(1 + iv.size + encrypted.size).apply {
            this[0] = VERSION_1
            System.arraycopy(iv, 0, this, 1, iv.size)
            System.arraycopy(encrypted, 0, this, 1 + iv.size, encrypted.size)
        }
    }

    override fun decrypt(associatedKey: String, payload: ByteArray): ByteArray {
        require(payload.size > 1 + IV_LENGTH_BYTES) { "Encrypted payload is truncated." }
        require(payload[0] == VERSION_1) { "Unsupported cipher payload version." }
        val iv = payload.copyOfRange(1, 1 + IV_LENGTH_BYTES)
        val ciphertext = payload.copyOfRange(1 + IV_LENGTH_BYTES, payload.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, keyProvider(), GCMParameterSpec(TAG_LENGTH_BITS, iv))
        cipher.updateAAD(associatedKey.toByteArray(StandardCharsets.UTF_8))
        return cipher.doFinal(ciphertext)
    }

    companion object {
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_LENGTH_BYTES = 12
        private const val TAG_LENGTH_BITS = 128
        private const val VERSION_1: Byte = 1
    }
}

data class SecureStorageStatus(
    val available: Boolean,
    val sessionOnly: Boolean,
)

/**
 * Fail-closed encrypted key/value store. Never writes plaintext secrets to disk.
 * When persistent encryption is unavailable or fails, falls back strictly to in-memory
 * storage and reports sessionOnly = true so the shared React UI alerts the user.
 */
class SecureStorageStore(
    private val cipher: SecureCipher?,
    private val backing: KeyValueBacking?,
    private val persistentReady: Boolean,
) {
    private val lock = Any()
    private val memory = LinkedHashMap<String, String>()
    private var persistent = persistentReady && cipher != null && backing != null

    fun status(): SecureStorageStatus = synchronized(lock) {
        SecureStorageStatus(available = persistent, sessionOnly = !persistent)
    }

    fun get(key: String): String? = synchronized(lock) {
        validateKey(key)
        if (!persistent) return memory[key]
        val encoded = backing?.get(key) ?: return null
        return try {
            val payload = Base64.getDecoder().decode(encoded)
            val bytes = cipher!!.decrypt(key, payload)
            String(bytes, StandardCharsets.UTF_8)
        } catch (_: Exception) {
            // Corrupt or tampered ciphertext fails closed and is evicted rather than returned.
            backing.remove(key)
            null
        }
    }

    fun set(key: String, value: String) = synchronized(lock) {
        validateKey(key)
        if (!persistent) {
            memory[key] = value
            return
        }
        try {
            val encrypted = cipher!!.encrypt(key, value.toByteArray(StandardCharsets.UTF_8))
            val encoded = Base64.getEncoder().encodeToString(encrypted)
            backing!!.put(key, encoded)
        } catch (_: Exception) {
            // Never fall back to plaintext on disk; demote cleanly to memory-only session mode.
            persistent = false
            memory[key] = value
        }
    }

    fun remove(key: String) = synchronized(lock) {
        validateKey(key)
        memory.remove(key)
        if (persistent) {
            backing?.remove(key)
        }
    }

    fun clearPrefix(prefix: String) = synchronized(lock) {
        validateKey(prefix)
        memory.keys.removeAll { it.startsWith(prefix) }
        if (persistent && backing != null) {
            for (key in backing.keysWithPrefix(prefix)) {
                backing.remove(key)
            }
        }
    }

    private fun validateKey(key: String) {
        require(key.isNotBlank() && key.length <= MAX_KEY_LENGTH) { "Invalid secure storage key." }
    }

    companion object {
        private const val MAX_KEY_LENGTH = 512
    }
}
