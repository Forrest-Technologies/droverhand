package com.forresttechnologies.drover.companion

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

class ScreenActionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            ScreenNotices.ACTION_PAUSE -> CompanionRuntime.setPaused(true)
            ScreenNotices.ACTION_RESUME -> CompanionRuntime.setPaused(false)
            ScreenNotices.ACTION_DISMISS -> {
                val id = intent.getStringExtra(ScreenNotices.EXTRA_CONVERSATION_ID) ?: return
                ScreenNotices.dismiss(id)
            }
            ScreenNotices.ACTION_CONSENT_ALLOW -> {
                val id = intent.getStringExtra(ScreenNotices.EXTRA_CONVERSATION_ID) ?: return
                ScreenNotices.resolveConsent(context, id, allowed = true)
            }
            ScreenNotices.ACTION_CONSENT_DENY -> {
                val id = intent.getStringExtra(ScreenNotices.EXTRA_CONVERSATION_ID) ?: return
                ScreenNotices.resolveConsent(context, id, allowed = false)
            }
        }
    }
}

/**
 * Manages the ongoing status notification (Pause / Resume) and the per-conversation
 * approval prompt ("Allow" / "Don't allow") with a 60-second response window.
 */
object ScreenNotices {
    private const val CHANNEL_STATUS = "drover_companion_status"
    private const val CHANNEL_CONSENT = "drover_companion_consent"
    private const val NOTIFICATION_STATUS_ID = 4101
    private const val NOTIFICATION_CONSENT_ID = 4102
    private const val NOTIFICATION_RESUME_ID = 4103

    const val ACTION_PAUSE = "com.forresttechnologies.drover.companion.ACTION_PAUSE"
    const val ACTION_RESUME = "com.forresttechnologies.drover.companion.ACTION_RESUME"
    const val ACTION_DISMISS = "com.forresttechnologies.drover.companion.ACTION_DISMISS"
    const val ACTION_CONSENT_ALLOW = "com.forresttechnologies.drover.companion.ACTION_CONSENT_ALLOW"
    const val ACTION_CONSENT_DENY = "com.forresttechnologies.drover.companion.ACTION_CONSENT_DENY"
    const val EXTRA_CONVERSATION_ID = "conversation_id"

    private val decisions = ConcurrentHashMap<String, Boolean>()
    private val pending = ConcurrentHashMap<String, CompletableDeferred<Boolean>>()

    fun ensureChannels(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        val statusChannel = NotificationChannel(
            CHANNEL_STATUS,
            "Screen status",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "Shows when bots can use this phone's screen and lets you pause at any time."
            setShowBadge(false)
        }
        val consentChannel = NotificationChannel(
            CHANNEL_CONSENT,
            "Bot permission requests",
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            description = "Asks for your yes before a bot uses this phone in a conversation."
        }
        manager.createNotificationChannel(statusChannel)
        manager.createNotificationChannel(consentChannel)
    }

