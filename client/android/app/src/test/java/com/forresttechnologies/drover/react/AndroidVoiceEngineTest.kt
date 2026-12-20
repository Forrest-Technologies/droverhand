package com.forresttechnologies.drover.react

import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidVoiceEngineTest {

    @Test
    fun reportsMissingPermissionAndEchoAvailabilityWithoutOpeningHardware() {
        val hardware = FakeVoiceHardware(
            hasHardware = false,
            hasPermission = false,
            aecAvailable = false,
        )
        val callbacks = RecordingCallbacks()
        val engine = AndroidVoiceEngine(hardware, callbacks)

        assertEquals(engine.availability(), AndroidVoiceEngine.AVAILABILITY_MISSING)
        assertEquals(engine.openMicrophone(), AndroidVoiceEngine.AVAILABILITY_MISSING)
        assertEquals(hardware.captureOpens.get(), 0)
        assertFalse(engine.snapshot().cancelsEcho)

        hardware.hasHardware = true
        assertEquals(engine.availability(), AndroidVoiceEngine.AVAILABILITY_PERMISSION)
        assertEquals(engine.openMicrophone(), AndroidVoiceEngine.AVAILABILITY_PERMISSION)
        assertEquals(hardware.captureOpens.get(), 0)

        hardware.hasPermission = true
        hardware.aecAvailable = true
        val snap = engine.snapshot()
        assertEquals(snap.availability, AndroidVoiceEngine.AVAILABILITY_OK)
        assertTrue(snap.cancelsEcho)
        assertFalse(snap.microphoneOpen)
        assertFalse(snap.speakerOpen)
    }

    @Test
    fun captures24kPcmAndDownsamples48kFallbackTo24k() {
        val downsampled = AndroidVoiceEngine.downsample48kTo24kPcm16(
            pcm16Samples(100, 200, -400, -200, 1000, 1000),
            12,
        )
        assertEquals(downsampled.size, 6)
        assertEquals(readSample(downsampled, 0), 150)
        assertEquals(readSample(downsampled, 1), -300)
        assertEquals(readSample(downsampled, 2), 1000)

        val capture = FakeCaptureDevice(sampleRate = AndroidVoiceEngine.FALLBACK_CAPTURE_RATE, cancelsEcho = true)
        val hardware = FakeVoiceHardware(
            hasHardware = true,
            hasPermission = true,
            aecAvailable = true,
            captureFactory = { capture },
        )
        val received = CountDownLatch(1)
        val callbacks = RecordingCallbacks(onCaptureHook = { received.countDown() })
        val engine = AndroidVoiceEngine(hardware, callbacks)

        assertEquals(engine.openMicrophone(), AndroidVoiceEngine.AVAILABILITY_OK)
        assertTrue(engine.snapshot().microphoneOpen)

        // Feed 4 samples at 48 kHz (8 bytes) -> expects 2 samples at 24 kHz (4 bytes).
        capture.feed(pcm16Samples(400, 600, -100, -300))
        assertTrue(received.await(2, TimeUnit.SECONDS))
        assertEquals(callbacks.captured.size, 1)
        assertEquals(callbacks.captured[0].size, 4)
        assertEquals(readSample(callbacks.captured[0], 0), 500)
        assertEquals(readSample(callbacks.captured[0], 1), -200)

        engine.closeMicrophone()
        engine.closeMicrophone()
        assertFalse(engine.snapshot().microphoneOpen)
        assertEquals(capture.releases.get(), 1)
    }

    @Test
    fun playbackTracksPlayedMsFlushesCleanlyAndPreservesMonotonicClock() {
        val playback = FakePlaybackDevice()
        val hardware = FakeVoiceHardware(
            hasHardware = true,
            hasPermission = true,
            aecAvailable = true,
            playbackFactory = { onInterruption ->
                playback.interruptionHook = onInterruption
                playback
            },
        )
        val callbacks = RecordingCallbacks()
        val engine = AndroidVoiceEngine(hardware, callbacks)

        engine.openSpeaker()
        assertTrue(engine.snapshot().speakerOpen)
        assertEquals(engine.playedMs(), 0L)

        // Write 100 ms of audio (2400 samples = 4800 bytes) and advance head position by 2400 frames.
        playback.writeLatch = CountDownLatch(1)
        engine.enqueue(ByteArray(4800) { 0x01 })
        assertTrue(playback.writeLatch!!.await(2, TimeUnit.SECONDS))
        playback.headFrames.set(2400L)
        assertEquals(engine.playedMs(), 100L)

        // Interruption flush preserves cumulative 100 ms even though the native track head resets to 0.
        engine.flush()
        assertEquals(playback.flushes.get(), 1)
        assertEquals(playback.headFrames.get(), 0L)
        assertEquals(engine.playedMs(), 100L)
        assertEquals(callbacks.played.last(), 100L)

        // Subsequent answer advances from 100 ms -> 150 ms.
        playback.writeLatch = CountDownLatch(1)
        engine.enqueue(ByteArray(2400) { 0x02 })
        assertTrue(playback.writeLatch!!.await(2, TimeUnit.SECONDS))
        playback.headFrames.set(1200L)
        assertEquals(engine.playedMs(), 150L)

        // Interruption callback from AudioManager focus loss propagates to callbacks.
        playback.interruptionHook?.invoke(true, true)
        assertEquals(callbacks.interruptions.size, 1)
        assertEquals(callbacks.interruptions[0], true to true)

        engine.closeSpeaker()
        engine.closeSpeaker()
        assertFalse(engine.snapshot().speakerOpen)
        assertEquals(playback.releases.get(), 1)
        assertEquals(engine.playedMs(), 0L)
    }

    @Test
    fun closeAllReleasesBothDevicesIdempotently() {
        val capture = FakeCaptureDevice(sampleRate = AndroidVoiceEngine.SAMPLE_RATE, cancelsEcho = false)
        val playback = FakePlaybackDevice()
        val hardware = FakeVoiceHardware(
            hasHardware = true,
            hasPermission = true,
            aecAvailable = false,
            captureFactory = { capture },
            playbackFactory = { playback },
        )
        val engine = AndroidVoiceEngine(hardware, RecordingCallbacks())

        engine.openSpeaker()
        assertEquals(engine.openMicrophone(), AndroidVoiceEngine.AVAILABILITY_OK)
        assertFalse(engine.snapshot().cancelsEcho)

        engine.closeAll()
        engine.closeAll()
        assertFalse(engine.snapshot().speakerOpen)
        assertFalse(engine.snapshot().microphoneOpen)
        assertEquals(capture.releases.get(), 1)
        assertEquals(playback.releases.get(), 1)
    }

    private fun pcm16Samples(vararg samples: Int): ByteArray {
        val out = ByteArray(samples.size * 2)
        for (i in samples.indices) {
            val s = samples[i]
            out[i * 2] = (s and 0xff).toByte()
            out[i * 2 + 1] = ((s shr 8) and 0xff).toByte()
        }
        return out
    }

    private fun readSample(bytes: ByteArray, index: Int): Int {
        val base = index * 2
        return ((bytes[base].toInt() and 0xff) or (bytes[base + 1].toInt() shl 8)).toShort().toInt()
    }

    private class RecordingCallbacks(
        private val onCaptureHook: (() -> Unit)? = null,
    ) : VoiceCallbacks {
        val captured = CopyOnWriteArrayList<ByteArray>()
        val played = CopyOnWriteArrayList<Long>()
        val interruptions = CopyOnWriteArrayList<Pair<Boolean, Boolean>>()

        override fun onCapture(pcm: ByteArray) {
            captured.add(pcm)
            onCaptureHook?.invoke()
        }

        override fun onPlayed(playedMs: Long) {
            played.add(playedMs)
        }

        override fun onInterruption(began: Boolean, canResume: Boolean) {
            interruptions.add(began to canResume)
        }
    }

    private class FakeCaptureDevice(
        override val sampleRate: Int,
        override val cancelsEcho: Boolean,
    ) : VoiceCaptureDevice {
        private val chunks = LinkedBlockingQueue<ByteArray>()
        private val stopped = AtomicBoolean(false)
        val releases = AtomicInteger(0)

        fun feed(bytes: ByteArray) {
            chunks.offer(bytes)
        }

        override fun start() {}

        override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
            if (stopped.get()) return -1
            val chunk = try {
                chunks.poll(50, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                return -1
            } ?: return 0
            val count = minOf(chunk.size, length)
            System.arraycopy(chunk, 0, buffer, offset, count)
            return count
        }

        override fun stopAndRelease() {
            stopped.set(true)
            releases.incrementAndGet()
        }
    }

    private class FakePlaybackDevice : VoicePlaybackDevice {
        val written = CopyOnWriteArrayList<ByteArray>()
        val headFrames = AtomicLong(0L)
        val flushes = AtomicInteger(0)
        val releases = AtomicInteger(0)

        @Volatile
        var writeLatch: CountDownLatch? = null

        @Volatile
        var interruptionHook: ((Boolean, Boolean) -> Unit)? = null

        override fun start() {}

        override fun write(bytes: ByteArray, offset: Int, length: Int): Int {
            written.add(bytes.copyOfRange(offset, offset + length))
            writeLatch?.countDown()
            return length
        }

        override fun playbackHeadFrames(): Long = headFrames.get()

        override fun flush() {
            flushes.incrementAndGet()
            headFrames.set(0L)
        }

        override fun stopAndRelease() {
            releases.incrementAndGet()
        }
    }

    private class FakeVoiceHardware(
        @Volatile var hasHardware: Boolean,
        @Volatile var hasPermission: Boolean,
        @Volatile var aecAvailable: Boolean,
        private val captureFactory: () -> VoiceCaptureDevice = { FakeCaptureDevice(AndroidVoiceEngine.SAMPLE_RATE, aecAvailable) },
        private val playbackFactory: ((Boolean, Boolean) -> Unit) -> VoicePlaybackDevice = { FakePlaybackDevice() },
    ) : VoiceHardwareBridge {
        val captureOpens = AtomicInteger(0)
        val playbackOpens = AtomicInteger(0)

        override fun hasMicrophoneHardware(): Boolean = hasHardware
        override fun hasMicrophonePermission(): Boolean = hasPermission
        override fun acousticEchoCancelerAvailable(): Boolean = aecAvailable
        override fun isReducedMotion(): Boolean = false
        override fun isNarrowLayout(): Boolean = true

        override fun openCapture(): VoiceCaptureDevice {
            captureOpens.incrementAndGet()
            return captureFactory()
        }

        override fun openPlayback(onInterruption: (began: Boolean, canResume: Boolean) -> Unit): VoicePlaybackDevice {
            playbackOpens.incrementAndGet()
            return playbackFactory(onInterruption)
        }
    }
}
