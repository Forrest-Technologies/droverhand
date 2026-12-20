package com.forresttechnologies.drover.companion.ui

import android.os.Build
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.forresttechnologies.drover.companion.BuildConfig
import com.forresttechnologies.drover.companion.CellularBridge
import com.forresttechnologies.drover.companion.CompanionUiState
import com.forresttechnologies.drover.companion.core.ConnectorLoop
import com.forresttechnologies.drover.companion.core.CompanionAppearance
import com.forresttechnologies.drover.companion.core.PhoneGuide
import com.forresttechnologies.drover.companion.core.PhoneSettings
import com.forresttechnologies.drover.companion.ui.theme.CompanionTheme
import com.forresttechnologies.drover.companion.ui.theme.LocalCompanionColors
import com.forresttechnologies.drover.companion.ui.theme.MachineText

/**
 * The companion has one job at rest: keep this phone offered only while the person
 * means it. Everything below the status answers "what is missing" and "what may a
 * bot do", in that order. There is no tab bar; the phone is a single screen.
 */
@Composable
fun CompanionHomeScaffold(
    state: CompanionUiState,
    onTogglePause: (Boolean) -> Unit,
    onUpdateSettings: ((PhoneSettings) -> PhoneSettings) -> Unit,
    onChooseFolder: () -> Unit,
    onClearFolder: () -> Unit,
    onOpenAccessibilitySettings: () -> Unit,
    onOpenNotificationAccessSettings: () -> Unit,
    onRequestPostNotifications: () -> Unit,
    onOpenNotificationSettings: () -> Unit,
    onOpenAppInfo: () -> Unit,
    onOpenShizukuGuide: () -> Unit,
    onSetUpCellular: () -> Unit,
    onPauseCellular: () -> Unit,
    onOpenUpdateUrl: (String) -> Unit,
    onUnpair: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    var showUnpairDialog by rememberSaveable { mutableStateOf(false) }

    Scaffold(
        containerColor = colors.base,
        topBar = { CompanionTopBar() },
    ) { innerPadding ->
        BoxWithConstraints(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            val wide = maxWidth >= 700.dp
            Column(
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .widthIn(max = 760.dp)
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 20.dp)
                    .padding(bottom = 32.dp),
                verticalArrangement = Arrangement.spacedBy(24.dp),
            ) {
                StatusHero(
                    state = state,
                    onTogglePause = onTogglePause,
                )

                state.updateAvailable?.let { update ->
                    UpdateCard(
                        version = update.version,
                        onDownload = { onOpenUpdateUrl(update.downloadUrl) },
                    )
                }

                if (wide) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(24.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(24.dp),
                        ) {
                            SetupSection(
                                state = state,
                                onOpenAccessibilitySettings = onOpenAccessibilitySettings,
                                onOpenNotificationAccessSettings = onOpenNotificationAccessSettings,
                                onRequestPostNotifications = onRequestPostNotifications,
                                onOpenNotificationSettings = onOpenNotificationSettings,
                                onOpenAppInfo = onOpenAppInfo,
                            )
                            FolderSection(
                                state = state,
                                onChooseFolder = onChooseFolder,
                                onClearFolder = onClearFolder,
                            )
                        }
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(24.dp),
                        ) {
                            SafeguardsSection(
                                settings = state.settings,
                                onUpdateSettings = onUpdateSettings,
                            )
                            AllowedAppsSection(
                                settings = state.settings,
                                onUpdateSettings = onUpdateSettings,
                            )
                            AppearanceSection(
                                settings = state.settings,
                                onUpdateSettings = onUpdateSettings,
                            )
                            SimCallingSection(
                                state = state,
                                onSetUpCellular = onSetUpCellular,
                                onPauseCellular = onPauseCellular,
                                onOpenShizukuGuide = onOpenShizukuGuide,
                            )
                            ThisPhoneSection(
                                state = state,
                                onRequestUnpair = { showUnpairDialog = true },
                            )
                        }
                    }
                } else {
                    SetupSection(
                        state = state,
                        onOpenAccessibilitySettings = onOpenAccessibilitySettings,
                        onOpenNotificationAccessSettings = onOpenNotificationAccessSettings,
                        onRequestPostNotifications = onRequestPostNotifications,
                        onOpenNotificationSettings = onOpenNotificationSettings,
                        onOpenAppInfo = onOpenAppInfo,
                    )
                    FolderSection(
                        state = state,
                        onChooseFolder = onChooseFolder,
                        onClearFolder = onClearFolder,
                    )
                    SafeguardsSection(
                        settings = state.settings,
                        onUpdateSettings = onUpdateSettings,
                    )
                    AllowedAppsSection(
                        settings = state.settings,
                        onUpdateSettings = onUpdateSettings,
                    )
                    AppearanceSection(
                        settings = state.settings,
                        onUpdateSettings = onUpdateSettings,
                    )
                    SimCallingSection(
                        state = state,
                        onSetUpCellular = onSetUpCellular,
                        onPauseCellular = onPauseCellular,
                        onOpenShizukuGuide = onOpenShizukuGuide,
                    )
                    ThisPhoneSection(
                        state = state,
                        onRequestUnpair = { showUnpairDialog = true },
                    )
                }
            }
        }
    }

    if (showUnpairDialog && state.credential != null) {
        val colors = LocalCompanionColors.current
        AlertDialog(
            onDismissRequest = { showUnpairDialog = false },
            containerColor = colors.panel,
            shape = MaterialTheme.shapes.large,
            titleContentColor = colors.textPrimary,
            textContentColor = colors.textSecondary,
            title = { Text("Unpair this phone?") },
            text = {
                Text(
                    "This removes the phone from this app and asks the server to remove it. " +
                        "If the server cannot be reached, remove it from the Computers page.",
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showUnpairDialog = false
                        onUnpair()
                    },
                    shape = MaterialTheme.shapes.small,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = colors.danger,
                        contentColor = colors.base,
                    ),
                ) {
                    Text("Unpair phone")
                }
            },
            dismissButton = {
                TextButton(onClick = { showUnpairDialog = false }) {
                    Text("Cancel")
                }
            },
        )
    }
}

