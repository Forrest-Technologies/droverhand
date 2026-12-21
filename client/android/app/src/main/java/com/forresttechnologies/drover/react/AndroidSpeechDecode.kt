package com.forresttechnologies.drover.react

import android.media.MediaCodec
import android.media.MediaDataSource
import android.media.MediaExtractor
import android.media.MediaFormat
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Decodes one WAV or MP3 clip to 16-bit little-endian mono PCM at 24 kHz.
 * Bytes stay in memory. WAV PCM is read from the file itself so a streamed header
 * with unknown lengths still plays. MP3 uses the platform decoder.
 */
internal object AndroidSpeechDecode {
    const val SAMPLE_RATE = 24_000
    const val MAX_BYTES = 64 * 1024 * 1024
    private const val PCM_FORMAT = 1
    private const val TIMEOUT_US = 10_000L
    private const val MAX_CODEC_LOOPS = 100_000

    fun decode(audio: ByteArray, contentType: String): ByteArray {
        if (audio.isEmpty() || audio.size > MAX_BYTES) fail()
        val pcm = when (contentType) {
            "audio/wav" -> decodeWav(audio)
            "audio/mpeg" -> decodeCompressed(audio)
            else -> fail()
        }
        if (pcm.isEmpty() || pcm.size % 2 != 0 || pcm.size > MAX_BYTES) fail()
        return pcm
    }

    internal fun decodeWav(audio: ByteArray): ByteArray {
        if (audio.size < 44) fail()
        if (!ascii(audio, 0, "RIFF") || !ascii(audio, 8, "WAVE")) fail()
        var offset = 12
        var format = -1
        var channels = 0
        var sampleRate = 0
        var bits = 0
        var dataOffset = -1
        var dataBytes = 0
        while (offset + 8 <= audio.size) {
            val chunkSize = u32(audio, offset + 4)
            val payload = offset + 8
            if (ascii(audio, offset, "fmt ")) {
                if (chunkSize < 16 || payload + 16 > audio.size) fail()
                format = u16(audio, payload)
                channels = u16(audio, payload + 2)
                sampleRate = u32(audio, payload + 4)
                bits = u16(audio, payload + 14)
            } else if (ascii(audio, offset, "data")) {
                dataOffset = payload
                val remain = audio.size - payload
                dataBytes = if (chunkSize <= 0 || chunkSize == -1 || chunkSize > remain) remain else chunkSize
                break
            }
            val advance = 8 + chunkSize + (chunkSize and 1)
            if (chunkSize < 0 || advance <= 0 || offset + advance < offset) fail()
            offset += advance
        }
        if (format != PCM_FORMAT || bits != 16 || channels !in 1..8) fail()
        if (sampleRate !in 8_000..96_000 || dataOffset < 0 || dataBytes < channels * 2) fail()
        val usable = dataBytes - (dataBytes % (channels * 2))
        if (dataOffset + usable > audio.size) fail()
        val pcm = audio.copyOfRange(dataOffset, dataOffset + usable)
        return toCallPcm(pcm, sampleRate, channels)
    }

    private fun decodeCompressed(audio: ByteArray): ByteArray {
        val extractor = MediaExtractor()
        val source = BytesSource(audio)
        var codec: MediaCodec? = null
        try {
            extractor.setDataSource(source)
            val track = (0 until extractor.trackCount).firstOrNull { index ->
                extractor.getTrackFormat(index).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
            } ?: fail()
            extractor.selectTrack(track)
            val inputFormat = extractor.getTrackFormat(track)
            val mime = inputFormat.getString(MediaFormat.KEY_MIME) ?: fail()
            codec = MediaCodec.createDecoderByType(mime)
            codec.configure(inputFormat, null, null, 0)
            codec.start()
            val pcm = drain(codec, extractor)
            val output = codec.outputFormat
            val sampleRate = output.getInteger(MediaFormat.KEY_SAMPLE_RATE)
            val channels = output.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
            val encoding = if (output.containsKey(MediaFormat.KEY_PCM_ENCODING)) {
                output.getInteger(MediaFormat.KEY_PCM_ENCODING)
            } else {
                android.media.AudioFormat.ENCODING_PCM_16BIT
            }
            val samples = when (encoding) {
                android.media.AudioFormat.ENCODING_PCM_16BIT -> pcm
                android.media.AudioFormat.ENCODING_PCM_FLOAT -> floatToPcm16(pcm)
                else -> fail()
            }
            return toCallPcm(samples, sampleRate, channels)
        } catch (_: Exception) {
            fail()
        } finally {
            try {
                codec?.stop()
            } catch (_: Exception) {
            }
            try {
                codec?.release()
            } catch (_: Exception) {
            }
            extractor.release()
            source.close()
        }
    }

