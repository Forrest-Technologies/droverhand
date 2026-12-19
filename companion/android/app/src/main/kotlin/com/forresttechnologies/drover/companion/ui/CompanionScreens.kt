package com.forresttechnologies.drover.companion.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.SystemUpdate
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.VerifiedUser
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.forresttechnologies.drover.companion.BuildConfig
import com.forresttechnologies.drover.companion.CellularBridge
import com.forresttechnologies.drover.companion.CompanionUiState
import com.forresttechnologies.drover.companion.core.ConnectorLoop
import com.forresttechnologies.drover.companion.core.PhoneGuide
import com.forresttechnologies.drover.companion.core.PhoneSettings
import com.forresttechnologies.drover.companion.ui.theme.LocalCompanionColors

enum class CompanionTab(val label: String) {
    STATUS("Status"),
    CONTROLS("Controls"),
    SETUP("Setup"),
}

@OptIn(ExperimentalMaterial3Api::class)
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
    onOpenUpdateUrl: (String) -> Unit,
    onUnpair: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    var selectedTab by rememberSaveable { mutableStateOf(CompanionTab.STATUS) }
    var showUnpairDialog by rememberSaveable { mutableStateOf(false) }

    Scaffold(
        containerColor = colors.base,
        topBar = {
            TopAppBar(
                title = {
                    Text(
                        text = when (selectedTab) {
                            CompanionTab.STATUS -> "DroverHand Companion"
                            CompanionTab.CONTROLS -> "Controls"
                            CompanionTab.SETUP -> "Setup and permissions"
                        },
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = colors.base,
                    titleContentColor = colors.textPrimary,
                ),
            )
        },
        bottomBar = {
            NavigationBar(
                containerColor = colors.panel,
                tonalElevation = 0.dp,
            ) {
                NavigationBarItem(
                    selected = selectedTab == CompanionTab.STATUS,
                    onClick = { selectedTab = CompanionTab.STATUS },
                    icon = { Icon(Icons.Rounded.PhoneAndroid, contentDescription = null) },
                    label = { Text(CompanionTab.STATUS.label) },
                )
                NavigationBarItem(
                    selected = selectedTab == CompanionTab.CONTROLS,
                    onClick = { selectedTab = CompanionTab.CONTROLS },
                    icon = { Icon(Icons.Rounded.Tune, contentDescription = null) },
                    label = { Text(CompanionTab.CONTROLS.label) },
                )
                NavigationBarItem(
                    selected = selectedTab == CompanionTab.SETUP,
                    onClick = { selectedTab = CompanionTab.SETUP },
                    icon = { Icon(Icons.Rounded.VerifiedUser, contentDescription = null) },
                    label = { Text(CompanionTab.SETUP.label) },
                )
            }
        },
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            when (selectedTab) {
                CompanionTab.STATUS -> StatusTabContent(
                    state = state,
                    onTogglePause = onTogglePause,
                    onOpenAccessibilitySettings = onOpenAccessibilitySettings,
                    onOpenNotificationAccessSettings = onOpenNotificationAccessSettings,
                    onRequestPostNotifications = onRequestPostNotifications,
                    onChooseFolder = onChooseFolder,
                    onOpenUpdateUrl = onOpenUpdateUrl,
                )
                CompanionTab.CONTROLS -> ControlsTabContent(
                    state = state,
                    onUpdateSettings = onUpdateSettings,
                    onChooseFolder = onChooseFolder,
                    onClearFolder = onClearFolder,
                    onRequestUnpair = { showUnpairDialog = true },
                )
                CompanionTab.SETUP -> SetupTabContent(
                    state = state,
                    onOpenAccessibilitySettings = onOpenAccessibilitySettings,
                    onOpenNotificationAccessSettings = onOpenNotificationAccessSettings,
                    onRequestPostNotifications = onRequestPostNotifications,
                )
            }
            Spacer(Modifier.height(8.dp))
        }
    }

    if (showUnpairDialog) {
        AlertDialog(
            onDismissRequest = { showUnpairDialog = false },
            title = { Text("Unpair this phone?") },
            text = {
                Text("This removes the phone from ${state.credential?.spaceName ?: "your server"} and deletes its stored token.")
            },
            confirmButton = {
                Button(
                    onClick = {
                        showUnpairDialog = false
                        onUnpair()
                    },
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

@Composable
private fun StatusTabContent(
    state: CompanionUiState,
    onTogglePause: (Boolean) -> Unit,
    onOpenAccessibilitySettings: () -> Unit,
    onOpenNotificationAccessSettings: () -> Unit,
    onRequestPostNotifications: () -> Unit,
    onChooseFolder: () -> Unit,
    onOpenUpdateUrl: (String) -> Unit,
) {
    val colors = LocalCompanionColors.current
    val cred = state.credential
    val isLive = state.activeBotLabel != null && !state.paused

    val (statusDotColor, statusHeadline, statusDetail) = when {
        !state.accessibilityEnabled -> Triple(
            colors.warn,
            "Screen service is off",
            "Turn on DroverHand Companion in Android Accessibility settings so bots you allow can see this screen.",
        )
        state.paused -> Triple(
            colors.warn,
            "Paused",
            "No bot can use this screen until you resume.",
        )
        isLive -> Triple(
            colors.ion,
            state.activeBotLabel ?: "A bot is active",
            "Touch the screen or press Pause to stop immediately.",
        )
        state.connectionStatus is ConnectorLoop.ConnectionStatus.Connected -> Triple(
            colors.ok,
            "Ready for bots",
            "Connected to ${cred?.spaceName ?: "your space"} as ${cred?.connectorName ?: "this phone"}.",
        )
        state.connectionStatus is ConnectorLoop.ConnectionStatus.Backoff -> Triple(
            colors.warn,
            "Reconnecting",
            (state.connectionStatus as ConnectorLoop.ConnectionStatus.Backoff).reason,
        )
        else -> Triple(
            colors.textSecondary,
            "Connecting",
            "Establishing outbound link to ${cred?.origin ?: "server"}.",
        )
    }

    // Hero status surface
    Surface(
        shape = MaterialTheme.shapes.medium,
        color = colors.panel,
        border = BorderStroke(1.dp, if (isLive) colors.ion else colors.line),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Box(
                    modifier = Modifier
                        .size(10.dp)
                        .clip(CircleShape)
                        .background(statusDotColor),
                )
                Text(
                    text = statusHeadline,
                    style = MaterialTheme.typography.titleMedium,
                    color = colors.textPrimary,
                )
            }
            Text(
                text = statusDetail,
                style = MaterialTheme.typography.bodyMedium,
                color = colors.textSecondary,
            )
            if (cred != null) {
                Text(
                    text = cred.origin,
                    style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                    color = colors.textSecondary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (state.accessibilityEnabled) {
                Button(
                    onClick = { onTogglePause(!state.paused) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp),
                ) {
                    Icon(
                        imageVector = if (state.paused) Icons.Rounded.PlayArrow else Icons.Rounded.Pause,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp),
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(if (state.paused) "Resume screen sharing" else "Pause screen sharing")
                }
            } else {
                Button(
                    onClick = onOpenAccessibilitySettings,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp),
                ) {
                    Text("Open Accessibility settings")
                }
            }
        }
    }

    // Optional signed update banner
    val update = state.updateAvailable
    if (update != null) {
        Surface(
            shape = MaterialTheme.shapes.medium,
            color = colors.card,
            border = BorderStroke(1.dp, colors.line),
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Icon(Icons.Rounded.SystemUpdate, contentDescription = null, tint = colors.ember)
                Column(modifier = Modifier.weight(1f)) {
                    Text("Update available (${update.version})", style = MaterialTheme.typography.titleMedium)
                    Text(
                        "Downloads the signed APK from GitHub in your browser.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.textSecondary,
                    )
                }
                FilledTonalButton(onClick = { onOpenUpdateUrl(update.downloadUrl) }) {
                    Text("Download")
                }
            }
        }
    }

    // Readiness checklist
    SectionCard(title = "Readiness") {
        ChecklistRow(
            title = "Accessibility service",
            subtitle = if (state.accessibilityEnabled) "On" else "Off — required for screen tools",
            ready = state.accessibilityEnabled,
            onClick = onOpenAccessibilitySettings,
        )
        HorizontalDivider(color = colors.line)
        ChecklistRow(
            title = "Notifications",
            subtitle = if (state.notificationsPermissionGranted) "Allowed" else "Needed for Pause and approval prompts",
            ready = state.notificationsPermissionGranted,
            onClick = onRequestPostNotifications,
        )
        HorizontalDivider(color = colors.line)
        ChecklistRow(
            title = "Shared folder",
            subtitle = state.settings.offeredFolder?.name ?: "None offered yet (optional)",
            ready = state.settings.offeredFolder != null,
            onClick = onChooseFolder,
        )
        HorizontalDivider(color = colors.line)
        ChecklistRow(
            title = "Notification access",
            subtitle = if (state.notificationAccessEnabled) "On (optional)" else "Off (optional — for local.notifications)",
            ready = state.notificationAccessEnabled,
            onClick = onOpenNotificationAccessSettings,
        )
    }
}

@Composable
private fun ControlsTabContent(
    state: CompanionUiState,
    onUpdateSettings: ((PhoneSettings) -> PhoneSettings) -> Unit,
    onChooseFolder: () -> Unit,
    onClearFolder: () -> Unit,
    onRequestUnpair: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val settings = state.settings

    SectionCard(title = "Safeguards") {
        SwitchRow(
            title = "Full auto",
            subtitle = "Skip the per-conversation approval prompt before a bot uses this phone.",
            checked = settings.fullAuto,
            onCheckedChange = { checked -> onUpdateSettings { it.copy(fullAuto = checked) } },
        )
        HorizontalDivider(color = colors.line)
        SwitchRow(
            title = "Let bots into password and money apps",
            subtitle = "Password managers, banks, wallets, and trading apps stay refused unless you turn this on. A bot's model sees what they show.",
            checked = settings.allowSensitiveApps,
            onCheckedChange = { checked -> onUpdateSettings { it.copy(allowSensitiveApps = checked) } },
        )
        HorizontalDivider(color = colors.line)
        SwitchRow(
            title = "Pause when I touch the screen",
            subtitle = "Touching the phone pauses an active bot session immediately. Stop in the notification always works.",
            checked = settings.pauseOnTouch,
            onCheckedChange = { checked -> onUpdateSettings { it.copy(pauseOnTouch = checked) } },
        )
    }

    SectionCard(title = "A folder bots may use") {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            val offered = settings.offeredFolder
            if (offered != null) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(Icons.Rounded.FolderOpen, contentDescription = null, tint = colors.ember)
                    Text(
                        text = offered.name,
                        style = MaterialTheme.typography.titleMedium.copy(fontFamily = FontFamily.Monospace),
                        color = colors.textPrimary,
                    )
                }
            } else {
                Text(
                    text = "No folder is offered. Android 11+ does not allow selecting the root of Downloads directly — pick or create a subfolder inside it.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textSecondary,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                FilledTonalButton(onClick = onChooseFolder) {
                    Text(PhoneGuide.CHOOSE_FOLDER_WORDS)
                }
                if (offered != null) {
                    OutlinedButton(onClick = onClearFolder) {
                        Text("Stop offering this folder")
                    }
                }
            }
        }
    }

    if (settings.allowedApps.isNotEmpty()) {
        SectionCard(title = "Apps bots may always use") {
            settings.allowedApps.forEachIndexed { idx, pkg ->
                if (idx > 0) HorizontalDivider(color = colors.line)
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = pkg,
                        style = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace),
                        modifier = Modifier.weight(1f),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    IconButton(
                        onClick = {
                            onUpdateSettings { it.copy(allowedApps = it.allowedApps - pkg) }
                        },
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.DeleteOutline,
                            contentDescription = "Remove $pkg",
                            tint = colors.danger,
                        )
                    }
                }
            }
        }
    }

    SectionCard(title = "Connection") {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val cred = state.credential
            if (cred != null) {
                Text(
                    text = "${cred.accountName} · ${cred.spaceName}",
                    style = MaterialTheme.typography.bodyMedium,
                    color = colors.textPrimary,
                )
                Text(
                    text = cred.origin,
                    style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                    color = colors.textSecondary,
                )
            }
            OutlinedButton(
                onClick = onRequestUnpair,
                border = BorderStroke(1.dp, colors.danger),
                colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.danger),
            ) {
                Text("Unpair phone")
            }
        }
    }
}

