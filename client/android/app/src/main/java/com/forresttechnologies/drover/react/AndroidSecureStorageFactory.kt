package com.forresttechnologies.drover.react

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyStore
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/**
 * Android Keystore-backed AES-256-GCM factory for SecureStorageStore.
 * Uses AndroidKeyStore without hardware-attestation crashes on emulators and
 * probes a round-trip encrypt/decrypt before claiming persistent storage.
 * Encryption lets the Keystore generate the GCM IV.
 */
object AndroidSecureStorageFactory {
    private const val ANDROID_KEYSTORE = "AndroidKeyStore"
    private const val KEY_ALIAS = "com.forresttechnologies.drover.react.storage.v1"
    private const val PREFS_NAME = "drover_secure_v1"

    fun create(context: Context): SecureStorageStore {
        return try {
            val cipher = AesGcmCipher(keyProvider = ::getOrCreateSecretKey)
            // Probe Keystore availability before reporting persistent storage.
            val probe = cipher.encrypt("probe", byteArrayOf(1, 2, 3))
            val roundTrip = cipher.decrypt("probe", probe)
            check(roundTrip.contentEquals(byteArrayOf(1, 2, 3)))
            val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            SecureStorageStore(
                cipher = cipher,
                backing = SharedPreferencesBacking(prefs),
                persistentReady = true,
            )
        } catch (_: Exception) {
            SecureStorageStore(
                cipher = null,
                backing = null,
                persistentReady = false,
            )
        }
    }

    private fun getOrCreateSecretKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .setRandomizedEncryptionRequired(true)
            .build()
        generator.init(spec)
        return generator.generateKey()
    }

    private class SharedPreferencesBacking(
        private val prefs: SharedPreferences,
    ) : KeyValueBacking {
        override fun get(key: String): String? = prefs.getString(key, null)

        override fun put(key: String, value: String) {
            prefs.edit().putString(key, value).apply()
        }

        override fun remove(key: String) {
            prefs.edit().remove(key).apply()
        }

        override fun keysWithPrefix(prefix: String): List<String> =
            prefs.all.keys.filter { it.startsWith(prefix) }
    }
}
