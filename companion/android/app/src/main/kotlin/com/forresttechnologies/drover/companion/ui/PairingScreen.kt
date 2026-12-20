package com.forresttechnologies.drover.companion.ui

import android.content.ClipboardManager
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusDirection
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import com.forresttechnologies.drover.companion.CompanionUiState
import com.forresttechnologies.drover.companion.R
import com.forresttechnologies.drover.companion.core.PairingText
import com.forresttechnologies.drover.companion.ui.theme.CompanionTheme
import com.forresttechnologies.drover.companion.ui.theme.LocalCompanionColors
import com.forresttechnologies.drover.companion.ui.theme.MachineText

@Composable
fun PairingScreen(
    state: CompanionUiState,
    onPair: (address: String, code: String) -> Unit,
    onConfirmPair: () -> Unit,
    onDeclinePair: () -> Unit,
    onDismissError: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val context = LocalContext.current
    val focusManager = LocalFocusManager.current

    var address by rememberSaveable { mutableStateOf("") }
    var code by rememberSaveable { mutableStateOf("") }

    Scaffold(containerColor = colors.base) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .imePadding(),
        ) {
            Column(
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .widthIn(max = 480.dp)
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 24.dp, vertical = 28.dp),
                verticalArrangement = Arrangement.spacedBy(20.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    Image(
                        painter = painterResource(id = R.drawable.droverhand_foreground),
                        contentDescription = null,
                        modifier = Modifier.size(56.dp),
                    )
                    Column {
                        Text(
                            text = "Pair this phone",
                            style = MaterialTheme.typography.displaySmall,
                            color = colors.textPrimary,
                            modifier = Modifier.semantics { heading() },
                        )
                        Text(
                            text = "DroverHand Companion",
                            style = MaterialTheme.typography.bodyMedium,
                            color = colors.textSecondary,
                        )
                    }
                }

                Text(
                    text = "Open Add a computer in DroverHand, then paste the command or the address and one-time code here. Nothing runs until you confirm.",
                    style = MaterialTheme.typography.bodyLarge,
                    color = colors.textSecondary,
                )

                CompanionCard {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        SecondaryAction(
                            text = "Paste from clipboard",
                            onClick = {
                                onDismissError()
                                val clipboard = context.getSystemService(ClipboardManager::class.java)
                                val pasted = clipboard?.primaryClip
                                    ?.takeIf { it.itemCount > 0 }
                                    ?.getItemAt(0)
                                    ?.coerceToText(context)
                                    ?.toString()
                                val parsed = PairingText.parse(pasted)
                                if (!parsed.address.isNullOrBlank()) address = parsed.address!!
                                if (!parsed.code.isNullOrBlank()) code = parsed.code!!
                            },
                            modifier = Modifier.fillMaxWidth(),
                        )

                        PairingField(
                            value = address,
                            onValueChange = {
                                address = it
                                if (state.errorMessage != null) onDismissError()
                            },
                            label = "Server address",
                            placeholder = "https://drover.example",
                            keyboardType = KeyboardType.Uri,
                            imeAction = ImeAction.Next,
                            onNext = { focusManager.moveFocus(FocusDirection.Down) },
                        )

                        PairingField(
                            value = code,
                            onValueChange = {
                                code = it.uppercase()
                                if (state.errorMessage != null) onDismissError()
                            },
                            label = "One-time code",
                            placeholder = "ABCD-EFGH-JKLM",
                            capitalization = KeyboardCapitalization.Characters,
                            imeAction = ImeAction.Done,
                            onDone = {
                                focusManager.clearFocus()
                                if (!state.busy) onPair(address, code)
                            },
                        )

                        if (!state.errorMessage.isNullOrBlank()) {
                            PairingError(state.errorMessage!!)
                        }

                        Button(
                            onClick = { onPair(address, code) },
                            enabled = !state.busy && address.isNotBlank() && code.isNotBlank(),
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(50.dp),
                            shape = MaterialTheme.shapes.small,
                            colors = ButtonDefaults.buttonColors(
                                containerColor = colors.ember,
                                contentColor = colors.onEmber,
                            ),
                        ) {
                            if (state.busy) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(18.dp),
                                    strokeWidth = 2.dp,
                                    color = colors.onEmber,
                                )
                                Spacer(Modifier.width(8.dp))
                                Text("Pairing…", style = MaterialTheme.typography.labelLarge)
                            } else {
                                Text("Pair this phone", style = MaterialTheme.typography.labelLarge)
                            }
                        }
                    }
                }

                Text(
                    text = "The code is valid for ten minutes and works once. The companion keeps its own token, encrypted with Android Keystore. If the app closes before you confirm, remove the leftover computer in DroverHand.",
                    style = MaterialTheme.typography.bodySmall,
                    color = colors.textTertiary,
                )
            }
        }
    }

    val pending = state.pendingConfirmation
    if (pending != null) {
        val credential = pending.credential
        val colors = LocalCompanionColors.current
        AlertDialog(
            onDismissRequest = {},
            properties = androidx.compose.ui.window.DialogProperties(
                dismissOnBackPress = false,
                dismissOnClickOutside = false,
            ),
            containerColor = colors.panel,
            shape = MaterialTheme.shapes.large,
            titleContentColor = colors.textPrimary,
            textContentColor = colors.textSecondary,
            title = { Text("Pair this phone?") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(
                        "Pair this phone with ${credential.accountName}'s account in ${credential.spaceName} on ${credential.origin}?",
                    )
                    Text(
                        "Don't pair removes this connector from the server.",
                        style = MaterialTheme.typography.bodySmall,
                        color = colors.textTertiary,
                    )
                    if (!state.errorMessage.isNullOrBlank()) {
                        Text(
                            text = state.errorMessage,
                            style = MaterialTheme.typography.bodySmall,
                            color = colors.danger,
                        )
                    }
                }
            },
            confirmButton = {
                Button(
                    onClick = onConfirmPair,
                    enabled = !state.busy,
                    shape = MaterialTheme.shapes.small,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = colors.ember,
                        contentColor = colors.onEmber,
                    ),
                ) {
                    Text("Pair this phone")
                }
            },
            dismissButton = {
                TextButton(onClick = onDeclinePair, enabled = !state.busy) {
                    Text("Don't pair")
                }
            },
        )
    }
}

