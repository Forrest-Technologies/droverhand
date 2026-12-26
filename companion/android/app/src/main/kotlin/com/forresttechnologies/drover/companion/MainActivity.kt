package com.forresttechnologies.drover.companion

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.core.view.WindowCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.forresttechnologies.drover.companion.core.CompanionAppearance
import com.forresttechnologies.drover.companion.ui.CompanionHomeScaffold
import com.forresttechnologies.drover.companion.ui.PairingScreen
import com.forresttechnologies.drover.companion.ui.theme.CompanionTheme

class MainActivity : ComponentActivity() {

    private val folderPicker = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            CompanionRuntime.setOfferedFolder(uri)
        }
    }

    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (!granted) CompanionRuntime.noteNotificationDenied()
        CompanionRuntime.refreshSystemStatus()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        CompanionRuntime.init(applicationContext)

        setContent {
            val uiState by CompanionRuntime.state.collectAsStateWithLifecycle()
            val darkTheme = when (uiState.settings.appearance) {
                CompanionAppearance.DARK -> true
                CompanionAppearance.LIGHT -> false
                CompanionAppearance.SYSTEM -> isSystemInDarkTheme()
            }
            SideEffect {
                WindowCompat.getInsetsController(window, window.decorView).apply {
                    isAppearanceLightStatusBars = !darkTheme
                    isAppearanceLightNavigationBars = !darkTheme
                }
            }
            CompanionTheme(darkTheme = darkTheme) {
                if (uiState.credential == null || uiState.pendingConfirmation != null) {
                    PairingScreen(
                        state = uiState,
                        onPair = { address, code -> CompanionRuntime.beginPairing(address, code) },
                        onConfirmPair = { CompanionRuntime.confirmPairing() },
                        onDeclinePair = { CompanionRuntime.declinePairing() },
                        onDismissError = { CompanionRuntime.clearError() },
                    )
                } else {
                    CompanionHomeScaffold(
                        state = uiState,
                        onTogglePause = { paused -> CompanionRuntime.setPaused(paused) },
                        onUpdateSettings = { transform -> CompanionRuntime.updateSettings(transform) },
                        onChooseFolder = { folderPicker.launch(null) },
                        onClearFolder = { CompanionRuntime.clearOfferedFolder() },
                        onOpenAccessibilitySettings = {
                            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                        },
                        onOpenSecuritySettings = {
                            startActivity(Intent(Settings.ACTION_SECURITY_SETTINGS))
                        },
                        onOpenBatterySettings = { openBatterySettings() },
                        onOpenNotificationAccessSettings = {
                            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                        },
                        onOpenAppInfo = { openAppInfo() },
                        onOpenShizukuGuide = {
                            startActivity(
                                Intent(
                                    Intent.ACTION_VIEW,
                                    Uri.parse("https://shizuku.rikka.app/guide/setup/"),
                                ),
                            )
                        },
                        onSetUpCellular = { CompanionRuntime.setUpCellular(this) },
                        onPauseCellular = { CompanionRuntime.pauseCellular() },
                        onRequestPostNotifications = {
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                                notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
                            } else {
                                startActivity(
                                    Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
                                        putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
                                    },
                                )
                            }
                        },
                        onOpenNotificationSettings = {
                            startActivity(
                                Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
                                    putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
                                },
                            )
                        },
                        onOpenUpdateUrl = { url ->
                            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                        },
                        onUnpair = { CompanionRuntime.unpair() },
                    )
                }
            }
        }
    }

    /** The list of all apps. Asking for this app alone needs a permission that few apps may have. */
    private fun openBatterySettings() {
        try {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        } catch (_: ActivityNotFoundException) {
            // App info leads to the same choice on a phone without the list.
            openAppInfo()
        }
    }

    private fun openAppInfo() {
        startActivity(
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)),
        )
    }

    override fun onResume() {
        super.onResume()
        CompanionRuntime.refreshSystemStatus()
    }
}
