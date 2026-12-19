package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.Serializable

data class ScreenNotification(
    val packageName: String,
    val app: String,
    val title: String?,
    val text: String?,
    val time: Long,
)

@Serializable
data class LocalScreenNotification(
    val app: String,
    val title: String? = null,
    val text: String? = null,
    val time: Long,
)

@Serializable
data class LocalScreenNotificationsResult(
    val notifications: List<LocalScreenNotification>,
    val truncated: Boolean,
)

/**
 * Redacts notifications that appear to contain one-time verification codes,
 * sign-in links, or password-reset links so secrets never leave the phone.
 */
object NotificationSecrets {
    const val HIDDEN_SENTENCE = "Hidden: it looks like a code or a secret."

    private val codeWordPattern = Regex(
        "\\b(otp|one[- ]time|verification|verify|security code|passcode|login code|sign[- ]in code|2fa|mfa|auth code|reset password|password reset|magic link|confirm your sign[- ]in)\\b",
        RegexOption.IGNORE_CASE,
    )
    private val numericCodePattern = Regex("(?<!\\d)\\d{4,8}(?!\\d)")
    private val secretLinkPattern = Regex(
        "https?://\\S*(?:reset|token=|code=|magic|verify|signin|auth)\\S*",
        RegexOption.IGNORE_CASE,
    )

    fun looksSecret(title: String?, text: String?): Boolean {
        val combined = listOfNotNull(title, text).joinToString(" ")
        if (combined.isBlank()) return false
        if (secretLinkPattern.containsMatchIn(combined)) return true
        if (codeWordPattern.containsMatchIn(combined)) {
            if (numericCodePattern.containsMatchIn(combined)) return true
            if (combined.contains("reset", ignoreCase = true) || combined.contains("magic link", ignoreCase = true)) {
                return true
            }
        }
        return false
    }
}

object ScreenNotifications {
    private const val CUT = "..."

    fun shape(
        showing: List<ScreenNotification>,
        isRefused: (ScreenNotification) -> Boolean,
    ): LocalScreenNotificationsResult {
        val allowed = showing
            .filter { !isRefused(it) }
            .sortedByDescending { it.time }

        val sent = allowed.take(ConnectorLimits.MAX_NOTIFICATIONS).map { n ->
            val appName = n.app.trim().ifEmpty { "An app" }
            if (NotificationSecrets.looksSecret(n.title, n.text)) {
                LocalScreenNotification(
                    app = appName,
                    title = NotificationSecrets.HIDDEN_SENTENCE,
                    text = null,
                    time = n.time,
                )
            } else {
                LocalScreenNotification(
                    app = appName,
                    title = clean(n.title),
                    text = clean(n.text),
                    time = n.time,
                )
            }
        }
        return LocalScreenNotificationsResult(
            notifications = sent,
            truncated = allowed.size > ConnectorLimits.MAX_NOTIFICATIONS,
        )
    }

    fun clean(written: String?): String? {
        if (written.isNullOrBlank()) return null
        val sb = StringBuilder(minOf(written.length, ConnectorLimits.MAX_NOTIFICATION_CHARACTERS))
        var gap = false
        for (ch in written) {
            if (ch.isWhitespace()) {
                gap = sb.isNotEmpty()
                continue
            }
            if (ch.isISOControl() || ch.category == CharCategory.FORMAT || ch.category == CharCategory.PRIVATE_USE) {
                continue
            }
            if (sb.length + (if (gap) 1 else 0) + 1 > ConnectorLimits.MAX_NOTIFICATION_CHARACTERS) {
                return "$sb$CUT"
            }
            if (gap) {
                sb.append(' ')
                gap = false
            }
            sb.append(ch)
        }
        return sb.toString().ifEmpty { null }
    }
}
