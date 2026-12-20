package com.forresttechnologies.drover.react

import java.io.IOException
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong

/**
 * Pure-JVM voice capture and playback engine for Android live calls (#1848).
 * Owns PCM16 mono 24 kHz capture framing, 48 kHz -> 24 kHz fallback downsampling,
 * bounded capture and playback queues, flush/interruption accounting, and idempotent cleanup.
 * A failed microphone read releases the capture and is reported as an interruption that cannot
 * resume, so a listener never takes what it heard so far for the whole of it.
 * Never writes audio to disk or logs, and makes no live-avatar claims.
 */
data class AndroidVoiceSnapshot(
    val availability: String,
    val cancelsEcho: Boolean,
    val reducedMotion: Boolean,
    val narrow: Boolean,
    val playedMs: Long,
    val speakerOpen: Boolean,
    val microphoneOpen: Boolean,
)

interface VoiceCaptureDevice {
    val sampleRate: Int
    val cancelsEcho: Boolean
    fun start()
    fun read(buffer: ByteArray, offset: Int, length: Int): Int
    fun stopAndRelease()
}

interface VoicePlaybackDevice {
    fun start()
    fun write(bytes: ByteArray, offset: Int, length: Int): Int
    fun playbackHeadFrames(): Long
    fun flush()
    fun stopAndRelease()
}

interface VoiceHardwareBridge {
    fun hasMicrophoneHardware(): Boolean
    fun hasMicrophonePermission(): Boolean
    fun acousticEchoCancelerAvailable(): Boolean
    fun isReducedMotion(): Boolean
    fun isNarrowLayout(): Boolean
    fun openCapture(): VoiceCaptureDevice
    fun openPlayback(onInterruption: (began: Boolean, canResume: Boolean) -> Unit): VoicePlaybackDevice
}

interface VoiceCallbacks {
    fun onCapture(pcm: ByteArray)
    fun onPlayed(playedMs: Long)
    fun onInterruption(began: Boolean, canResume: Boolean)
}

