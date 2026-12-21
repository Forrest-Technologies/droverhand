package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertTrue
import org.testng.Assert.expectThrows
import org.testng.annotations.Test

class AndroidSpeechDecodeTest {

    @Test
    fun decodesMono24kWavAndUnknownLengthHeaders() {
        val pcm = tone(2400, 1200)
        val decoded = AndroidSpeechDecode.decode(wav(pcm, 24_000, 1, unknown = false), "audio/wav")
        assertEquals(decoded.size, pcm.size)
        assertTrue(decoded.contentEquals(pcm))

        val streamed = AndroidSpeechDecode.decode(wav(pcm, 24_000, 1, unknown = true), "audio/wav")
        assertTrue(streamed.contentEquals(pcm))
    }

    @Test
    fun downmixesStereoAndResamplesTo24kMono() {
        val frames = 2400
        val stereo = ByteArray(frames * 4)
        for (i in 0 until frames) {
            writeSample(stereo, i * 4, 1000)
            writeSample(stereo, i * 4 + 2, 1000)
        }
        val decoded = AndroidSpeechDecode.decode(wav(stereo, 48_000, 2, unknown = false), "audio/wav")
        assertEquals(decoded.size, 2400)
        assertEquals(readSample(decoded, 0), 1000)
        assertEquals(readSample(decoded, decoded.size - 2), 1000)
    }

    @Test
    fun refusesInvalidWavOpusAndBrokenMp3() {
        expectThrows(IllegalArgumentException::class.java) {
            AndroidSpeechDecode.decode("not-audio".toByteArray(), "audio/wav")
        }
        expectThrows(IllegalArgumentException::class.java) {
            AndroidSpeechDecode.decode(tone(24, 100), "audio/ogg; codecs=opus")
        }
        expectThrows(Exception::class.java) {
            AndroidSpeechDecode.decode(byteArrayOf(1, 2, 3, 4), "audio/mpeg")
        }
        expectThrows(IllegalArgumentException::class.java) {
            AndroidSpeechDecode.decode(ByteArray(0), "audio/wav")
        }
    }

    private fun tone(samples: Int, amplitude: Int): ByteArray {
        val pcm = ByteArray(samples * 2)
        for (i in 0 until samples) writeSample(pcm, i * 2, amplitude)
        return pcm
    }

    private fun wav(pcm: ByteArray, rate: Int, channels: Int, unknown: Boolean): ByteArray {
        val dataBytes = pcm.size
        val wav = ByteArray(44 + dataBytes)
        writeAscii(wav, 0, "RIFF")
        writeInt(wav, 4, if (unknown) -1 else 36 + dataBytes)
        writeAscii(wav, 8, "WAVEfmt ")
        writeInt(wav, 16, 16)
        writeShort(wav, 20, 1)
        writeShort(wav, 22, channels)
        writeInt(wav, 24, rate)
        writeInt(wav, 28, rate * channels * 2)
        writeShort(wav, 32, channels * 2)
        writeShort(wav, 34, 16)
        writeAscii(wav, 36, "data")
        writeInt(wav, 40, if (unknown) -1 else dataBytes)
        System.arraycopy(pcm, 0, wav, 44, dataBytes)
        return wav
    }

    private fun writeAscii(target: ByteArray, offset: Int, text: String) {
        for (i in text.indices) target[offset + i] = text[i].code.toByte()
    }

    private fun writeInt(target: ByteArray, offset: Int, value: Int) {
        target[offset] = (value and 0xff).toByte()
        target[offset + 1] = ((value shr 8) and 0xff).toByte()
        target[offset + 2] = ((value shr 16) and 0xff).toByte()
        target[offset + 3] = ((value shr 24) and 0xff).toByte()
    }

    private fun writeShort(target: ByteArray, offset: Int, value: Int) {
        target[offset] = (value and 0xff).toByte()
        target[offset + 1] = ((value shr 8) and 0xff).toByte()
    }

    private fun writeSample(target: ByteArray, offset: Int, value: Int) {
        writeShort(target, offset, value)
    }

    private fun readSample(pcm: ByteArray, offset: Int): Int =
        ((pcm[offset].toInt() and 0xff) or (pcm[offset + 1].toInt() shl 8)).toShort().toInt()
}