@Composable
private fun SetupTabContent(
    state: CompanionUiState,
    onOpenAccessibilitySettings: () -> Unit,
    onOpenNotificationAccessSettings: () -> Unit,
    onRequestPostNotifications: () -> Unit,
) {
    val colors = LocalCompanionColors.current

    SectionCard(title = "Android permissions") {
        ChecklistRow(
            title = "1. Allow notifications",
            subtitle = "Required for the ongoing Stop button and per-conversation permission prompts.",
            ready = state.notificationsPermissionGranted,
            onClick = onRequestPostNotifications,
        )
        HorizontalDivider(color = colors.line)
        ChecklistRow(
            title = "2. Enable Accessibility service",
            subtitle = "On Android 13+, if Android blocks it, open App info -> menu -> Allow restricted settings first.",
            ready = state.accessibilityEnabled,
            onClick = onOpenAccessibilitySettings,
        )
        HorizontalDivider(color = colors.line)
        ChecklistRow(
            title = "3. Notification access (optional)",
            subtitle = "Only needed if you want bots to read active notifications via local.notifications.",
            ready = state.notificationAccessEnabled,
            onClick = onOpenNotificationAccessSettings,
        )
    }

    SectionCard(title = "Cellular voice bridge (Shizuku)") {
        val shizukuLabel = when (state.shizukuStatus) {
            CellularBridge.ShizukuStatus.READY -> "Ready"
            CellularBridge.ShizukuStatus.PERMISSION_NEEDED -> "Shizuku running — grant permission in Shizuku app"
            CellularBridge.ShizukuStatus.NOT_RUNNING -> "Shizuku installed, service not running"
            CellularBridge.ShizukuStatus.NOT_INSTALLED -> "Shizuku not installed (only needed for SIM cellular call bridging)"
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            StatusIcon(ready = state.shizukuStatus == CellularBridge.ShizukuStatus.READY)
            Column {
                Text("Shizuku bridge", style = MaterialTheme.typography.titleMedium)
                Text(shizukuLabel, style = MaterialTheme.typography.bodySmall, color = colors.textSecondary)
            }
        }
    }

    SectionCard(title = "About") {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(
                text = "DroverHand Companion ${BuildConfig.VERSION_NAME}",
                style = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace),
                color = colors.textPrimary,
            )
            Text(
                text = "Apache-2.0 · Includes Shizuku API (MIT). Settings, System UI, shells, and password fields always stay protected.",
                style = MaterialTheme.typography.bodySmall,
                color = colors.textSecondary,
            )
        }
    }
}

