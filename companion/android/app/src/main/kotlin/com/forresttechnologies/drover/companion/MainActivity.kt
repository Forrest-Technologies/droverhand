package com.forresttechnologies.drover.companion

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.forresttechnologies.drover.companion.ui.CompanionHomeScaffold
import com.forresttechnologies.drover.companion.ui.PairingScreen
import com.forresttechnologies.drover.companion.ui.theme.CompanionTheme

class MainActivity : ComponentActivity() {

    private val folderPicker = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            CompanionRuntime.setOfferedFolder(uri)
        }
    }

    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        CompanionRuntime.refreshSystemStatus()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        CompanionRuntime.init(applicationContext)

        setContent {
            CompanionTheme {
                val uiState by CompanionRuntime.state.collectAsStateWithLifecycle()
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
                        onOpenNotificationAccessSettings = {
                            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                        },
                        onOpenAppInfo = {
                            startActivity(
                                Intent(
                                    Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                    Uri.fromParts("package", packageName, null),
                                ),
                            )
                        },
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
                        onOpenUpdateUrl = { url ->
                            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                        },
                        onUnpair = { CompanionRuntime.unpair() },
                    )
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        CompanionRuntime.refreshSystemStatus()
    }
}
