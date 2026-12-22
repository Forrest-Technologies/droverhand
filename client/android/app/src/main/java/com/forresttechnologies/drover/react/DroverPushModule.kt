package com.forresttechnologies.drover.react

import android.Manifest
import android.os.Build
import androidx.core.app.NotificationManagerCompat
import com.facebook.react.bridge.Arguments
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.bridge.UiThreadUtil
import com.facebook.react.bridge.WritableMap
import com.facebook.react.module.annotations.ReactModule
import com.facebook.react.modules.core.DeviceEventManagerModule
import com.facebook.react.modules.core.PermissionAwareActivity
import com.facebook.react.modules.core.PermissionListener
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Native half of opt-in Expo push (#1856). The shared client reads `projectId`, asks for
 * `status`, and only after the person turns notifications on calls `requestPermission` and
 * `registerRemote`. Constructing this module never prompts and never contacts Firebase.
 * [config] is null on every build that did not opt in, which keeps every method unavailable.
 */
@ReactModule(name = DroverPushModule.NAME)
class DroverPushModule(
    private val reactContext: ReactApplicationContext,
    private val config: PushConfig?,
    private val hub: PushWakeHub,
) : ReactContextBaseJavaModule(reactContext), PushWakeListener {

    private val store = PushDeviceStore(reactContext)
    private val permissionRequestRunning = AtomicBoolean(false)

    override fun getName(): String = NAME

    override fun getConstants(): Map<String, Any> =
        mapOf("projectId" to (config?.expoProjectId ?: ""))

    override fun initialize() {
        super.initialize()
        hub.attach(this)
    }

    override fun invalidate() {
        hub.detach(this)
        super.invalidate()
    }

    private val available: Boolean
        get() = config != null && PushFirebase.isReady

    private fun notificationsEnabled(): Boolean =
        NotificationManagerCompat.from(reactContext).areNotificationsEnabled()

    private fun permissionName(): String =
        PushPermission.name(Build.VERSION.SDK_INT, notificationsEnabled(), store.permissionRequested)

    @ReactMethod
    fun createInstallationId(promise: Promise) {
        promise.resolve(UUID.randomUUID().toString())
    }

    @ReactMethod
    fun status(promise: Promise) {
        val map = Arguments.createMap().apply {
            putBoolean("available", available)
            putString("permission", if (available) permissionName() else "unavailable")
            putString("applicationId", reactContext.packageName)
            putString("deviceId", store.deviceId())
            putBoolean("development", BuildConfig.DEBUG)
            if (!available) putString("reason", UNAVAILABLE)
        }
        promise.resolve(map)
    }

    @ReactMethod
    fun requestPermission(promise: Promise) {
        if (!available) {
            promise.reject("PUSH_UNAVAILABLE", UNAVAILABLE)
            return
        }
        if (notificationsEnabled() || Build.VERSION.SDK_INT < PushPermission.RUNTIME_PERMISSION_SDK) {
            // Already on, or an Android release with no runtime prompt: nothing to ask.
            promise.resolve(permissionResult())
            return
        }
        if (!permissionRequestRunning.compareAndSet(false, true)) {
            promise.reject("PUSH_BUSY", "A notification permission request is already open.")
            return
        }
        UiThreadUtil.runOnUiThread {
            val activity = reactContext.currentActivity as? PermissionAwareActivity
            if (activity == null) {
                permissionRequestRunning.set(false)
                promise.reject("PUSH_NO_ACTIVITY", "No active Android window to ask for notifications.")
                return@runOnUiThread
            }
            store.markPermissionRequested()
            try {
                activity.requestPermissions(
                    arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                    PERMISSION_REQUEST_CODE,
                    PermissionListener { requestCode, _, _ ->
                        if (requestCode != PERMISSION_REQUEST_CODE) return@PermissionListener false
                        permissionRequestRunning.set(false)
                        promise.resolve(permissionResult())
                        true
                    },
                )
            } catch (ex: RuntimeException) {
                permissionRequestRunning.set(false)
                promise.reject("PUSH_PERMISSION_FAILED", "Couldn’t ask for notification permission.", ex)
            }
        }
    }

    @ReactMethod
    fun registerRemote(promise: Promise) {
        if (!available) {
            promise.reject("PUSH_UNAVAILABLE", UNAVAILABLE)
            return
        }
        if (!notificationsEnabled()) {
            promise.reject("PUSH_PERMISSION_NEEDED", "Allow notifications before registering this device.")
            return
        }
        PushFirebase.fetchToken { token ->
            if (token == null) {
                promise.reject("PUSH_REGISTER_FAILED", "This device could not register for notifications.")
                return@fetchToken
            }
            promise.resolve(
                Arguments.createMap().apply {
                    putString("type", "android")
                    putString("deviceToken", token)
                    putString("applicationId", reactContext.packageName)
                    putString("deviceId", store.deviceId())
                    putBoolean("development", BuildConfig.DEBUG)
                },
            )
        }
    }

    @ReactMethod
    fun pendingWake(promise: Promise) {
        promise.resolve(Arguments.makeNativeMap(hub.pendingWake()))
    }

    @ReactMethod
    fun clearPendingWake(promise: Promise) {
        hub.clearPendingWake()
        promise.resolve(null)
    }

    @ReactMethod
    fun addListener(@Suppress("UNUSED_PARAMETER") eventName: String) {
        // Required by NativeEventEmitter contract.
    }

    @ReactMethod
    fun removeListeners(@Suppress("UNUSED_PARAMETER") count: Int) {
        // Required by NativeEventEmitter contract.
    }

    override fun deliverWake(kind: String): Boolean {
        val body: WritableMap = Arguments.createMap().apply { putString(PushWake.KIND, kind) }
        return emit(WAKE_EVENT, body)
    }

    override fun deliverRotated() {
        emit(ROTATED_EVENT, Arguments.createMap())
    }

    private fun permissionResult(): WritableMap {
        val permission = permissionName()
        return Arguments.createMap().apply {
            putString("permission", permission)
            putBoolean("granted", permission == PushPermission.GRANTED)
        }
    }

    private fun emit(name: String, payload: WritableMap): Boolean {
        if (!reactContext.hasActiveReactInstance()) return false
        return try {
            reactContext
                .getJSModule(DeviceEventManagerModule.RCTDeviceEventEmitter::class.java)
                .emit(name, payload)
            true
        } catch (_: RuntimeException) {
            // Host may be tearing down during lifecycle transitions.
            false
        }
    }

    companion object {
        const val NAME = "DroverPush"
        const val WAKE_EVENT = "droverPushWake"
        const val ROTATED_EVENT = "droverPushRotated"
        private const val PERMISSION_REQUEST_CODE = 0x44_50
        private const val UNAVAILABLE = "Push is not available on this development host."
    }
}
