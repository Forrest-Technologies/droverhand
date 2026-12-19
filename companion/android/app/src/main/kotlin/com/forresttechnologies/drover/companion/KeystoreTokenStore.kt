package com.forresttechnologies.drover.companion

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.forresttechnologies.drover.companion.core.ConnectorApi
import com.forresttechnologies.drover.companion.core.ConnectorCredential
import com.forresttechnologies.drover.companion.core.ConnectorTokenStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import java.io.File
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Encrypts and stores the paired [ConnectorCredential] in app-private storage
 * using an AES-256-GCM key held inside AndroidKeyStore.
 */
class KeystoreTokenStore(context: Context) : ConnectorTokenStore {
    private val file = File(context.filesDir, "connector-token.enc")

    companion object {
        private const val KEYSTORE_PROVIDER = "AndroidKeyStore"
        private const val KEY_ALIAS = "drover_companion_connector_key"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_BYTES = 12
        private const val TAG_BITS = 128
    }

    override suspend fun load(): ConnectorCredential? = withContext(Dispatchers.IO) {
        if (!file.exists()) return@withContext null
        try {
            val raw = file.readBytes()
            if (raw.size <= IV_BYTES) return@withContext null
            val iv = raw.copyOfRange(0, IV_BYTES)
            val ciphertext = raw.copyOfRange(IV_BYTES, raw.size)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(TAG_BITS, iv))
            val plaintext = String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
            ConnectorApi.wireJson.decodeFromString<ConnectorCredential>(plaintext)
        } catch (_: Exception) {
            null
        }
    }

    override suspend fun save(credential: ConnectorCredential) = withContext(Dispatchers.IO) {
        val plaintext = ConnectorApi.wireJson.encodeToString(credential).toByteArray(StandardCharsets.UTF_8)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = cipher.iv
        val ciphertext = cipher.doFinal(plaintext)
        val combined = ByteArray(iv.size + ciphertext.size)
        System.arraycopy(iv, 0, combined, 0, iv.size)
        System.arraycopy(ciphertext, 0, combined, iv.size, ciphertext.size)
        val tmp = File(file.parentFile, "${file.name}.tmp")
        tmp.writeBytes(combined)
        tmp.renameTo(file)
        Unit
    }

    override suspend fun delete() = withContext(Dispatchers.IO) {
        if (file.exists()) file.delete()
        Unit
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE_PROVIDER).apply { load(null) }
        val existing = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing

        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE_PROVIDER)
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
            .build()
        generator.init(spec)
        return generator.generateKey()
    }
}
