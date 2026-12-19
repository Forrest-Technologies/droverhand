package com.forresttechnologies.drover.companion.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ContentPaste
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.forresttechnologies.drover.companion.CompanionUiState
import com.forresttechnologies.drover.companion.R
import com.forresttechnologies.drover.companion.core.PairingText
import com.forresttechnologies.drover.companion.ui.theme.LocalCompanionColors

@Composable
fun PairingScreen(
    state: CompanionUiState,
    onPair: (address: String, code: String) -> Unit,
    onConfirmPair: () -> Unit,
    onDeclinePair: () -> Unit,
    onDismissError: () -> Unit,
) {
    val colors = LocalCompanionColors.current
    val clipboard = LocalClipboardManager.current
    val focusManager = LocalFocusManager.current

    var address by rememberSaveable { mutableStateOf("") }
    var code by rememberSaveable { mutableStateOf("") }

    Scaffold(
        containerColor = colors.base,
    ) { innerPadding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp, vertical = 32.dp),
            verticalArrangement = Arrangement.spacedBy(20.dp),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Surface(
                    shape = RoundedCornerShape(14.dp),
                    color = colors.card,
                    border = BorderStroke(1.dp, colors.line),
                ) {
                    Image(
                        painter = painterResource(id = R.drawable.droverhand_foreground),
                        contentDescription = "DroverHand Companion icon",
                        modifier = Modifier
                            .size(52.dp)
                            .padding(6.dp),
                    )
                }
                Column {
                    Text(
                        text = "Pair this phone",
                        style = MaterialTheme.typography.headlineSmall,
                        color = colors.textPrimary,
                    )
                    Text(
                        text = "DroverHand Companion",
                        style = MaterialTheme.typography.bodyMedium,
                        color = colors.textSecondary,
                    )
                }
            }

            Text(
                text = "Open Add a computer in DroverHand, copy the pairing command or code, and paste it here. Nothing runs until you confirm.",
                style = MaterialTheme.typography.bodyMedium,
                color = colors.textSecondary,
            )

            Surface(
                shape = MaterialTheme.shapes.medium,
                color = colors.panel,
                border = BorderStroke(1.dp, colors.line),
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    FilledTonalButton(
                        onClick = {
                            onDismissError()
                            val pasted = clipboard.getText()?.text
                            val parsed = PairingText.parse(pasted)
                            if (!parsed.address.isNullOrBlank()) address = parsed.address!!
                            if (!parsed.code.isNullOrBlank()) code = parsed.code!!
                        },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.ContentPaste,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Spacer(Modifier.width(8.dp))
                        Text("Paste from clipboard")
                    }

                    OutlinedTextField(
                        value = address,
                        onValueChange = {
                            address = it
                            if (state.errorMessage != null) onDismissError()
                        },
                        label = { Text("Server address") },
                        placeholder = { Text("https://drover.example") },
                        singleLine = true,
                        textStyle = TextStyle(fontFamily = FontFamily.Monospace),
                        keyboardOptions = KeyboardOptions(
                            keyboardType = KeyboardType.Uri,
                            imeAction = ImeAction.Next,
                        ),
                        keyboardActions = KeyboardActions(
                            onNext = { focusManager.moveFocus(FocusDirection.Down) },
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    )

                    OutlinedTextField(
                        value = code,
                        onValueChange = {
                            code = it.uppercase()
                            if (state.errorMessage != null) onDismissError()
                        },
                        label = { Text("One-time pairing code") },
                        placeholder = { Text("ABCD-EFGH-JKLM") },
                        singleLine = true,
                        textStyle = TextStyle(fontFamily = FontFamily.Monospace),
                        keyboardOptions = KeyboardOptions(
                            capitalization = KeyboardCapitalization.Characters,
                            imeAction = ImeAction.Done,
                        ),
                        keyboardActions = KeyboardActions(
                            onDone = {
                                focusManager.clearFocus()
                                if (!state.busy) onPair(address, code)
                            },
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    )

                    if (!state.errorMessage.isNullOrBlank()) {
                        Surface(
                            shape = MaterialTheme.shapes.small,
                            color = colors.card,
                            border = BorderStroke(1.dp, colors.danger),
                        ) {
                            Text(
                                text = state.errorMessage,
                                style = MaterialTheme.typography.bodySmall,
                                color = colors.danger,
                                modifier = Modifier.padding(12.dp),
                            )
                        }
                    }

                    Button(
                        onClick = { onPair(address, code) },
                        enabled = !state.busy && address.isNotBlank() && code.isNotBlank(),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(48.dp),
                    ) {
                        if (state.busy) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(18.dp),
                                strokeWidth = 2.dp,
                                color = colors.onEmber,
                            )
                            Spacer(Modifier.width(8.dp))
                            Text("Pairing...")
                        } else {
                            Text("Pair phone")
                        }
                    }
                }
            }
        }
    }

    val pending = state.pendingConfirmation
    if (pending != null) {
        val cred = pending.credential
        AlertDialog(
            onDismissRequest = onDeclinePair,
            title = { Text("Confirm pairing") },
            text = {
                Text(
                    "Pair this phone with ${cred.accountName}'s account in ${cred.spaceName} on ${cred.origin}?",
                )
            },
            confirmButton = {
                Button(onClick = onConfirmPair) {
                    Text("Pair")
                }
            },
            dismissButton = {
                TextButton(onClick = onDeclinePair) {
                    Text("Don't pair")
                }
            },
        )
    }
}