private data class Hero(
    val badge: String,
    val color: Color,
    val title: String,
    val detail: String,
    val live: Boolean,
    val action: (() -> Unit)?,
    val actionLabel: String,
)

@Composable
private fun StatusHero(
    state: CompanionUiState,
    onTogglePause: (Boolean) -> Unit,
) {
    val colors = LocalCompanionColors.current
    val credential = state.credential
    val live = state.activeBotLabel != null && !state.paused
    val setupSteps = listOf(!state.accessibilityEnabled, !state.notificationsReady).count { it }
    val status = when {
        setupSteps > 0 -> Hero(
            badge = "Setup needed",
            color = colors.warn,
            title = "Finish setting up this phone",
            detail = "$setupSteps step${if (setupSteps == 1) "" else "s"} left. The setup list below says what to do.",
            live = false,
            action = null,
            actionLabel = "",
        )
        state.paused -> Hero(
            badge = "Paused",
            color = colors.warn,
            title = "No bot can use this screen",
            detail = "Resume when you are ready.",
            live = false,
            action = { onTogglePause(false) },
            actionLabel = "Resume",
        )
        live -> Hero(
            badge = "Live",
            color = colors.ion,
            title = "A bot is using this screen",
            detail = "Touch the screen or pause to stop the current action.",
            live = true,
            action = { onTogglePause(true) },
            actionLabel = "Pause",
        )
        state.connectionStatus is ConnectorLoop.ConnectionStatus.Connected -> Hero(
            badge = "Ready",
            color = colors.ok,
            title = "This phone is ready",
            detail = "Bots you allow can use it in ${credential?.spaceName ?: "your space"}.",
            live = false,
            action = { onTogglePause(true) },
            actionLabel = "Pause screen",
        )
        state.connectionStatus is ConnectorLoop.ConnectionStatus.Backoff -> Hero(
            badge = "Reconnecting",
            color = colors.warn,
            title = "Trying to reach your server",
            detail = "Check this phone's connection and the server address. This screen retries on its own.",
            live = false,
            action = { onTogglePause(true) },
            actionLabel = "Pause screen",
        )
        else -> Hero(
            badge = "Connecting",
            color = colors.textSecondary,
            title = "Opening the link to your server",
            detail = "This usually takes a few seconds.",
            live = false,
            action = { onTogglePause(true) },
            actionLabel = "Pause screen",
        )
    }

    CompanionCard {
        Column(
            modifier = Modifier.padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                LiveDot(color = status.color, live = status.live, size = 10.dp)
                StatusBadge(status.badge, status.color)
            }
            Text(
                text = status.title,
                style = MaterialTheme.typography.headlineSmall,
                color = colors.textPrimary,
                modifier = Modifier.semantics { heading() },
            )
            Text(
                text = status.detail,
                style = MaterialTheme.typography.bodyLarge,
                color = colors.textSecondary,
            )
            if (status.action != null) {
                PrimaryAction(
                    text = status.actionLabel,
                    onClick = status.action,
                    icon = when {
                        status.live -> CompanionIcons.Pause
                        state.paused -> CompanionIcons.Play
                        else -> null
                    },
                )
            }
        }
    }
}

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        SectionTitle(title)
        content()
    }
}

