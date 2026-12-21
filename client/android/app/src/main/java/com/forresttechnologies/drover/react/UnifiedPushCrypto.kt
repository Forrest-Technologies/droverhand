package com.forresttechnologies.drover.react

import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.SecureRandom
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECPoint
import java.security.spec.ECPublicKeySpec
import java.security.spec.PKCS8EncodedKeySpec
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Device keys and RFC 8291 aes128gcm decryption using the platform JCA providers.
 * Private material never appears in [toString], logs, or exceptions.
 */
object UnifiedPushCrypto {
    const val AUTH_SECRET_BYTES = 16
    const val TOKEN_BYTES = 32
    const val MAX_PAYLOAD_BYTES = 4096
    private const val HEADER_LENGTH = 86
    private const val TAG_LENGTH = 16
    private const val PUBLIC_KEY_BYTES = 65
    private val random = SecureRandom()

    data class DeviceKeys(
        val privateKey: ByteArray,
        val publicKey: ByteArray,
        val authSecret: ByteArray,
        val token: String,
    ) {
        override fun toString(): String = "DeviceKeys"
    }

    fun generate(): DeviceKeys {
        val generator = KeyPairGenerator.getInstance("EC")
        generator.initialize(ECGenParameterSpec("secp256r1"), random)
        val pair = generator.generateKeyPair()
        val publicKey = uncompressed(pair.public as ECPublicKey)
        val auth = ByteArray(AUTH_SECRET_BYTES).also { random.nextBytes(it) }
        val tokenBytes = ByteArray(TOKEN_BYTES).also { random.nextBytes(it) }
        return DeviceKeys(
            privateKey = pair.private.encoded,
            publicKey = publicKey,
            authSecret = auth,
            token = encode(tokenBytes),
        )
    }

    fun open(payload: ByteArray, privateKey: ByteArray, publicKey: ByteArray, authSecret: ByteArray): ByteArray {
        require(authSecret.size == AUTH_SECRET_BYTES) { "The push record has an invalid header." }
        require(payload.size > HEADER_LENGTH + TAG_LENGTH && payload.size <= MAX_PAYLOAD_BYTES) {
            "The push record has an invalid header."
        }
        require(payload[20] == PUBLIC_KEY_BYTES.toByte() && payload[21] == 4.toByte()) {
            "The push record has an invalid header."
        }
        val recordSize = readUInt32(payload, 16)
        require(recordSize >= payload.size - HEADER_LENGTH) { "The push record has an invalid header." }
        val senderKey = payload.copyOfRange(21, HEADER_LENGTH)
        val shared = agree(privateKey, senderKey)
        try {
            val info = "WebPush: info\u0000".toByteArray(Charsets.US_ASCII) + publicKey + senderKey
            val combined = hkdf(shared, authSecret, info, 32)
            try {
                return decrypt(payload, combined)
            } finally {
                combined.fill(0)
            }
        } finally {
            shared.fill(0)
        }
    }

    fun encode(bytes: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

    fun decode(text: String): ByteArray = Base64.getUrlDecoder().decode(text)

    private fun decrypt(payload: ByteArray, combined: ByteArray): ByteArray {
        val salt = payload.copyOfRange(0, 16)
        val key = hkdf(combined, salt, "Content-Encoding: aes128gcm\u0000".toByteArray(Charsets.US_ASCII), 16)
        val nonce = hkdf(combined, salt, "Content-Encoding: nonce\u0000".toByteArray(Charsets.US_ASCII), 12)
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(TAG_LENGTH * 8, nonce))
            val plaintext = cipher.doFinal(payload, HEADER_LENGTH, payload.size - HEADER_LENGTH)
            var delimiter = plaintext.lastIndexOfFirstNonZero()
            require(delimiter >= 0 && plaintext[delimiter] == 2.toByte()) {
                "The push record has an invalid delimiter."
            }
            return plaintext.copyOfRange(0, delimiter)
        } finally {
            key.fill(0)
            nonce.fill(0)
        }
    }

    private fun agree(privateKey: ByteArray, senderKey: ByteArray): ByteArray {
        val factory = KeyFactory.getInstance("EC")
        val local = factory.generatePrivate(PKCS8EncodedKeySpec(privateKey))
        val remote = factory.generatePublic(ECPublicKeySpec(pointOf(senderKey), ecParams()))
        val agreement = KeyAgreement.getInstance("ECDH")
        agreement.init(local)
        agreement.doPhase(remote, true)
        return agreement.generateSecret()
    }

    private fun hkdf(ikm: ByteArray, salt: ByteArray, info: ByteArray, length: Int): ByteArray {
        val extract = Mac.getInstance("HmacSHA256")
        extract.init(SecretKeySpec(if (salt.isEmpty()) ByteArray(32) else salt, "HmacSHA256"))
        val prk = extract.doFinal(ikm)
        try {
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
            previous.fill(0)
            return output
        } finally {
            prk.fill(0)
        }
    }

    private fun uncompressed(key: ECPublicKey): ByteArray = uncompressed(key.w)

    private fun uncompressed(point: ECPoint): ByteArray {
        val out = ByteArray(PUBLIC_KEY_BYTES)
        out[0] = 4
        unsigned(point.affineX, out, 1)
        unsigned(point.affineY, out, 33)
        return out
    }

    private fun pointOf(uncompressed: ByteArray): ECPoint {
        require(uncompressed.size == PUBLIC_KEY_BYTES && uncompressed[0] == 4.toByte()) {
            "The push record has an invalid header."
        }
        return ECPoint(
            BigInteger(1, uncompressed.copyOfRange(1, 33)),
            BigInteger(1, uncompressed.copyOfRange(33, 65)),
        )
    }

    private fun unsigned(value: BigInteger, target: ByteArray, offset: Int) {
        val raw = value.toByteArray()
        val start = if (raw.size > 32 && raw[0] == 0.toByte()) 1 else 0
        val length = raw.size - start
        require(length <= 32) { "The push record has an invalid header." }
        System.arraycopy(raw, start, target, offset + (32 - length), length)
    }

    private fun readUInt32(payload: ByteArray, offset: Int): Int {
        return ((payload[offset].toInt() and 0xff) shl 24) or
            ((payload[offset + 1].toInt() and 0xff) shl 16) or
            ((payload[offset + 2].toInt() and 0xff) shl 8) or
            (payload[offset + 3].toInt() and 0xff)
    }

    private fun ByteArray.lastIndexOfFirstNonZero(): Int {
        for (index in lastIndex downTo 0) {
            if (this[index] != 0.toByte()) return index
        }
        return -1
    }

    private fun ecParams() = (KeyPairGenerator.getInstance("EC").apply {
        initialize(ECGenParameterSpec("secp256r1"))
    }.generateKeyPair().public as ECPublicKey).params
}
