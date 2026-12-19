package com.forresttechnologies.drover.companion

import android.content.Context
import android.content.pm.PackageManager
import rikka.shizuku.Shizuku

/**
 * Reports Shizuku & cellular call-bridging readiness for the Diagnostics / Setup UI.
 * The underlying telephony & audio bridge lives in `com.forresttechnologies.drover.companion.cellular.*`.
 */
object CellularBridge {
    enum class ShizukuStatus {
        NOT_INSTALLED,
        NOT_RUNNING,
        PERMISSION_NEEDED,
        READY,
    }

    fun status(context: Context): ShizukuStatus {
        val installed = try {
            context.packageManager.getPackageInfo("moe.shizuku.privileged.api", 0)
            true
        } catch (_: Exception) {
            false
        }
        if (!installed) return ShizukuStatus.NOT_INSTALLED
        val alive = try {
            Shizuku.pingBinder()
        } catch (_: Exception) {
            false
        }
        if (!alive) return ShizukuStatus.NOT_RUNNING
        val granted = try {
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
        } catch (_: Exception) {
            false
        }
        return if (granted) ShizukuStatus.READY else ShizukuStatus.PERMISSION_NEEDED
    }
}