@Composable
private fun PairingField(
    value: String,
    onValueChange: (String) -> Unit,
    label: String,
    placeholder: String,
    keyboardType: KeyboardType = KeyboardType.Text,
    capitalization: KeyboardCapitalization = KeyboardCapitalization.None,
    imeAction: ImeAction,
    onNext: () -> Unit = {},
    onDone: () -> Unit = {},
) {
    val colors = LocalCompanionColors.current
    OutlinedTextField(
        value = value,
        onValueChange = onValueChange,
        label = { Text(label, style = MaterialTheme.typography.labelMedium) },
        placeholder = { Text(placeholder, style = MachineText) },
        singleLine = true,
        textStyle = MachineText,
        shape = MaterialTheme.shapes.small,
        keyboardOptions = KeyboardOptions(
            keyboardType = keyboardType,
            capitalization = capitalization,
            imeAction = imeAction,
        ),
        keyboardActions = KeyboardActions(
            onNext = { onNext() },
            onDone = { onDone() },
        ),
        colors = OutlinedTextFieldDefaults.colors(
            focusedBorderColor = colors.textSecondary,
            unfocusedBorderColor = colors.edge,
            focusedLabelColor = colors.textSecondary,
            unfocusedLabelColor = colors.textTertiary,
            cursorColor = colors.textPrimary,
            focusedTextColor = colors.textPrimary,
            unfocusedTextColor = colors.textPrimary,
            focusedContainerColor = colors.base,
            unfocusedContainerColor = colors.base,
        ),
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun PairingError(message: String) {
    val colors = LocalCompanionColors.current
    Surface(
        shape = MaterialTheme.shapes.small,
        color = colors.card,
        border = BorderStroke(1.dp, colors.danger),
    ) {
        Text(
            text = message,
            style = MaterialTheme.typography.bodySmall,
            color = colors.danger,
            modifier = Modifier.padding(12.dp),
        )
    }
}

@Preview(name = "Pairing, dark", widthDp = 360, heightDp = 800)
@Composable
private fun PairingDarkPreview() {
    CompanionTheme(darkTheme = true) {
        PairingScreen(
            state = CompanionUiState(),
            onPair = { _, _ -> },
            onConfirmPair = {},
            onDeclinePair = {},
            onDismissError = {},
        )
    }
}

@Preview(name = "Pairing, light", widthDp = 360, heightDp = 800)
@Composable
private fun PairingLightPreview() {
    CompanionTheme(darkTheme = false) {
        PairingScreen(
            state = CompanionUiState(),
            onPair = { _, _ -> },
            onConfirmPair = {},
            onDeclinePair = {},
            onDismissError = {},
        )
    }
}
