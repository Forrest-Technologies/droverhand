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
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Native half of opt-in UnifiedPush. Constructing this module never lists
 * distributors to the person, never prompts, and never registers. Expo stays
 * on [DroverPushModule].
 */
@ReactModule(name = DroverUnifiedPushModule.NAME)
class DroverUnifiedPushModule(
    private val reactContext: ReactApplicationContext,
    storage: SecureStorageStore,
) : ReactContextBaseJavaModule(reactContext), UnifiedPushWakeListener {

    private val store = PushDeviceStore(reactContext)
    private val engine = UnifiedPushEngine.of(reactContext, storage)
    private val io = Executors.newSingleThreadExecutor()
    private val permissionRequestRunning = AtomicBoolean(false)

    override fun getName(): String = NAME

    override fun initialize() {
        super.initialize()
        UnifiedPushWakeHub.shared.attach(this)
    }

    override fun invalidate() {
        UnifiedPushWakeHub.shared.detach(this)
        io.shutdownNow()
        super.invalidate()
    }

    private fun notificationsEnabled(): Boolean =
        NotificationManagerCompat.from(reactContext).areNotificationsEnabled()

    private fun permissionName(): String =
        PushPermission.name(Build.VERSION.SDK_INT, notificationsEnabled(), store.permissionRequested)

    @ReactMethod
    fun distributors(promise: Promise) {
        io.execute {
            try {
                val list = Arguments.createArray()
                for (distributor in engine.distributors()) {
                    list.pushMap(
                        Arguments.createMap().apply {
                            putString("id", distributor.id)
                            putString("name", distributor.name)
                        },
                    )
                }
                promise.resolve(list)
            } catch (_: RuntimeException) {
                promise.reject("UNIFIEDPUSH_UNAVAILABLE", UNAVAILABLE)
            }
        }
    }

    @ReactMethod
    fun status(promise: Promise) {
        io.execute {
            val saved = engine.current()
            val installed = saved?.distributor?.let { engine.installed(it) } ?: false
            promise.resolve(
                Arguments.createMap().apply {
                    putBoolean("available", true)
                    putString("permission", permissionName())
                    if (saved != null) putString("selected", saved.distributor)
                    putBoolean("installed", installed)
                    if (saved?.endpoint != null) putString("endpoint", saved.endpoint)
                    if (saved?.hasUnreportedEndpoint == true) putBoolean("unreported", true)
                    if (saved?.reported != null) putString("reported", saved.reported)
                },
            )
        }
    }

    @ReactMethod
    fun requestPermission(promise: Promise) {
        if (notificationsEnabled() || Build.VERSION.SDK_INT < PushPermission.RUNTIME_PERMISSION_SDK) {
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
            } catch (_: RuntimeException) {
                permissionRequestRunning.set(false)
                promise.reject("PUSH_PERMISSION_FAILED", "Couldn’t ask for notification permission.")
            }
        }
    }

    @ReactMethod
    fun register(distributor: String, vapid: String, origin: String, userId: String, promise: Promise) {
        if (!notificationsEnabled()) {
            promise.reject("PUSH_PERMISSION_NEEDED", "Allow notifications before registering this device.")
            return
        }
        io.execute {
            try {
                val saved = engine.register(origin, userId, distributor, vapid)
                promise.resolve(
                    Arguments.createMap().apply {
                        putString("endpoint", saved.endpoint)
                        putString("publicKey", saved.publicKey)
                        putString("authSecret", saved.authSecret)
                    },
                )
            } catch (ex: Exception) {
                promise.reject("UNIFIEDPUSH_REGISTER_FAILED", publicFailure(ex))
            }
        }
    }

    @ReactMethod
    fun subscription(promise: Promise) {
        io.execute {
            val saved = engine.current()
            if (saved?.endpoint == null) {
                promise.resolve(null)
                return@execute
            }
            promise.resolve(
                Arguments.createMap().apply {
                    putString("endpoint", saved.endpoint)
                    putString("publicKey", saved.publicKey)
                    putString("authSecret", saved.authSecret)
                },
            )
        }
    }

    @ReactMethod
    fun markReported(endpoint: String, promise: Promise) {
        io.execute {
            engine.markReported(endpoint)
            promise.resolve(null)
        }
    }

    @ReactMethod
    fun unregister(promise: Promise) {
        io.execute {
            try {
                engine.unregister()
                promise.resolve(null)
            } catch (_: RuntimeException) {
                promise.reject("UNIFIEDPUSH_UNREGISTER_FAILED", "Couldn’t turn notifications off.")
            }
        }
    }

    @ReactMethod
    fun pendingWake(promise: Promise) {
        promise.resolve(Arguments.makeNativeMap(UnifiedPushWakeHub.shared.pendingWake()))
    }

    @ReactMethod
    fun clearPendingWake(promise: Promise) {
        UnifiedPushWakeHub.shared.clearPendingWake()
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

    override fun deliverWake(wake: UnifiedPushWake.Wake): Boolean {
        val body: WritableMap = Arguments.createMap().apply {
            putString("kind", wake.kind)
            putString("thread", wake.thread)
            putString("user", wake.user)
        }
        return emit(WAKE_EVENT, body)
    }

    override fun deliverRotated() {
        emit(ROTATED_EVENT, Arguments.createMap())
    }

    override fun deliverGone() {
        emit(GONE_EVENT, Arguments.createMap())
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
            false
        }
    }

    private fun publicFailure(error: Exception): String {
        val message = error.message.orEmpty()
        return when {
            message.contains("distributor", ignoreCase = true) -> message
            message.contains("Sign in") -> message
            else -> "This device could not register for notifications."
        }
    }

    companion object {
        const val NAME = "DroverUnifiedPush"
        const val WAKE_EVENT = "droverUnifiedPushWake"
        const val ROTATED_EVENT = "droverUnifiedPushRotated"
        const val GONE_EVENT = "droverUnifiedPushGone"
        private const val PERMISSION_REQUEST_CODE = 0x44_55
        private const val UNAVAILABLE = "UnifiedPush is not available on this host."
    }
}
