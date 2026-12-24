package com.forresttechnologies.drover.react

import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * FCM entry point for opt-in Expo push (#1856). Only Firebase binds this service.
 *
 * A message is a generic wake. Only a valid `kind` is read from its data; links, thread
 * ids, and every other field are ignored. Anything that is not a wake is dropped.
 */
class DroverMessagingService : FirebaseMessagingService() {

    // Expo exchanges the FCM registration token, so the token callbacks Firebase deprecated in
    // 25.1.0 in favour of installation-id registration are still the ones this channel needs.
    @Suppress("OVERRIDE_DEPRECATION")
    override fun onNewToken(token: String) {
        // The token is never kept or logged here. JavaScript re-reads it through registerRemote.
        PushWakeHub.shared.rotated()
    }

    override fun onMessageReceived(message: RemoteMessage) {
        val kind = PushWake.kindOf(message.data) ?: return
        // A wake means the watched thread has an outcome. Drop the ongoing run notice.
        getSystemService(NotificationManager::class.java)?.cancel(DroverRunStatusModule.NOTIFICATION_ID)
        showWake(message, kind)
        PushWakeHub.shared.received(kind)
    }

    // The permission is checked through areNotificationsEnabled(), which lint cannot see.
    @SuppressLint("MissingPermission")
    private fun showWake(message: RemoteMessage, kind: String) {
        if (MainActivity.inForeground) return
        val manager = NotificationManagerCompat.from(this)
        if (!manager.areNotificationsEnabled()) return
        ensureChannel()
        val open = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            .putExtra(PushWake.KIND, kind)
        val tap = PendingIntent.getActivity(
            this,
            0,
            open,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val title = PushWake.displayText(
            message.notification?.title ?: message.data["title"],
            getString(R.string.drover_push_default_title),
            TITLE_LIMIT,
        )
        val text = PushWake.displayText(
            message.notification?.body ?: message.data["message"],
            getString(R.string.drover_push_default_text),
            TEXT_LIMIT,
        )
        val notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.droverhand_monochrome)
            .setContentTitle(title)
            .setContentText(text)
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            .setContentIntent(tap)
            .build()
        manager.notify(NOTIFICATION_ID, notification)
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.drover_push_channel_name),
            NotificationManager.IMPORTANCE_HIGH,
        )
        getSystemService(NotificationManager::class.java)?.createNotificationChannel(channel)
    }

    private companion object {
        const val CHANNEL_ID = "drover_wake"
        const val NOTIFICATION_ID = 0x44_57
        const val TITLE_LIMIT = 80
        const val TEXT_LIMIT = 200
    }
}
