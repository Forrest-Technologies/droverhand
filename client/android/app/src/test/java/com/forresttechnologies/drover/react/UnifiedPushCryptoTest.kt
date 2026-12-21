package com.forresttechnologies.drover.react

import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.SecureRandom
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECPoint
import java.security.spec.ECPublicKeySpec
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class UnifiedPushCryptoTest {
    @Test
    fun generatedKeysRoundTripAWebPushRecord() {
        val keys = UnifiedPushCrypto.generate()
        val clear = """{"kind":"run.finished","thread":"11111111-1111-4111-8111-111111111111","user":"22222222-2222-4222-8222-222222222222"}"""
            .toByteArray()
        val payload = seal(clear, keys.publicKey, keys.authSecret)
        val opened = UnifiedPushCrypto.open(payload, keys.privateKey, keys.publicKey, keys.authSecret)
        assertEquals(String(opened), String(clear))
        assertEquals(keys.toString(), "DeviceKeys")
        assertFalse(keys.toString().contains(keys.token))
    }

    @Test
    fun aTruncatedOrForeignRecordIsRefused() {
        val keys = UnifiedPushCrypto.generate()
        val other = UnifiedPushCrypto.generate()
        val payload = seal("hello".toByteArray(), keys.publicKey, keys.authSecret)
        var failed = false
        try {
            UnifiedPushCrypto.open(payload.copyOf(20), keys.privateKey, keys.publicKey, keys.authSecret)
        } catch (_: Exception) {
            failed = true
        }
        assertTrue(failed)
        failed = false
        try {
            UnifiedPushCrypto.open(payload, other.privateKey, other.publicKey, other.authSecret)
        } catch (_: Exception) {
            failed = true
        }
        assertTrue(failed)
    }

    private fun seal(clear: ByteArray, receiverPublic: ByteArray, authSecret: ByteArray): ByteArray {
        val generator = KeyPairGenerator.getInstance("EC")
        generator.initialize(ECGenParameterSpec("secp256r1"), SecureRandom())
        val sender = generator.generateKeyPair()
        val senderPublic = uncompressed(sender.public as ECPublicKey)
        val factory = KeyFactory.getInstance("EC")
        val remote = factory.generatePublic(
            ECPublicKeySpec(
                ECPoint(
                    java.math.BigInteger(1, receiverPublic.copyOfRange(1, 33)),
                    java.math.BigInteger(1, receiverPublic.copyOfRange(33, 65)),
                ),
                (sender.public as ECPublicKey).params,
            ),
        )
        val agreement = KeyAgreement.getInstance("ECDH")
        agreement.init(sender.private)
        agreement.doPhase(remote, true)
        val shared = agreement.generateSecret()
        val info = "WebPush: info\u0000".toByteArray(Charsets.US_ASCII) + receiverPublic + senderPublic
        val combined = hkdf(shared, authSecret, info, 32)
        val salt = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val key = hkdf(combined, salt, "Content-Encoding: aes128gcm\u0000".toByteArray(Charsets.US_ASCII), 16)
        val nonce = hkdf(combined, salt, "Content-Encoding: nonce\u0000".toByteArray(Charsets.US_ASCII), 12)
        val plaintext = clear + byteArrayOf(2)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        val encrypted = cipher.doFinal(plaintext)
        val header = ByteArray(86)
        System.arraycopy(salt, 0, header, 0, 16)
        val recordSize = encrypted.size
        header[16] = (recordSize ushr 24).toByte()
        header[17] = (recordSize ushr 16).toByte()
        header[18] = (recordSize ushr 8).toByte()
        header[19] = recordSize.toByte()
        header[20] = 65
        System.arraycopy(senderPublic, 0, header, 21, 65)
        return header + encrypted
    }

    private fun uncompressed(key: ECPublicKey): ByteArray {
        val out = ByteArray(65)
        out[0] = 4
        unsigned(key.w.affineX, out, 1)
        unsigned(key.w.affineY, out, 33)
        return out
    }

    private fun unsigned(value: java.math.BigInteger, target: ByteArray, offset: Int) {
        val raw = value.toByteArray()
        val start = if (raw.size > 32 && raw[0] == 0.toByte()) 1 else 0
        val length = raw.size - start
        System.arraycopy(raw, start, target, offset + (32 - length), length)
    }

    private fun hkdf(ikm: ByteArray, salt: ByteArray, info: ByteArray, length: Int): ByteArray {
        val extract = Mac.getInstance("HmacSHA256")
        extract.init(SecretKeySpec(salt, "HmacSHA256"))
        val prk = extract.doFinal(ikm)
        val expand = Mac.getInstance("HmacSHA256")
        expand.init(SecretKeySpec(prk, "HmacSHA256"))
        val output = ByteArray(length)
        var previous = ByteArray(0)
        var offset = 0
        var counter = 1
        while (offset < length) {
            expand.reset()
            expand.update(previous)
            expand.update(info)
            expand.update(counter.toByte())
            previous = expand.doFinal()
            val copy = minOf(previous.size, length - offset)
            System.arraycopy(previous, 0, output, offset, copy)
            offset += copy
            counter += 1
        }
        return output
    }
}