@Composable
private fun SectionCard(
    title: String,
    content: @Composable () -> Unit,
) {
    val colors = LocalCompanionColors.current
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            text = title,
            style = MaterialTheme.typography.titleMedium,
            color = colors.textPrimary,
            modifier = Modifier.padding(horizontal = 4.dp),
        )
        Surface(
            shape = MaterialTheme.shapes.medium,
            color = colors.panel,
            border = BorderStroke(1.dp, colors.line),
        ) {
            Column(modifier = Modifier.fillMaxWidth()) {
                content()
            }
        }
    }
}

@Composable
private fun ChecklistRow(
    title: String,
    subtitle: String,
    ready: Boolean,
    onClick: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        StatusIcon(ready = ready)
        Column(modifier = Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium, color = colors.textPrimary)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = colors.textSecondary)
        }
        Icon(
            imageVector = Icons.Rounded.ChevronRight,
            contentDescription = null,
            tint = colors.textSecondary,
        )
    }
}

@Composable
private fun SwitchRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    val colors = LocalCompanionColors.current
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable { onCheckedChange(!checked) }
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium, color = colors.textPrimary)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = colors.textSecondary)
        }
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}

@Composable
private fun StatusIcon(ready: Boolean) {
    val colors = LocalCompanionColors.current
    val tint: Color = if (ready) colors.ok else colors.warn
    Icon(
        imageVector = if (ready) Icons.Rounded.CheckCircle else Icons.Rounded.WarningAmber,
        contentDescription = if (ready) "Ready" else "Action needed",
        tint = tint,
        modifier = Modifier.size(22.dp),
    )
}