@Composable
private fun SetupSection(
    state: CompanionUiState,
    onOpenAccessibilitySettings: () -> Unit,
    onOpenNotificationAccessSettings: () -> Unit,
    onRequestPostNotifications: () -> Unit,
    onOpenNotificationSettings: () -> Unit,
    onOpenAppInfo: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val notificationsBlocked = state.notificationsPermissionGranted && !state.notificationsReady
    Section("Set up this phone") {
        CompanionCard {
            SettingRow(
                title = "Notifications",
                detail = when {
                    state.notificationsReady -> "On. Stop and approval questions live here."
                    notificationsBlocked -> "Android is blocking this app's notifications. Open notification settings to turn them back on."
                    else -> "Needed for Stop and the question before a bot uses this phone."
                },
                icon = CompanionIcons.Bell,
                status = when {
                    state.notificationsReady -> "On"
                    notificationsBlocked -> "Blocked"
                    else -> "Off"
                },
                statusColor = when {
                    state.notificationsReady -> colors.ok
                    else -> colors.warn
                },
                action = when {
                    state.notificationsReady -> null
                    notificationsBlocked || state.notificationPermissionDenied -> {
                        { RowAction("Open notification settings", onOpenNotificationSettings) }
                    }
                    else -> { { RowAction("Allow", onRequestPostNotifications) } }
                },
            )
            if (!state.accessibilityEnabled && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                CompanionDivider()
                SettingRow(
                    title = "Android blocked the switch?",
                    detail = "Open App info, tap the three dots, then choose Allow restricted settings. Android shows that choice only after the switch is refused once.",
                    icon = CompanionIcons.AppInfo,
                    action = { RowAction("Open App info", onOpenAppInfo) },
                )
            }
            CompanionDivider()
            SettingRow(
                title = "Accessibility service",
                detail = if (state.accessibilityEnabled) {
                    "On. Bots you allow can see and use apps."
                } else {
                    "Needed before any bot can use this screen."
                },
                icon = CompanionIcons.Shield,
                status = if (state.accessibilityEnabled) "On" else "Off",
                statusColor = if (state.accessibilityEnabled) colors.ok else colors.warn,
                action = if (state.accessibilityEnabled) {
                    null
                } else {
                    { RowAction("Open accessibility", onOpenAccessibilitySettings) }
                },
            )
            CompanionDivider()
            SettingRow(
                title = "Notification access",
                detail = if (state.notificationAccessEnabled) {
                    "On. Bots can read the notifications showing when they ask."
                } else {
                    "Optional. Lets a bot read the notifications showing when it asks."
                },
                icon = CompanionIcons.Phone,
                status = if (state.notificationAccessEnabled) "On" else "Optional",
                statusColor = if (state.notificationAccessEnabled) colors.ok else colors.textSecondary,
                action = if (state.notificationAccessEnabled) {
                    null
                } else {
                    { RowAction("Open notification access", onOpenNotificationAccessSettings) }
                },
            )
        }
    }
}

