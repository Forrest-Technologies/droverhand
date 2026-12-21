package com.forresttechnologies.drover.react

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import com.facebook.react.bridge.Promise
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.bridge.ReactContextBaseJavaModule
import com.facebook.react.bridge.ReactMethod
import com.facebook.react.module.annotations.ReactModule

@ReactModule(name = DroverRunStatusModule.NAME)
class DroverRunStatusModule(
    private val context: ReactApplicationContext,
) : ReactContextBaseJavaModule(context) {
    private val manager = context.getSystemService(NotificationManager::class.java)
    private val status = RunStatus(::post) { manager?.cancel(NOTIFICATION_ID) }

    override fun getName(): String = NAME

    @ReactMethod
    fun show(runId: String, state: String, promise: Promise) =
        update(promise) { status.show(runId, state) }

    @ReactMethod
    fun end(runId: String, promise: Promise) = update(promise) { status.end(runId) }

    @ReactMethod
    fun clear(promise: Promise) = update(promise) { status.clear() }

    private fun update(promise: Promise, action: () -> Unit) {
        try {
            action()
        } catch (_: RuntimeException) {
            promise.reject("RUN_STATUS_FAILED", "Couldn’t update the run notification.")
            return
        }
        promise.resolve(null)
    }

    private fun post(phase: RunPhase): Boolean {
        // Older systems cannot expire an ongoing notice if the process is killed.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O || manager == null) return false
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) return false
        if (!manager.areNotificationsEnabled()) return false

        val channel = NotificationChannel(
            CHANNEL_ID,
            context.getString(R.string.run_status_channel),
            NotificationManager.IMPORTANCE_LOW,
        ).apply { setShowBadge(false) }
        manager.createNotificationChannel(channel)
        if (manager.getNotificationChannel(CHANNEL_ID)?.importance == NotificationManager.IMPORTANCE_NONE) {
            return false
        }

        // A tap carries only a wake kind. MainActivity drops every other extra, and
        // JavaScript opens the inbox through the signed-in openNotification path.
        val open = PendingIntent.getActivity(
            context,
            NOTIFICATION_ID,
            Intent(context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(PushWake.KIND, "wake"),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        fun builder() = Notification.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.droverhand_monochrome)
            .setContentIntent(open)
            .setOnlyAlertOnce(true)
            .setOngoing(true)
            .setCategory(Notification.CATEGORY_STATUS)
            .setTimeoutAfter(TIMEOUT_MS)

        val redacted = builder()
            .setContentTitle(context.getString(R.string.run_status_public))
            .build()
        val (title, text) = when (phase) {
            RunPhase.RUNNING -> R.string.run_status_running to R.string.run_status_follow
            RunPhase.WAITING -> R.string.run_status_waiting to R.string.run_status_review
        }
        val notice = builder()
            .setContentTitle(context.getString(title))
            .setContentText(context.getString(text))
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .setPublicVersion(redacted)
        // The promotion API arrived in 36.1. Android 16.0 shares its major SDK number.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA &&
            Build.VERSION.SDK_INT_FULL >= Build.VERSION_CODES_FULL.BAKLAVA_1
        ) {
            notice.setRequestPromotedOngoing(true)
        }
        manager.notify(NOTIFICATION_ID, notice.build())
        return true
    }

    companion object {
        const val NAME = "DroverRunStatus"
        const val NOTIFICATION_ID = 0x44_52
        private const val CHANNEL_ID = "drover_run_status"
        private const val TIMEOUT_MS = 120_000L
    }
}
