package com.forresttechnologies.drover.react

import android.content.Context
import java.util.Locale
import java.util.UUID

/**
 * Per-install push state: the device id Expo expects, and whether the person has been
 * asked for notification permission. Not secret; excluded from backup like every other
 * preference file.
 */
class PushDeviceStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    /** A random install UUID, lowercase, generated on first use. */
    fun deviceId(): String {
        val existing = prefs.getString(DEVICE_ID, null)
        if (existing != null && runCatching { UUID.fromString(existing) }.isSuccess) return existing
        val created = UUID.randomUUID().toString().lowercase(Locale.ROOT)
        prefs.edit().putString(DEVICE_ID, created).apply()
        return created
    }

    val permissionRequested: Boolean
        get() = prefs.getBoolean(PERMISSION_REQUESTED, false)

    fun markPermissionRequested() {
        prefs.edit().putBoolean(PERMISSION_REQUESTED, true).apply()
    }

    private companion object {
        const val PREFS_NAME = "drover_push_v1"
        const val DEVICE_ID = "deviceId"
        const val PERMISSION_REQUESTED = "permissionRequested"
    }
}
