package com.forresttechnologies.drover.react

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.os.Build
import android.provider.Settings
import androidx.core.content.ContextCompat
import java.io.IOException

/**
 * Android platform audio bridge backed by [AudioRecord], [AudioTrack], [AudioManager],
 * and [AcousticEchoCanceler]. Puts the device in communication mode while call playback
 * is open and routes to a connected headset or else the loudspeaker (never the earpiece),
 * then restores the previous audio state on close.
 */
class AndroidPlatformAudio(
    private val context: Context,
) : VoiceHardwareBridge {

    private val audioManager: AudioManager?
        get() = context.getSystemService(Context.AUDIO_SERVICE) as? AudioManager

    override fun hasMicrophoneHardware(): Boolean {
        if (context.packageManager.hasSystemFeature(PackageManager.FEATURE_MICROPHONE)) return true
        val manager = audioManager ?: return false
        return try {
            manager.getDevices(AudioManager.GET_DEVICES_INPUTS).isNotEmpty()
        } catch (_: Exception) {
            false
        }
    }

    override fun hasMicrophonePermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED

    override fun acousticEchoCancelerAvailable(): Boolean = try {
        AcousticEchoCanceler.isAvailable()
    } catch (_: Throwable) {
        false
    }

    override fun isReducedMotion(): Boolean = try {
        Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
    } catch (_: Throwable) {
        false
    }

    override fun isNarrowLayout(): Boolean {
        val widthDp = context.resources.configuration.smallestScreenWidthDp
        return widthDp <= 0 || widthDp < NARROW_WIDTH_DP
    }

    @SuppressLint("MissingPermission")
    override fun openCapture(): VoiceCaptureDevice {
        if (!hasMicrophonePermission()) throw SecurityException("RECORD_AUDIO permission not granted.")
        val (rate, record) = createAudioRecord(AndroidVoiceEngine.SAMPLE_RATE)
            ?: createAudioRecord(AndroidVoiceEngine.FALLBACK_CAPTURE_RATE)
            ?: throw IOException("AudioRecord could not be initialized.")

        val aec = if (acousticEchoCancelerAvailable()) {
            try {
                AcousticEchoCanceler.create(record.audioSessionId)?.apply {
                    enabled = true
                }
            } catch (_: Throwable) {
                null
            }
        } else {
            null
        }
        val cancelsEcho = aec?.enabled == true
        return AndroidAudioRecordDevice(record = record, sampleRate = rate, aec = aec, cancelsEcho = cancelsEcho)
    }

    override fun openPlayback(onInterruption: (began: Boolean, canResume: Boolean) -> Unit): VoicePlaybackDevice {
        val manager = audioManager ?: throw IOException("AudioManager is unavailable.")
        val minBytes = AudioTrack.getMinBufferSize(
            AndroidVoiceEngine.SAMPLE_RATE,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBytes <= 0) throw IOException("AudioTrack minimum buffer size is invalid.")
        val bufferBytes = maxOf(minBytes, PLAYBACK_MIN_BUFFER_BYTES)

        val attributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        val format = AudioFormat.Builder()
            .setSampleRate(AndroidVoiceEngine.SAMPLE_RATE)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
            .build()

        val track = AudioTrack.Builder()
            .setAudioAttributes(attributes)
            .setAudioFormat(format)
            .setBufferSizeInBytes(bufferBytes)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
        if (track.state != AudioTrack.STATE_INITIALIZED) {
            track.release()
            throw IOException("AudioTrack could not be initialized.")
        }

        val route = CallAudioRoute(manager, attributes, onInterruption)
        try {
            route.activate()
        } catch (ex: Exception) {
            route.restore()
            track.release()
            throw IOException("Call audio route could not be activated.", ex)
        }
        return AndroidAudioTrackDevice(track = track, route = route)
    }

    @SuppressLint("MissingPermission")
    private fun createAudioRecord(sampleRate: Int): Pair<Int, AudioRecord>? {
        val minBytes = AudioRecord.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBytes <= 0) return null
        val targetBytes = (sampleRate / 1000) * AndroidVoiceEngine.BYTES_PER_SAMPLE * CAPTURE_BUFFER_MS
        val bufferBytes = maxOf(minBytes, targetBytes)
        val record = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                bufferBytes,
            )
        } catch (_: IllegalArgumentException) {
            return null
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            return null
        }
        return sampleRate to record
    }

    private class AndroidAudioRecordDevice(
        private val record: AudioRecord,
        override val sampleRate: Int,
        private val aec: AcousticEchoCanceler?,
        override val cancelsEcho: Boolean,
    ) : VoiceCaptureDevice {

        override fun start() {
            record.startRecording()
        }

        override fun read(buffer: ByteArray, offset: Int, length: Int): Int =
            record.read(buffer, offset, length)

        override fun stopAndRelease() {
            try {
                if (record.recordingState == AudioRecord.RECORDSTATE_RECORDING) {
                    record.stop()
                }
            } catch (_: Exception) {
                // Best-effort stop during teardown.
            }
            try {
                aec?.enabled = false
                aec?.release()
            } catch (_: Exception) {
                // Best-effort AEC release.
            }
            try {
                record.release()
            } catch (_: Exception) {
                // Best-effort release.
            }
        }
    }

    private class AndroidAudioTrackDevice(
        private val track: AudioTrack,
        private val route: CallAudioRoute,
    ) : VoicePlaybackDevice {

        override fun start() {
            track.play()
        }

        override fun write(bytes: ByteArray, offset: Int, length: Int): Int =
            track.write(bytes, offset, length, AudioTrack.WRITE_BLOCKING)

        override fun playbackHeadFrames(): Long =
            track.playbackHeadPosition.toLong() and 0xFFFF_FFFFL

        override fun flush() {
            track.pause()
            track.flush()
            track.play()
        }

        override fun stopAndRelease() {
            try {
                track.pause()
                track.flush()
                track.stop()
            } catch (_: Exception) {
                // Best-effort stop.
            }
            try {
                track.release()
            } catch (_: Exception) {
                // Best-effort release.
            }
            route.restore()
        }
    }

    private class CallAudioRoute(
        private val manager: AudioManager,
        private val attributes: AudioAttributes,
        private val onInterruption: (began: Boolean, canResume: Boolean) -> Unit,
    ) {
        private var previousMode: Int = AudioManager.MODE_NORMAL
        private var previousSpeakerphone: Boolean = false
        private var activated = false
        private var focusRequest: AudioFocusRequest? = null

        private val focusListener = AudioManager.OnAudioFocusChangeListener { change ->
            when (change) {
                AudioManager.AUDIOFOCUS_LOSS -> onInterruption(true, false)
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT,
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK,
                -> onInterruption(true, true)
                AudioManager.AUDIOFOCUS_GAIN -> onInterruption(false, true)
            }
        }

        fun activate() {
            previousMode = manager.mode
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) {
                // Deprecated on API 31+, where setCommunicationDevice replaces it.
                @Suppress("DEPRECATION")
                previousSpeakerphone = manager.isSpeakerphoneOn
            }
            requestFocus()
            manager.mode = AudioManager.MODE_IN_COMMUNICATION
            activated = true
            routeToHeadsetOrSpeaker()
        }

        fun restore() {
            if (activated) {
                activated = false
                try {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                        manager.clearCommunicationDevice()
                    } else {
                        // Deprecated on API 31+, only executed on API 24-30.
                        @Suppress("DEPRECATION")
                        manager.isSpeakerphoneOn = previousSpeakerphone
                    }
                } catch (_: Exception) {
                    // Best-effort route restore.
                }
                try {
                    manager.mode = previousMode
                } catch (_: Exception) {
                    // Best-effort mode restore.
                }
            }
            abandonFocus()
        }

        private fun routeToHeadsetOrSpeaker() {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val devices = manager.availableCommunicationDevices
                val chosen = selectCommunicationDevice(devices)
                if (chosen != null) {
                    try {
                        manager.setCommunicationDevice(chosen)
                    } catch (_: Exception) {
                        // Keep communication mode even if the system refuses a specific route.
                    }
                }
                return
            }
            val outputs = manager.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
            val hasHeadset = outputs.any { isHeadsetType(it.type) }
            // Deprecated on API 31+, only executed on API 24-30.
            @Suppress("DEPRECATION")
            manager.isSpeakerphoneOn = !hasHeadset
        }

        private fun requestFocus() {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val built = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                    .setAudioAttributes(attributes)
                    .setOnAudioFocusChangeListener(focusListener)
                    .build()
                focusRequest = built
                manager.requestAudioFocus(built)
            } else {
                // Deprecated on API 26+, only executed on API 24-25.
                @Suppress("DEPRECATION")
                manager.requestAudioFocus(
                    focusListener,
                    AudioManager.STREAM_VOICE_CALL,
                    AudioManager.AUDIOFOCUS_GAIN_TRANSIENT,
                )
            }
        }

        private fun abandonFocus() {
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    focusRequest?.let { manager.abandonAudioFocusRequest(it) }
                    focusRequest = null
                } else {
                    // Deprecated on API 26+, only executed on API 24-25.
                    @Suppress("DEPRECATION")
                    manager.abandonAudioFocus(focusListener)
                }
            } catch (_: Exception) {
                // Best-effort focus cleanup.
            }
        }
    }

    companion object {
        private const val NARROW_WIDTH_DP = 600
        private const val CAPTURE_BUFFER_MS = 100
        private const val PLAYBACK_MIN_BUFFER_BYTES = AndroidVoiceEngine.SAMPLE_RATE * AndroidVoiceEngine.BYTES_PER_SAMPLE / 5

        fun selectCommunicationDevice(devices: List<AudioDeviceInfo>): AudioDeviceInfo? {
            for (type in HEADSET_PRIORITY) {
                val match = devices.firstOrNull { it.type == type }
                if (match != null) return match
            }
            return devices.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
        }

        private fun isHeadsetType(type: Int): Boolean =
            type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
                type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES ||
                type == AudioDeviceInfo.TYPE_USB_HEADSET ||
                (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P && type == AudioDeviceInfo.TYPE_HEARING_AID) ||
                (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && type == AudioDeviceInfo.TYPE_BLE_HEADSET)

        private val HEADSET_PRIORITY: List<Int> = buildList {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                add(AudioDeviceInfo.TYPE_BLE_HEADSET)
            }
            add(AudioDeviceInfo.TYPE_BLUETOOTH_SCO)
            add(AudioDeviceInfo.TYPE_USB_HEADSET)
            add(AudioDeviceInfo.TYPE_WIRED_HEADSET)
            add(AudioDeviceInfo.TYPE_WIRED_HEADPHONES)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                add(AudioDeviceInfo.TYPE_HEARING_AID)
            }
        }
    }
}