    /** True only when Stop and the consent question can actually reach the person. */
    fun notificationsReady(context: Context): Boolean {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return false
        if (!manager.areNotificationsEnabled()) return false
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return false
        }
        val status = manager.getNotificationChannel(CHANNEL_STATUS)?.importance
        val consent = manager.getNotificationChannel(CHANNEL_CONSENT)?.importance
        return status != null && status != NotificationManager.IMPORTANCE_NONE &&
            consent != null && consent != NotificationManager.IMPORTANCE_NONE
    }

    fun showStatus(
        context: Context,
        paused: Boolean,
        activeLabel: String?,
        requestedWhilePaused: Boolean = false,
    ) {
        ensureChannels(context)
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        val openIntent = PendingIntent.getActivity(
            context,
            0,
            Intent(context, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val actionIntent = PendingIntent.getBroadcast(
            context,
            if (paused) 2 else 1,
            Intent(context, ScreenActionReceiver::class.java).setAction(
                if (paused) ACTION_RESUME else ACTION_PAUSE,
            ),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val title = when {
            paused -> "Paused. No bot can use this screen."
            !activeLabel.isNullOrBlank() -> activeLabel
            else -> "Bots you allow can use this screen."
        }
        val reminder = paused && requestedWhilePaused
        val channel = if (reminder) CHANNEL_CONSENT else CHANNEL_STATUS
        val notification: Notification = NotificationCompat.Builder(context, channel)
            .apply {
                if (reminder) setContentText("A bot requested access. Resume, then ask it to try again.")
            }
            .setSmallIcon(R.drawable.droverhand_monochrome)
            .setContentTitle(title)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .addAction(0, if (paused) "Resume" else "Stop", actionIntent)
            .build()
        manager.cancel(if (reminder) NOTIFICATION_STATUS_ID else NOTIFICATION_RESUME_ID)
        manager.notify(if (reminder) NOTIFICATION_RESUME_ID else NOTIFICATION_STATUS_ID, notification)
    }

    fun clearStatus(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        manager.cancel(NOTIFICATION_STATUS_ID)
        manager.cancel(NOTIFICATION_RESUME_ID)
    }

    fun decision(conversationId: String): Boolean? = decisions[conversationId]

    suspend fun requestConsent(
        context: Context,
        conversationId: String,
        botName: String,
        phoneName: String,
    ): Boolean {
        if (conversationId.isBlank()) return false
        decisions[conversationId]?.let { return it }
        ensureChannels(context)
        val manager = context.getSystemService(NotificationManager::class.java) ?: return false
        val deferred = CompletableDeferred<Boolean>()
        if (pending.putIfAbsent(conversationId, deferred) != null) return false
        return try {
            val allowIntent = PendingIntent.getBroadcast(
                context,
                10,
                Intent(context, ScreenActionReceiver::class.java)
                    .setAction(ACTION_CONSENT_ALLOW)
                    .putExtra(EXTRA_CONVERSATION_ID, conversationId),
                PendingIntent.FLAG_CANCEL_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val denyIntent = PendingIntent.getBroadcast(
                context,
                11,
                Intent(context, ScreenActionReceiver::class.java)
                    .setAction(ACTION_CONSENT_DENY)
                    .putExtra(EXTRA_CONVERSATION_ID, conversationId),
                PendingIntent.FLAG_CANCEL_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val dismissIntent = PendingIntent.getBroadcast(
                context,
                12,
                Intent(context, ScreenActionReceiver::class.java)
                    .setAction(ACTION_DISMISS)
                    .putExtra(EXTRA_CONVERSATION_ID, conversationId),
                PendingIntent.FLAG_CANCEL_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val notice = NotificationCompat.Builder(context, CHANNEL_CONSENT)
                .setSmallIcon(R.drawable.droverhand_monochrome)
                .setContentTitle("$botName needs your yes to use $phoneName.")
                .setContentText("Allow lasts for this conversation. Don't allow stops it.")
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setDeleteIntent(dismissIntent)
                .setTimeoutAfter(60_000L)
                .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                .addAction(0, "Allow", allowIntent)
                .addAction(0, "Don't allow", denyIntent)
                .build()
            manager.notify(NOTIFICATION_CONSENT_ID, notice)
            withTimeoutOrNull(60_000L) { deferred.await() } ?: false
        } finally {
            pending.remove(conversationId, deferred)
            manager.cancel(NOTIFICATION_CONSENT_ID)
        }
    }

    fun dismiss(conversationId: String) {
        // Swiping away a request declines this action only. A later action can ask again.
        pending.remove(conversationId)?.complete(false)
    }

    fun resolveConsent(context: Context, conversationId: String, allowed: Boolean) {
        val deferred = pending.remove(conversationId) ?: return
        decisions[conversationId] = allowed
        deferred.complete(allowed)
        val manager = context.getSystemService(NotificationManager::class.java)
        manager?.cancel(NOTIFICATION_CONSENT_ID)
    }

    /** Cancel a consent prompt that no longer belongs to a live action. */
    fun clearConsent(context: Context) {
        pending.keys.toList().forEach { pending.remove(it)?.complete(false) }
        val manager = context.getSystemService(NotificationManager::class.java)
        manager?.cancel(NOTIFICATION_CONSENT_ID)
    }

    fun resetDecisions() {
        decisions.clear()
        pending.values.forEach { it.complete(false) }
        pending.clear()
    }
}