    private fun drain(codec: MediaCodec, extractor: MediaExtractor): ByteArray {
        val out = ByteArrayOutputStream()
        val info = MediaCodec.BufferInfo()
        var inputDone = false
        var outputDone = false
        var loops = 0
        while (!outputDone) {
            if (++loops > MAX_CODEC_LOOPS) fail()
            if (!inputDone) {
                val inputIndex = codec.dequeueInputBuffer(TIMEOUT_US)
                if (inputIndex >= 0) {
                    val buffer = codec.getInputBuffer(inputIndex) ?: fail()
                    val sample = extractor.readSampleData(buffer, 0)
                    if (sample < 0) {
                        codec.queueInputBuffer(inputIndex, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                        inputDone = true
                    } else {
                        codec.queueInputBuffer(inputIndex, 0, sample, extractor.sampleTime, 0)
                        extractor.advance()
                    }
                }
            }
            when (val outputIndex = codec.dequeueOutputBuffer(info, TIMEOUT_US)) {
                MediaCodec.INFO_TRY_AGAIN_LATER, MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {}
                else -> if (outputIndex >= 0) {
                    if (info.size > 0) {
                        val buffer = codec.getOutputBuffer(outputIndex) ?: fail()
                        if (out.size() + info.size > MAX_BYTES) fail()
                        val chunk = ByteArray(info.size)
                        buffer.position(info.offset)
                        buffer.get(chunk)
                        out.write(chunk)
                    }
                    codec.releaseOutputBuffer(outputIndex, false)
                    if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
                }
            }
        }
        return out.toByteArray()
    }

    internal fun toCallPcm(pcm: ByteArray, sampleRate: Int, channels: Int): ByteArray {
        if (sampleRate !in 8_000..96_000 || channels !in 1..8) fail()
        if (pcm.size < channels * 2 || pcm.size % (channels * 2) != 0) fail()
        val mono = if (channels == 1) pcm else downmix(pcm, channels)
        return if (sampleRate == SAMPLE_RATE) mono else resample(mono, sampleRate)
    }

    private fun downmix(pcm: ByteArray, channels: Int): ByteArray {
        val frames = pcm.size / (channels * 2)
        val out = ByteArray(frames * 2)
        var input = 0
        for (frame in 0 until frames) {
            var sum = 0
            for (channel in 0 until channels) {
                sum += sample(pcm, input)
                input += 2
            }
            writeSample(out, frame * 2, (sum / channels).coerceIn(-32768, 32767))
        }
        return out
    }

    private fun resample(pcm: ByteArray, sampleRate: Int): ByteArray {
        val srcFrames = pcm.size / 2
        val dstFrames = ((srcFrames.toLong() * SAMPLE_RATE) / sampleRate).toInt()
        if (dstFrames <= 0) fail()
        val out = ByteArray(dstFrames * 2)
        for (i in 0 until dstFrames) {
            val src = i.toDouble() * sampleRate / SAMPLE_RATE
            val left = src.toInt().coerceAtMost(srcFrames - 1)
            val right = (left + 1).coerceAtMost(srcFrames - 1)
            val frac = src - left
            val mixed = sample(pcm, left * 2) * (1.0 - frac) + sample(pcm, right * 2) * frac
            writeSample(out, i * 2, mixed.toInt().coerceIn(-32768, 32767))
        }
        return out
    }

    private fun floatToPcm16(bytes: ByteArray): ByteArray {
        if (bytes.size % 4 != 0) fail()
        val buffer = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        val out = ByteArray(bytes.size / 2)
        var offset = 0
        while (buffer.remaining() >= 4) {
            val value = (buffer.float * 32767f).toInt().coerceIn(-32768, 32767)
            writeSample(out, offset, value)
            offset += 2
        }
        return out
    }

    private fun sample(pcm: ByteArray, offset: Int): Int =
        ((pcm[offset].toInt() and 0xff) or (pcm[offset + 1].toInt() shl 8)).toShort().toInt()

    private fun writeSample(pcm: ByteArray, offset: Int, value: Int) {
        pcm[offset] = (value and 0xff).toByte()
        pcm[offset + 1] = ((value shr 8) and 0xff).toByte()
    }

    private fun ascii(audio: ByteArray, offset: Int, text: String): Boolean {
        if (offset + text.length > audio.size) return false
        return text.indices.all { audio[offset + it] == text[it].code.toByte() }
    }

    private fun u16(audio: ByteArray, offset: Int): Int =
        (audio[offset].toInt() and 0xff) or ((audio[offset + 1].toInt() and 0xff) shl 8)

    private fun u32(audio: ByteArray, offset: Int): Int =
        (audio[offset].toInt() and 0xff) or
            ((audio[offset + 1].toInt() and 0xff) shl 8) or
            ((audio[offset + 2].toInt() and 0xff) shl 16) or
            ((audio[offset + 3].toInt() and 0xff) shl 24)

    private fun fail(): Nothing = throw IllegalArgumentException("unplayable")

    private class BytesSource(private val data: ByteArray) : MediaDataSource() {
        override fun close() {}

        override fun getSize(): Long = data.size.toLong()

        override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int {
            if (position < 0L || position >= data.size) return -1
            val start = position.toInt()
            val count = minOf(size, data.size - start)
            System.arraycopy(data, start, buffer, offset, count)
            return count
        }
    }
}