class AndroidVoiceEngine(
    private val hardware: VoiceHardwareBridge,
    private val callbacks: VoiceCallbacks,
) {
    private data class QueuedPlayback(
        val generation: Int,
        val pcm: ByteArray,
    )

    private val micLock = Any()
    private val speakerLock = Any()

    @Volatile
    private var microphoneOpen = false

    @Volatile
    private var speakerOpen = false

    /** The capture that owns the microphone. Written under [micLock]. */
    @Volatile
    private var captureDevice: VoiceCaptureDevice? = null
    private var captureReadThread: Thread? = null
    private var captureDispatchThread: Thread? = null

    private var playbackDevice: VoicePlaybackDevice? = null
    private var playbackThread: Thread? = null
    private val playbackQueue = LinkedBlockingQueue<QueuedPlayback>(MAX_PLAYBACK_QUEUE_CHUNKS)
    private val flushGeneration = AtomicInteger(0)
    private var accumulatedFrames = 0L
    private var lastTrackHeadFrames = 0L
    private val lastEmittedPlayedMs = AtomicLong(0L)

    fun availability(): String {
        if (!hardware.hasMicrophoneHardware()) return AVAILABILITY_MISSING
        if (!hardware.hasMicrophonePermission()) return AVAILABILITY_PERMISSION
        return AVAILABILITY_OK
    }

    fun snapshot(): AndroidVoiceSnapshot {
        val currentCancelsEcho = synchronized(micLock) {
            captureDevice?.cancelsEcho ?: hardware.acousticEchoCancelerAvailable()
        }
        return AndroidVoiceSnapshot(
            availability = availability(),
            cancelsEcho = currentCancelsEcho,
            reducedMotion = hardware.isReducedMotion(),
            narrow = hardware.isNarrowLayout(),
            playedMs = playedMs(),
            speakerOpen = speakerOpen,
            microphoneOpen = microphoneOpen,
        )
    }

    fun openSpeaker() {
        val started: Boolean
        synchronized(speakerLock) {
            if (speakerOpen) return
            accumulatedFrames = 0L
            lastTrackHeadFrames = 0L
            lastEmittedPlayedMs.set(0L)
            playbackQueue.clear()
            flushGeneration.incrementAndGet()
            val device = try {
                hardware.openPlayback { began, canResume ->
                    callbacks.onInterruption(began, canResume)
                }
            } catch (ex: Exception) {
                throw IOException("Android playback could not be opened.", ex)
            }
            try {
                device.start()
            } catch (ex: Exception) {
                safeRelease(device)
                throw IOException("Android playback could not be started.", ex)
            }
            playbackDevice = device
            speakerOpen = true
            val writer = Thread({ runPlaybackLoop(device) }, "drover-voice-playback").apply {
                isDaemon = true
            }
            playbackThread = writer
            writer.start()
            started = true
        }
        if (started) {
            callbacks.onPlayed(0L)
        }
    }

    fun enqueue(pcm: ByteArray) {
        if (!speakerOpen || pcm.isEmpty()) return
        // PCM16 is 2 bytes per sample; drop trailing odd byte if malformed.
        val evenLength = pcm.size and 1.inv()
        if (evenLength <= 0) return
        val copy = pcm.copyOf(evenLength)
        val item = QueuedPlayback(flushGeneration.get(), copy)
        while (!playbackQueue.offer(item)) {
            playbackQueue.poll()
        }
    }

    fun flush() {
        val currentMs: Long
        synchronized(speakerLock) {
            val device = playbackDevice
            if (!speakerOpen || device == null) return
            flushGeneration.incrementAndGet()
            playbackQueue.clear()
            val head = safeHeadFrames(device)
            if (head > lastTrackHeadFrames) lastTrackHeadFrames = head
            accumulatedFrames += lastTrackHeadFrames
            lastTrackHeadFrames = 0L
            try {
                device.flush()
            } catch (_: Exception) {
                // Keep the engine consistent even if the track rejects flush during teardown.
            }
            currentMs = framesToMs(accumulatedFrames)
            lastEmittedPlayedMs.set(currentMs)
        }
        callbacks.onPlayed(currentMs)
    }

    fun playedMs(): Long = synchronized(speakerLock) {
        val device = playbackDevice
        if (device != null && speakerOpen) {
            val head = safeHeadFrames(device)
            if (head > lastTrackHeadFrames) lastTrackHeadFrames = head
        }
        framesToMs(accumulatedFrames + lastTrackHeadFrames)
    }

    fun closeSpeaker() {
        val threadToJoin: Thread?
        synchronized(speakerLock) {
            if (!speakerOpen && playbackDevice == null) return
            speakerOpen = false
            flushGeneration.incrementAndGet()
            playbackQueue.clear()
            val device = playbackDevice
            playbackDevice = null
            threadToJoin = playbackThread
            playbackThread = null
            threadToJoin?.interrupt()
            if (device != null) safeRelease(device)
            accumulatedFrames = 0L
            lastTrackHeadFrames = 0L
            lastEmittedPlayedMs.set(0L)
        }
        joinQuietly(threadToJoin)
    }

    fun openMicrophone(): String {
        val status = availability()
        if (status != AVAILABILITY_OK) return status
        synchronized(micLock) {
            if (microphoneOpen) return AVAILABILITY_OK
            val device = try {
                hardware.openCapture()
            } catch (_: SecurityException) {
                return AVAILABILITY_PERMISSION
            } catch (_: Exception) {
                return AVAILABILITY_FAILED
            }
            try {
                device.start()
            } catch (_: SecurityException) {
                safeRelease(device)
                return AVAILABILITY_PERMISSION
            } catch (_: Exception) {
                safeRelease(device)
                return AVAILABILITY_FAILED
            }
            captureDevice = device
            microphoneOpen = true
            // A delayed reader or dispatcher must never share a queue with the next capture.
            val queue = LinkedBlockingQueue<ByteArray>(MAX_CAPTURE_QUEUE_CHUNKS)
            val dispatcher = Thread({ runCaptureDispatchLoop(device, queue) }, "drover-voice-dispatch").apply {
                isDaemon = true
            }
            val reader = Thread({ runCaptureReadLoop(device, queue) }, "drover-voice-capture").apply {
                isDaemon = true
            }
            captureDispatchThread = dispatcher
            captureReadThread = reader
            dispatcher.start()
            reader.start()
            return AVAILABILITY_OK
        }
    }

    fun closeMicrophone() {
        val threads = synchronized(micLock) {
            if (!microphoneOpen && captureDevice == null) return
            releaseCaptureLocked()
        }
        threads.forEach(::joinQuietly)
    }

    /** Returns the interrupted capture threads, to be joined outside [micLock]. */
    private fun releaseCaptureLocked(): List<Thread> {
        microphoneOpen = false
        val device = captureDevice
        captureDevice = null
        val threads = listOfNotNull(captureReadThread, captureDispatchThread)
        captureReadThread = null
        captureDispatchThread = null
        threads.forEach { it.interrupt() }
        if (device != null) safeRelease(device)
        return threads
    }

    private fun failCapture(device: VoiceCaptureDevice) {
        synchronized(micLock) {
            // A deliberate close ends the read too, and a late one must not touch a newer capture.
            if (captureDevice !== device) return
            releaseCaptureLocked()
            // Reported under the lock, so it is sent before a later close or open can finish.
            try {
                callbacks.onInterruption(true, false)
            } catch (_: Exception) {
                // JS side may be tearing down.
            }
        }
    }

    fun closeAll() {
        closeMicrophone()
        closeSpeaker()
    }

    private fun runCaptureReadLoop(device: VoiceCaptureDevice, captureQueue: LinkedBlockingQueue<ByteArray>) {
        val downsample = device.sampleRate == FALLBACK_CAPTURE_RATE
        val readSize = if (downsample) CHUNK_BYTES * 2 else CHUNK_BYTES
        val buffer = ByteArray(readSize)
        while (captureDevice === device && !Thread.currentThread().isInterrupted) {
            val read = try {
                device.read(buffer, 0, buffer.size)
            } catch (_: Exception) {
                -1
            }
            // AudioRecord reports a failed read as a negative error code.
            if (read < 0) {
                failCapture(device)
                return
            }
            if (captureDevice !== device) return
            if (read == 0) continue
            val pcm = if (downsample) {
                downsample48kTo24kPcm16(buffer, read)
            } else {
                val even = read and 1.inv()
                if (even <= 0) continue
                buffer.copyOf(even)
            }
            if (pcm.isEmpty()) continue
            while (!captureQueue.offer(pcm)) {
                captureQueue.poll()
            }
        }
    }

    private fun runCaptureDispatchLoop(device: VoiceCaptureDevice, captureQueue: LinkedBlockingQueue<ByteArray>) {
        while (captureDevice === device && !Thread.currentThread().isInterrupted) {
            val chunk = try {
                captureQueue.poll(DISPATCH_POLL_MS, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                break
            } ?: continue
            synchronized(micLock) {
                if (captureDevice !== device) return
                try {
                    callbacks.onCapture(chunk)
                } catch (_: Exception) {
                    // Keep draining during JS teardown.
                }
            }
        }
    }

    private fun runPlaybackLoop(device: VoicePlaybackDevice) {
        while (speakerOpen && !Thread.currentThread().isInterrupted) {
            val item = try {
                playbackQueue.poll(PLAYBACK_POLL_MS, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                break
            }
            if (!speakerOpen) break
            if (item != null) {
                if (item.generation != flushGeneration.get()) continue
                var offset = 0
                while (offset < item.pcm.size && speakerOpen && item.generation == flushGeneration.get()) {
                    val written = try {
                        device.write(item.pcm, offset, item.pcm.size - offset)
                    } catch (_: Exception) {
                        -1
                    }
                    if (written <= 0) break
                    offset += written
                }
            }
            maybePublishPlayedMs()
        }
    }

    private fun maybePublishPlayedMs() {
        if (!speakerOpen) return
        val current = playedMs()
        val previous = lastEmittedPlayedMs.get()
        if (current > previous && lastEmittedPlayedMs.compareAndSet(previous, current)) {
            try {
                callbacks.onPlayed(current)
            } catch (_: Exception) {
                // Ignore emission errors during teardown.
            }
        }
    }

    private fun safeHeadFrames(device: VoicePlaybackDevice): Long = try {
        device.playbackHeadFrames().coerceAtLeast(0L)
    } catch (_: Exception) {
        0L
    }

    private fun safeRelease(device: VoiceCaptureDevice) {
        try {
            device.stopAndRelease()
        } catch (_: Exception) {
            // Release is best-effort.
        }
    }

    private fun safeRelease(device: VoicePlaybackDevice) {
        try {
            device.stopAndRelease()
        } catch (_: Exception) {
            // Release is best-effort.
        }
    }

    private fun joinQuietly(thread: Thread?) {
        if (thread == null || thread === Thread.currentThread()) return
        try {
            thread.join(THREAD_JOIN_TIMEOUT_MS)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
    }

    companion object {
        const val SAMPLE_RATE = 24_000
        const val FALLBACK_CAPTURE_RATE = 48_000
        const val BYTES_PER_SAMPLE = 2
        const val FRAME_MS = 20
        const val CHUNK_SAMPLES = SAMPLE_RATE * FRAME_MS / 1000
        const val CHUNK_BYTES = CHUNK_SAMPLES * BYTES_PER_SAMPLE
        const val MAX_CAPTURE_QUEUE_CHUNKS = 200
        const val MAX_PLAYBACK_QUEUE_CHUNKS = 400

        const val AVAILABILITY_OK = "ok"
        const val AVAILABILITY_PERMISSION = "permission"
        const val AVAILABILITY_MISSING = "missing"
        const val AVAILABILITY_FAILED = "failed"

        private const val DISPATCH_POLL_MS = 50L
        private const val PLAYBACK_POLL_MS = 25L
        private const val THREAD_JOIN_TIMEOUT_MS = 250L

        fun framesToMs(frames: Long): Long =
            if (frames <= 0L) 0L else (frames * 1000L) / SAMPLE_RATE.toLong()

        /**
         * Halves 48 kHz mono 16-bit little-endian PCM to 24 kHz by averaging adjacent sample pairs.
         */
        fun downsample48kTo24kPcm16(input: ByteArray, length: Int): ByteArray {
            val safeLength = length.coerceAtMost(input.size)
            val pairCount = safeLength / 4
            if (pairCount <= 0) return ByteArray(0)
            val out = ByteArray(pairCount * 2)
            for (i in 0 until pairCount) {
                val base = i * 4
                val s0 = ((input[base].toInt() and 0xff) or (input[base + 1].toInt() shl 8)).toShort().toInt()
                val s1 = ((input[base + 2].toInt() and 0xff) or (input[base + 3].toInt() shl 8)).toShort().toInt()
                val avg = (s0 + s1) / 2
                out[i * 2] = (avg and 0xff).toByte()
                out[i * 2 + 1] = ((avg shr 8) and 0xff).toByte()
            }
            return out
        }
    }
}
