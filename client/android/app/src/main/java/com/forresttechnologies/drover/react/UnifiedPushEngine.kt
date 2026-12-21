package com.forresttechnologies.drover.react

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Device half of opt-in UnifiedPush. Launch never calls [register]. The person
 * names the distributor. Secrets stay in [UnifiedPushStore].
 */
class UnifiedPushEngine(
    private val context: Context,
    private val store: UnifiedPushStore,
) {
    private val lock = Any()
    private var pending: CountDownLatch? = null
    private var pendingEndpoint: String? = null
    private var pendingFailure: String? = null

    fun distributors(): List<UnifiedPushProtocol.Distributor> {
        val manager = context.packageManager
        val intent = Intent(UnifiedPushProtocol.REGISTER)
        val found = manager.queryBroadcastReceivers(intent, PackageManager.GET_META_DATA).mapNotNull { receiver ->
            val id = receiver.activityInfo?.packageName ?: return@mapNotNull null
            val label = UnifiedPushProtocol.displayName(
                receiver.loadLabel(manager)?.toString(),
                id,
            )
            UnifiedPushProtocol.Distributor(id, label)
        }
        return UnifiedPushProtocol.installed(found, context.packageName)
    }

    fun installed(distributor: String): Boolean = distributors().any { it.id == distributor }

    fun current(): UnifiedPushRecord? = store.current()

    fun register(origin: String, userId: String, distributor: String, vapid: String): UnifiedPushRecord {
        require(origin.isNotBlank() && userId.isNotBlank()) { "Sign in before continuing." }
        require(UnifiedPushProtocol.isDistributorId(distributor)) { "Choose a notification distributor." }
        require(vapid.isNotBlank() && vapid.length <= 200) { "This app cannot turn notifications on yet." }
        if (!installed(distributor)) throw IllegalStateException("That notification distributor is not installed.")
        val keys = UnifiedPushCrypto.generate()
        val record = UnifiedPushRecord(
            token = keys.token,
            distributor = distributor,
            origin = origin,
            userId = userId,
            privateKey = UnifiedPushCrypto.encode(keys.privateKey),
            publicKey = UnifiedPushCrypto.encode(keys.publicKey),
            authSecret = UnifiedPushCrypto.encode(keys.authSecret),
            endpoint = null,
        )
        val latch = CountDownLatch(1)
        synchronized(lock) {
            store.current()?.let { previous ->
                send(previous, UnifiedPushProtocol.UNREGISTER)
                store.clear(previous.origin, previous.userId)
            }
            store.write(record)
            pending = latch
            pendingEndpoint = null
            pendingFailure = null
        }
        send(record, UnifiedPushProtocol.REGISTER, vapid)
        val finished = latch.await(REGISTER_TIMEOUT_SECONDS, TimeUnit.SECONDS)
        val saved = store.read(origin, userId)
        synchronized(lock) {
            pending = null
        }
        if (!finished || saved?.endpoint == null) {
            unregister()
            throw IllegalStateException(pendingFailure ?: "The notification distributor did not return an address.")
        }
        return saved
    }

    fun unregister(): UnifiedPushRecord? {
        synchronized(lock) {
            val saved = store.current() ?: return null
            store.clear(saved.origin, saved.userId)
            pendingFailure = "The notification distributor could not register this device."
            pending?.countDown()
            pending = null
            send(saved, UnifiedPushProtocol.UNREGISTER)
            return saved
        }
    }

    fun markReported(endpoint: String) {
        synchronized(lock) {
            val saved = store.current() ?: return
            if (saved.endpoint == endpoint) store.write(saved.copy(reported = endpoint))
        }
    }

    fun receive(intent: Intent, sender: String?) {
        val saved = store.current() ?: return
        if (intent.getStringExtra("token") != saved.token) return
        if (!UnifiedPushProtocol.acceptsSender(saved.distributor, sender)) return
        when (intent.action) {
            UnifiedPushProtocol.NEW_ENDPOINT -> receiveEndpoint(saved, intent)
            UnifiedPushProtocol.MESSAGE -> receiveMessage(saved, intent)
            UnifiedPushProtocol.UNREGISTERED, UnifiedPushProtocol.REGISTRATION_FAILED -> receiveGone(saved)
            UnifiedPushProtocol.TEMP_UNAVAILABLE -> Unit
        }
    }

    private fun receiveEndpoint(saved: UnifiedPushRecord, intent: Intent) {
        val endpoint = intent.getStringExtra("endpoint")
        if (!UnifiedPushProtocol.isEndpoint(endpoint)) return
        val updated = saved.copy(
            endpoint = endpoint,
            reported = if (saved.endpoint == null) saved.reported else saved.reported ?: saved.endpoint,
        )
        synchronized(lock) {
            store.write(updated)
            if (pending != null && saved.endpoint == null) {
                pendingEndpoint = endpoint
                pending?.countDown()
            }
        }
        acknowledge(updated, intent)
        if (saved.endpoint != null && saved.endpoint != endpoint) {
            UnifiedPushWakeHub.shared.rotated()
        }
    }

    private fun receiveMessage(saved: UnifiedPushRecord, intent: Intent) {
        acknowledge(saved, intent)
        val payload = intent.getByteArrayExtra("bytesMessage") ?: return
        if (payload.isEmpty() || payload.size > UnifiedPushCrypto.MAX_PAYLOAD_BYTES) return
        val clear = try {
            UnifiedPushCrypto.open(
                payload,
                UnifiedPushCrypto.decode(saved.privateKey),
                UnifiedPushCrypto.decode(saved.publicKey),
                UnifiedPushCrypto.decode(saved.authSecret),
            )
        } catch (_: Exception) {
            return
        }
        val wake = UnifiedPushWake.read(clear, saved.userId) ?: return
        UnifiedPushWakeHub.shared.received(wake)
    }

    private fun receiveGone(saved: UnifiedPushRecord) {
        synchronized(lock) {
            store.clear(saved.origin, saved.userId)
            pendingFailure = "The notification distributor could not register this device."
            pending?.countDown()
            pending = null
        }
        UnifiedPushWakeHub.shared.gone()
    }

    private fun send(saved: UnifiedPushRecord, action: String, vapid: String? = null) {
        val intent = Intent(action).setPackage(saved.distributor).putExtra("token", saved.token)
        if (action == UnifiedPushProtocol.REGISTER) {
            val callback = PendingIntent.getBroadcast(
                context,
                0,
                Intent(context, UnifiedPushReceiver::class.java),
                PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            intent.putExtra("pi", callback)
            intent.putExtra("application", context.packageName)
            intent.putExtra("vapid", vapid)
        }
        sendBroadcast(intent)
    }

    private fun acknowledge(saved: UnifiedPushRecord, received: Intent) {
        val id = received.getStringExtra("id") ?: return
        if (id.isEmpty() || id.length > 100) return
        val intent = Intent(UnifiedPushProtocol.MESSAGE_ACK)
            .setPackage(saved.distributor)
            .putExtra("token", saved.token)
            .putExtra("id", id)
        sendBroadcast(intent)
    }

    private fun sendBroadcast(intent: Intent) {
        if (Build.VERSION.SDK_INT >= 34) {
            val options = android.app.BroadcastOptions.makeBasic().setShareIdentityEnabled(true)
            context.sendBroadcast(intent, null, options.toBundle())
        } else {
            context.sendBroadcast(intent)
        }
    }

    companion object {
        private const val REGISTER_TIMEOUT_SECONDS = 20L

        @Volatile
        private var shared: UnifiedPushEngine? = null

        fun of(context: Context, storage: SecureStorageStore): UnifiedPushEngine {
            val existing = shared
            if (existing != null) return existing
            return synchronized(this) {
                shared ?: UnifiedPushEngine(context.applicationContext, UnifiedPushStore(storage)).also { shared = it }
            }
        }

        fun existing(): UnifiedPushEngine? = shared
    }
}

/** Bound by the application so a distributor broadcast can reach a cold process. */
internal fun unifiedPushEngine(context: Context): UnifiedPushEngine? {
    val application = context.applicationContext as? DroverApplication ?: return null
    return UnifiedPushEngine.of(application, application.secureStorage)
}
