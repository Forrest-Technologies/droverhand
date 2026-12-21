package com.forresttechnologies.drover.react

import android.Manifest
import android.util.Base64
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.LifecycleEventListener
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.UiThreadUtil
import com.facebook.react.module.annotations.ReactModule
import com.facebook.react.modules.core.DeviceEventManagerModule
import com.facebook.react.modules.core.PermissionAwareActivity
import com.facebook.react.modules.core.PermissionListener
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Native Android voice capture and playback bridge (#1848).
 * Constructing or initializing this module never prompts for microphone permission and never
 * opens AudioRecord, AudioTrack, or communication mode. Only [requestMicrophone] asks for
 * RECORD_AUDIO after an explicit call start. Live-avatar JPEGs are decoded into
 * [AndroidAvatarStore] for the registered [DroverLiveAvatar] view.
 */
@ReactModule(name = DroverVoiceModule.NAME)
class DroverVoiceModule(
    private val reactContext: ReactApplicationContext,
) : ReactContextBaseJavaModule(reactContext), LifecycleEventListener {

    private val controlExecutor = Executors.newSingleThreadExecutor()
    private val decodeExecutor = Executors.newSingleThreadExecutor()
    private val permissionRequestRunning = AtomicBoolean(false)
    private val hardware = AndroidPlatformAudio(reactContext)
    private val engine = AndroidVoiceEngine(
        hardware = hardware,
        callbacks = object : VoiceCallbacks {
            override fun onCapture(pcm: ByteArray) {
                emitEvent(CAPTURE_EVENT, Base64.encodeToString(pcm, Base64.NO_WRAP))
            }

            override fun onPlayed(playedMs: Long) {
                emitEvent(PLAYED_EVENT, playedMs.toDouble())
            }

            override fun onInterruption(began: Boolean, canResume: Boolean) {
                val map = Arguments.createMap().apply {
                    putBoolean("began", began)
                    putBoolean("canResume", canResume)
                }
                emitEvent(INTERRUPTION_EVENT, map)
            }
        },
    )

    override fun getName(): String = NAME

    override fun initialize() {
        super.initialize()
        reactContext.addLifecycleEventListener(this)
    }

    override fun invalidate() {
        reactContext.removeLifecycleEventListener(this)
        engine.closeAll()
        AndroidAvatarStore.shared.showStill()
        controlExecutor.shutdownNow()
        decodeExecutor.shutdownNow()
        super.invalidate()
    }

    override fun onHostResume() {
        // Call lifecycle stays owned by the shared call session.
    }

    override fun onHostPause() {
        // ConversationCall handles background hangup; onHostDestroy guarantees final cleanup.
    }

    override fun onHostDestroy() {
        engine.closeAll()
        AndroidAvatarStore.shared.showStill()
    }

    @ReactMethod
    fun snapshot(promise: Promise) {
        controlExecutor.execute {
            val current = engine.snapshot()
            val map = Arguments.createMap().apply {
                putString("availability", current.availability)
                putBoolean("cancelsEcho", current.cancelsEcho)
                putBoolean("reducedMotion", current.reducedMotion)
                putBoolean("narrow", current.narrow)
                putDouble("playedMs", current.playedMs.toDouble())
                putBoolean("speakerOpen", current.speakerOpen)
                putBoolean("microphoneOpen", current.microphoneOpen)
            }
            promise.resolve(map)
        }
    }

    @ReactMethod
    fun requestMicrophone(promise: Promise) {
        if (!hardware.hasMicrophoneHardware()) {
            promise.resolve(AndroidVoiceEngine.AVAILABILITY_MISSING)
            return
        }
        if (hardware.hasMicrophonePermission()) {
            promise.resolve(AndroidVoiceEngine.AVAILABILITY_OK)
            return
        }
        if (!permissionRequestRunning.compareAndSet(false, true)) {
            promise.reject("VOICE_BUSY", "A microphone permission request is already open.")
            return
        }
        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity as? PermissionAwareActivity
            if (activity == null) {
                permissionRequestRunning.set(false)
                promise.resolve(AndroidVoiceEngine.AVAILABILITY_PERMISSION)
                return@runOnUiThread
            }
            try {
                activity.requestPermissions(
                    arrayOf(Manifest.permission.RECORD_AUDIO),
                    PERMISSION_REQUEST_CODE,
                    PermissionListener { requestCode, _, _ ->
                        if (requestCode != PERMISSION_REQUEST_CODE) return@PermissionListener false
                        permissionRequestRunning.set(false)
                        promise.resolve(engine.availability())
                        true
                    },
                )
            } catch (_: RuntimeException) {
                permissionRequestRunning.set(false)
                promise.resolve(AndroidVoiceEngine.AVAILABILITY_FAILED)
            }
        }
    }

    @ReactMethod
    fun openSpeaker(promise: Promise) {
        controlExecutor.execute {
            try {
                engine.openSpeaker()
                promise.resolve(null)
            } catch (_: Exception) {
                promise.reject("VOICE_SPEAKER_FAILED", "Android playback could not be opened.")
            }
        }
    }

    @ReactMethod
    fun decodeSpeech(audioBase64: String, contentType: String, promise: Promise) {
        decodeExecutor.execute {
            try {
                val audio = Base64.decode(audioBase64, Base64.DEFAULT)
                val pcm = AndroidSpeechDecode.decode(audio, contentType)
                promise.resolve(Base64.encodeToString(pcm, Base64.NO_WRAP))
            } catch (_: Exception) {
                promise.reject("SPEECH_DECODE", "This audio could not be played.")
            }
        }
    }

    @ReactMethod
    fun enqueue(pcmBase64: String) {
        if (pcmBase64.isEmpty()) return
        val bytes = try {
            Base64.decode(pcmBase64, Base64.DEFAULT)
        } catch (_: IllegalArgumentException) {
            return
        }
        engine.enqueue(bytes)
    }

    @ReactMethod
    fun flush() {
        engine.flush()
    }

    @ReactMethod
    fun closeSpeaker() {
        controlExecutor.execute {
            engine.closeSpeaker()
        }
    }

    @ReactMethod
    fun openMicrophone(promise: Promise) {
        controlExecutor.execute {
            promise.resolve(engine.openMicrophone())
        }
    }

    @ReactMethod
    fun closeMicrophone() {
        controlExecutor.execute {
            engine.closeMicrophone()
        }
    }

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun showStill(): Boolean {
        AndroidAvatarStore.shared.showStill()
        return true
    }

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun showStalled(): Boolean {
        AndroidAvatarStore.shared.showStalled()
        return true
    }

    @ReactMethod(isBlockingSynchronousMethod = true)
    fun showLive(jpegBase64: String?, answer: Double?, audioMs: Double?): Boolean {
        if (jpegBase64.isNullOrEmpty()) return false
        val jpeg = try {
            Base64.decode(jpegBase64, Base64.DEFAULT)
        } catch (_: IllegalArgumentException) {
            return false
        }
        // Timing is applied by the shared host before this decode. The store keeps the picture.
        return AndroidAvatarStore.shared.showLiveJpeg(jpeg)
    }

    @ReactMethod
    fun addListener(@Suppress("UNUSED_PARAMETER") eventName: String) {
        // Required by NativeEventEmitter contract.
    }

    @ReactMethod
    fun removeListeners(@Suppress("UNUSED_PARAMETER") count: Int) {
        // Required by NativeEventEmitter contract.
    }

    private fun emitEvent(name: String, payload: Any?) {
        if (!reactContext.hasActiveReactInstance()) return
        try {
            reactContext
                .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
                .emit(name, payload)
        } catch (_: RuntimeException) {
            // Host may be tearing down during lifecycle transitions.
        }
    }

    companion object {
        const val NAME = "DroverVoice"
        const val CAPTURE_EVENT = "droverVoiceCapture"
        const val PLAYED_EVENT = "droverVoicePlayed"
        const val INTERRUPTION_EVENT = "droverVoiceInterruption"
        private const val PERMISSION_REQUEST_CODE = 0x44_56
    }
}
