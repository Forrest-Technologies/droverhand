package com.forresttechnologies.drover.companion

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.forresttechnologies.drover.companion.core.ScreenNotification
import java.util.concurrent.atomic.AtomicReference

/**
 * Reads active non-summary notifications when a bot invokes `local.notifications`.
 * Stores nothing and never dismisses, replies to, or snoozes notifications.
 */
class NotificationReader : NotificationListenerService() {
    override fun onListenerConnected() {
        super.onListenerConnected()
        instance.set(this)
        CompanionRuntime.refreshSystemStatus()
    }

    override fun onListenerDisconnected() {
        instance.compareAndSet(this, null)
        CompanionRuntime.refreshSystemStatus()
        super.onListenerDisconnected()
    }

    fun snapshot(): List<ScreenNotification> {
        val active: Array<StatusBarNotification> = try {
            activeNotifications ?: emptyArray()
        } catch (_: Exception) {
            return emptyList()
        }
        val pm = packageManager
        return active.mapNotNull { sbn ->
            val notification = sbn.notification ?: return@mapNotNull null
            if ((notification.flags and Notification.FLAG_GROUP_SUMMARY) != 0) return@mapNotNull null
            val extras = notification.extras
            val title = extras?.getCharSequence(Notification.EXTRA_TITLE)?.toString()
            val bigText = extras?.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString()
            val text = bigText ?: extras?.getCharSequence(Notification.EXTRA_TEXT)?.toString()
            val appLabel = try {
                val info = pm.getApplicationInfo(sbn.packageName, 0)
                pm.getApplicationLabel(info).toString()
            } catch (_: Exception) {
                sbn.packageName
            }
            ScreenNotification(
                packageName = sbn.packageName,
                app = appLabel,
                title = title,
                text = text,
                time = sbn.postTime,
            )
        }
    }

    companion object {
        private val instance = AtomicReference<NotificationReader?>(null)

        fun current(): NotificationReader? = instance.get()

        fun isEnabled(context: Context): Boolean {
            val flat = Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners")
                ?: return false
            val expected = ComponentName(context, NotificationReader::class.java).flattenToString()
            return flat.split(':').any { it.equals(expected, ignoreCase = true) }
        }
    }
}