@Composable
private fun FolderSection(
    state: CompanionUiState,
    onChooseFolder: () -> Unit,
    onClearFolder: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val offered = state.settings.offeredFolder
    Section("A folder bots may use") {
        CompanionCard {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        imageVector = if (offered == null) CompanionIcons.FolderOff else CompanionIcons.Folder,
                        contentDescription = null,
                        tint = colors.textSecondary,
                        modifier = Modifier.size(22.dp),
                    )
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = if (offered == null) "No folder chosen" else "Offered to bots",
                            style = MaterialTheme.typography.bodyLarge,
                            color = colors.textPrimary,
                        )
                        if (offered != null) {
                            MachineValue(offered.name)
                        }
                    }
                }
                Text(
                    text = if (offered == null) {
                        "Choose one folder for bots to read and write. Android 11 and later does not allow the root of Downloads itself, so pick or create a folder inside it."
                    } else {
                        "Bots can read and write in this folder while the screen is offered. Android keeps the grant until you stop offering it."
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    SecondaryAction(
                        text = if (offered == null) PhoneGuide.CHOOSE_FOLDER_WORDS else "Change folder",
                        onClick = onChooseFolder,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (offered != null) {
                        SecondaryAction(
                            text = "Stop offering",
                            onClick = onClearFolder,
                            danger = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun SafeguardsSection(
    settings: PhoneSettings,
    onUpdateSettings: ((PhoneSettings) -> PhoneSettings) -> Unit,
) {
    Section("What bots may do") {
        CompanionCard {
            SwitchRow(
                title = "Ask before each conversation",
                detail = "A bot asks before it uses this phone. Turn this off to let an approved bot start without asking.",
                checked = !settings.fullAuto,
                onCheckedChange = { ask -> onUpdateSettings { it.copy(fullAuto = !ask) } },
            )
            CompanionDivider()
            SwitchRow(
                title = "Allow password and money apps",
                detail = "Password managers, banks, wallets, and trading apps stay refused unless you allow them. A bot's model sees what they show.",
                checked = settings.allowSensitiveApps,
                onCheckedChange = { allow -> onUpdateSettings { it.copy(allowSensitiveApps = allow) } },
            )
            CompanionDivider()
            SwitchRow(
                title = "Pause when I touch the screen",
                detail = "A physical touch stops the current bot action. Stop in the notification always works.",
                checked = settings.pauseOnTouch,
                onCheckedChange = { pause -> onUpdateSettings { it.copy(pauseOnTouch = pause) } },
            )
        }
    }
}

@Composable
private fun SimCallingSection(
    state: CompanionUiState,
    onSetUpCellular: () -> Unit,
    onPauseCellular: () -> Unit,
    onOpenShizukuGuide: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val android16 = Build.VERSION.SDK_INT >= 36
    val shizuku = state.shizukuStatus

    val badge: String
    val badgeColor: Color
    val detail: String
    val action: (@Composable () -> Unit)?

    when {
        !android16 -> {
            badge = "Unavailable"
            badgeColor = colors.textSecondary
            detail = "SIM calling needs Android 16 or newer to verify every voice output. Screen, folder, and notification tools work normally."
            action = null
        }
        state.cellularSetupInProgress -> {
            badge = "Setting up"
            badgeColor = colors.warn
            detail = "Finish the Android and Shizuku prompts. This screen updates when you return."
            action = null
        }
        state.cellularEnabled -> {
            badge = "On"
            badgeColor = colors.ok
            detail = "Bots with the phone-call grant can place calls through this SIM. The ordinary dialer stays in place."
            action = { SecondaryAction("Pause SIM calling", onPauseCellular) }
        }
        state.cellularConfigured && shizuku != CellularBridge.ShizukuStatus.READY -> {
            badge = "Needs Shizuku"
            badgeColor = colors.warn
            detail = "The SIM choice is saved, but Shizuku is not ready. Start it, then open setup again."
            action = { RowAction("Open the Shizuku guide", onOpenShizukuGuide) }
        }
        state.cellularConfigured -> {
            badge = "Paused"
            badgeColor = colors.warn
            detail = "Android access and the SIM choice are saved. Set up again to make new calls."
            action = { SecondaryAction("Set up SIM calling", onSetUpCellular) }
        }
        shizuku == CellularBridge.ShizukuStatus.READY -> {
            badge = "Off"
            badgeColor = colors.textSecondary
            detail = "Use this phone's SIM for bot calls. Shizuku is ready. Android will ask for the last approvals during setup."
            action = { SecondaryAction("Set up SIM calling", onSetUpCellular) }
        }
        else -> {
            badge = "Needs Shizuku"
            badgeColor = colors.warn
            detail = when (shizuku) {
                CellularBridge.ShizukuStatus.NOT_INSTALLED ->
                    "Install Shizuku and start its shell service, then set up SIM calling."
                CellularBridge.ShizukuStatus.NOT_RUNNING ->
                    "Start Shizuku, then set up SIM calling."
                CellularBridge.ShizukuStatus.PERMISSION_NEEDED ->
                    "Allow Companion in Shizuku, then set up SIM calling."
                CellularBridge.ShizukuStatus.READY -> ""
            }
            action = { RowAction("Open the Shizuku guide", onOpenShizukuGuide) }
        }
    }

    Section("SIM calling") {
        CompanionCard {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        imageVector = CompanionIcons.Sim,
                        contentDescription = null,
                        tint = colors.textSecondary,
                        modifier = Modifier.size(22.dp),
                    )
                    Text(
                        text = "This phone's SIM",
                        style = MaterialTheme.typography.bodyLarge,
                        color = colors.textPrimary,
                        modifier = Modifier.weight(1f),
                    )
                    StatusBadge(badge, badgeColor)
                }
                Text(
                    text = detail,
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
                action?.invoke()
            }
        }
    }
}

@Composable
private fun ThisPhoneSection(
    state: CompanionUiState,
    onRequestUnpair: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val credential = state.credential
    Section("This phone") {
        CompanionCard {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                if (credential != null) {
                    Text(
                        text = "${credential.accountName} in ${credential.spaceName}",
                        style = MaterialTheme.typography.bodyLarge,
                        color = colors.textPrimary,
                    )
                    Text(
                        text = "Paired with",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.textSecondary,
                    )
                    MachineValue(credential.origin)
                }
                Text(
                    text = "Companion ${BuildConfig.VERSION_NAME}",
                    style = MaterialTheme.typography.bodySmall.copy(fontFamily = MachineText.fontFamily),
                    color = colors.textTertiary,
                )
                Text(
                    text = "Apache-2.0",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
                Text(
                    text = "Includes the Shizuku API under MIT. Settings, System UI, shells, and password fields always stay protected.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
                SecondaryAction(
                    text = "Unpair this phone",
                    onClick = onRequestUnpair,
                    danger = true,
                )
            }
        }
    }
}

@Composable
private fun UpdateCard(version: String, onDownload: () -> Unit) {
    val colors = LocalCompanionColors.current
    CompanionCard {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(
                imageVector = CompanionIcons.Update,
                contentDescription = null,
                tint = colors.textSecondary,
                modifier = Modifier.size(22.dp),
            )
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "Companion $version is available",
                    style = MaterialTheme.typography.bodyLarge,
                    color = colors.textPrimary,
                )
                Text(
                    text = "The signed APK downloads from GitHub in your browser.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
            }
            SecondaryAction("Download", onDownload)
        }
    }
}

@Preview(name = "Companion home, dark", widthDp = 360, heightDp = 900)
@Composable
private fun CompanionHomeDarkPreview() {
    CompanionTheme(darkTheme = true) {
        CompanionHomeScaffold(
            state = previewState(),
            onTogglePause = {},
            onUpdateSettings = {},
            onChooseFolder = {},
            onClearFolder = {},
            onOpenAccessibilitySettings = {},
            onOpenNotificationAccessSettings = {},
            onRequestPostNotifications = {},
            onOpenNotificationSettings = {},
            onOpenAppInfo = {},
            onOpenShizukuGuide = {},
            onSetUpCellular = {},
            onPauseCellular = {},
            onOpenUpdateUrl = {},
            onUnpair = {},
        )
    }
}

@Preview(name = "Companion home, light", widthDp = 360, heightDp = 900)
@Composable
private fun CompanionHomeLightPreview() {
    CompanionTheme(darkTheme = false) {
        CompanionHomeScaffold(
            state = previewState(),
            onTogglePause = {},
            onUpdateSettings = {},
            onChooseFolder = {},
            onClearFolder = {},
            onOpenAccessibilitySettings = {},
            onOpenNotificationAccessSettings = {},
            onRequestPostNotifications = {},
            onOpenNotificationSettings = {},
            onOpenAppInfo = {},
            onOpenShizukuGuide = {},
            onSetUpCellular = {},
            onPauseCellular = {},
            onOpenUpdateUrl = {},
            onUnpair = {},
        )
    }
}

private fun previewState() = CompanionUiState(
    credential = com.forresttechnologies.drover.companion.core.ConnectorCredential(
        origin = "https://drover.example",
        refreshToken = "sample",
        connectorId = "sample",
        connectorName = "Pixel",
        accountName = "Sam",
        spaceName = "Home",
    ),
    connectionStatus = ConnectorLoop.ConnectionStatus.Connected,
    accessibilityEnabled = true,
    notificationsPermissionGranted = true,
    notificationAccessEnabled = false,
    settings = PhoneSettings(),
)

@Composable
private fun AppearanceSection(
    settings: PhoneSettings,
    onUpdateSettings: ((PhoneSettings) -> PhoneSettings) -> Unit,
) {
    val colors = LocalCompanionColors.current
    val options = listOf(
        CompanionAppearance.DARK to "Dark",
        CompanionAppearance.LIGHT to "Light",
        CompanionAppearance.SYSTEM to "Device",
    )
    Section("Appearance") {
        CompanionCard {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                SingleChoiceSegmentedButtonRow(modifier = Modifier.fillMaxWidth()) {
                    options.forEachIndexed { index, (value, label) ->
                        SegmentedButton(
                            selected = settings.appearance == value,
                            onClick = {
                                onUpdateSettings { it.copy(appearance = value) }
                            },
                            shape = SegmentedButtonDefaults.itemShape(index, options.size),
                            colors = SegmentedButtonDefaults.colors(
                                activeBorderColor = colors.edge,
                                inactiveBorderColor = colors.edge,
                            ),
                        ) {
                            Text(label, style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }
                Text(
                    text = "Dark is the default. Device follows Android's night setting.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
            }
        }
    }
}

@Composable
private fun AllowedAppsSection(
    settings: PhoneSettings,
    onUpdateSettings: ((PhoneSettings) -> PhoneSettings) -> Unit,
) {
    if (settings.allowedApps.isEmpty()) return
    val colors = LocalCompanionColors.current
    Section("Apps bots may always use") {
        CompanionCard {
            settings.allowedApps.forEachIndexed { index, packageName ->
                if (index > 0) CompanionDivider()
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 48.dp)
                        .padding(horizontal = 16.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = packageName,
                        style = MachineText,
                        color = colors.textPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                    RowAction(
                        text = "Remove",
                        onClick = {
                            onUpdateSettings { it.copy(allowedApps = it.allowedApps - packageName) }
                        },
                        danger = true,
                    )
                }
            }
        }
    }
}
