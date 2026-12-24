package com.forresttechnologies.drover.react

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat

/**
 * Connector receiver for installed UnifiedPush distributors. Exported because a
 * distributor delivers here. The engine accepts a broadcast only when the token
 * matches the saved registration, and on Android 14+ when the sender is that
 * distributor. Payload text, keys, and endpoints are never logged.
 */
class UnifiedPushReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent == null) return
        val pending = goAsync()
        Thread {
            try {
                val sender = if (Build.VERSION.SDK_INT >= 34) sentFromPackage else null
                unifiedPushEngine(context)?.receive(intent, sender)
                if (intent.action == UnifiedPushProtocol.MESSAGE) showWake(context)
            } catch (_: Exception) {
                // The type is enough; nothing from the broadcast is written down.
            } finally {
                pending.finish()
            }
        }.start()
    }

    @SuppressLint("MissingPermission")
    private fun showWake(context: Context) {
        if (MainActivity.inForeground) return
        val manager = NotificationManagerCompat.from(context)
        if (!manager.areNotificationsEnabled()) return
        ensureChannel(context)
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(PushWake.KIND, "wake")
        val tap = PendingIntent.getActivity(
            context,
            1,
            open,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.droverhand_monochrome)
            .setContentTitle(context.getString(R.string.drover_push_default_title))
            .setContentText(context.getString(R.string.drover_push_default_text))
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setContentIntent(tap)
            .build()
        manager.notify(NOTIFICATION_ID, notification)
    }

    private fun ensureChannel(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            context.getString(R.string.drover_push_channel_name),
            NotificationManager.IMPORTANCE_HIGH,
        )
        context.getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
    }

    private companion object {
        const val CHANNEL_ID = "drover_wake"
        const val NOTIFICATION_ID = 0x44_58
    }
}
