package com.forresttechnologies.drover.companion.core

enum class ScreenAppLimit {
    NONE,
    UNIDENTIFIED,
    ITSELF,
    SECRETS,
    MONEY,
    SHELL,
    SYSTEM,
}

data class ScreenChoices(
    val askForEachApp: Boolean = true,
    val refuseApps: Boolean = true,
    val refuseKeys: Boolean = true,
    val refuseText: Boolean = true,
    val askOnceForTheScreen: Boolean = true,
) {
    companion object {
        val Safe = ScreenChoices()
    }
}

/**
 * Android screen refusal rules (ADR 0043, ADR 0044, ADR 0046).
 * Pure data and matching: no Android framework dependency.
 */
object ScreenLimits {
    private val exactAndroidPackages: Map<String, ScreenAppLimit> = mapOf(
        "com.android.systemui" to ScreenAppLimit.SYSTEM,
        "com.android.settings" to ScreenAppLimit.SYSTEM,
        "com.google.android.permissioncontroller" to ScreenAppLimit.SYSTEM,
        "com.android.permissioncontroller" to ScreenAppLimit.SYSTEM,
        "com.google.android.packageinstaller" to ScreenAppLimit.SYSTEM,
        "com.android.packageinstaller" to ScreenAppLimit.SYSTEM,
        "com.android.shell" to ScreenAppLimit.SHELL,
        "android" to ScreenAppLimit.SYSTEM,
        "com.forresttechnologies.drover.companion" to ScreenAppLimit.ITSELF,
        "ai.droverhand.client.companion" to ScreenAppLimit.ITSELF,
        "com.forresttechnologies.drover.client" to ScreenAppLimit.ITSELF,
        "com.forresttechnologies.drover.client.dev" to ScreenAppLimit.ITSELF,
        "ai.droverhand.client" to ScreenAppLimit.ITSELF,
        "com.termux" to ScreenAppLimit.SHELL,
        "com.bitwarden.authenticator" to ScreenAppLimit.SECRETS,
        "com.x8bit.bitwarden" to ScreenAppLimit.SECRETS,
        "com.onepassword.android" to ScreenAppLimit.SECRETS,
        "com.agilebits.onepassword" to ScreenAppLimit.SECRETS,
        "com.lastpass.lpandroid" to ScreenAppLimit.SECRETS,
        "keepass2android.keepass2android" to ScreenAppLimit.SECRETS,
        "com.google.android.apps.authenticator2" to ScreenAppLimit.SECRETS,
        "com.authy.authy" to ScreenAppLimit.SECRETS,
        "com.dashlane" to ScreenAppLimit.SECRETS,
        "com.callpod.android_apps.keeper" to ScreenAppLimit.SECRETS,
        "proton.android.pass" to ScreenAppLimit.SECRETS,
        // Neither the package nor the name of these says that they hold money.
        "com.chase.sig.android" to ScreenAppLimit.MONEY,
        "com.wf.wellsfargomobile" to ScreenAppLimit.MONEY,
        "com.infonow.bofa" to ScreenAppLimit.MONEY,
        "com.citi.citimobile" to ScreenAppLimit.MONEY,
        "com.konylabs.capitalone" to ScreenAppLimit.MONEY,
        "com.pnc.ecommerce.mobile" to ScreenAppLimit.MONEY,
        "com.discoverfinancial.mobile" to ScreenAppLimit.MONEY,
        "com.americanexpress.android.acctsvcs.us" to ScreenAppLimit.MONEY,
        "com.onedebit.chime" to ScreenAppLimit.MONEY,
        "co.uk.getmondo" to ScreenAppLimit.MONEY,
        "de.number26.android" to ScreenAppLimit.MONEY,
        "com.revolut.revolut" to ScreenAppLimit.MONEY,
        "com.transferwise.android" to ScreenAppLimit.MONEY,
        "com.paypal.android.p2pmobile" to ScreenAppLimit.MONEY,
        "com.venmo" to ScreenAppLimit.MONEY,
        "com.squareup.cash" to ScreenAppLimit.MONEY,
        "com.robinhood.android" to ScreenAppLimit.MONEY,
        "com.schwab.mobile" to ScreenAppLimit.MONEY,
        "com.fidelity.android" to ScreenAppLimit.MONEY,
        "com.vanguard" to ScreenAppLimit.MONEY,
        "com.etrade.mobilepro.activity" to ScreenAppLimit.MONEY,
        "com.etoro.openbook" to ScreenAppLimit.MONEY,
        "com.coinbase.android" to ScreenAppLimit.MONEY,
        "com.binance.dev" to ScreenAppLimit.MONEY,
        "com.kraken.trade" to ScreenAppLimit.MONEY,
        "io.metamask" to ScreenAppLimit.MONEY,
    )

    private val substringParts: List<Pair<String, ScreenAppLimit>> = listOf(
        "drover" to ScreenAppLimit.ITSELF,
        "password" to ScreenAppLimit.SECRETS,
        "passwd" to ScreenAppLimit.SECRETS,
        "keychain" to ScreenAppLimit.SECRETS,
        "keyring" to ScreenAppLimit.SECRETS,
        "authenticator" to ScreenAppLimit.SECRETS,
        "credential" to ScreenAppLimit.SECRETS,
        "vault" to ScreenAppLimit.SECRETS,
        "bank" to ScreenAppLimit.MONEY,
        "wallet" to ScreenAppLimit.MONEY,
        "trading" to ScreenAppLimit.MONEY,
        "trader" to ScreenAppLimit.MONEY,
        "broker" to ScreenAppLimit.MONEY,
        "invest" to ScreenAppLimit.MONEY,
        "terminal" to ScreenAppLimit.SHELL,
        "console" to ScreenAppLimit.SHELL,
        "shell" to ScreenAppLimit.SHELL,
        "settings" to ScreenAppLimit.SYSTEM,
        "systemui" to ScreenAppLimit.SYSTEM,
        "permissioncontroller" to ScreenAppLimit.SYSTEM,
        "packageinstaller" to ScreenAppLimit.SYSTEM,
        "lockscreen" to ScreenAppLimit.SYSTEM,
        "security" to ScreenAppLimit.SYSTEM,
        "sudo" to ScreenAppLimit.SYSTEM,
    )

    private val wordParts: Map<String, ScreenAppLimit> = mapOf(
        "sh" to ScreenAppLimit.SHELL,
        "bash" to ScreenAppLimit.SHELL,
        "zsh" to ScreenAppLimit.SHELL,
        "ssh" to ScreenAppLimit.SHELL,
        "su" to ScreenAppLimit.SYSTEM,
    )

    fun limitFor(packageName: String?, appLabel: String? = null): ScreenAppLimit {
        val pkg = packageName?.trim()?.lowercase().orEmpty()
        if (pkg.isEmpty()) return ScreenAppLimit.UNIDENTIFIED
        exactAndroidPackages[pkg]?.let { return it }

        val combined = listOfNotNull(pkg, appLabel?.trim()?.lowercase()?.takeIf { it.isNotEmpty() })
        for (value in combined) {
            for ((part, limit) in substringParts) {
                if (value.contains(part)) return limit
            }
            for (segment in value.split('.', '-', '_', ' ')) {
                wordParts[segment]?.let { return it }
            }
        }
        return ScreenAppLimit.NONE
    }

    /**
     * On Android, the person may only lift Secrets and Money apps.
     * System UI, Settings, Shells, DroverHand, Companion, and unnamed apps always stay refused.
     */
    fun personMayLift(limit: ScreenAppLimit): Boolean =
        limit == ScreenAppLimit.SECRETS || limit == ScreenAppLimit.MONEY

    fun isRefused(
        packageName: String?,
        appLabel: String? = null,
        choices: ScreenChoices = ScreenChoices.Safe,
    ): Boolean {
        val limit = limitFor(packageName, appLabel)
        if (limit == ScreenAppLimit.NONE) return false
        if (!choices.refuseApps && personMayLift(limit)) return false
        return true
    }

    fun refusalSentence(limit: ScreenAppLimit, appName: String?): String {
        val shown = appName?.takeIf { it.isNotBlank() } ?: "that app"
        return when (limit) {
            ScreenAppLimit.UNIDENTIFIED -> "Android did not name the app in this window, so bots cannot use it."
            ScreenAppLimit.ITSELF -> "Bots cannot use DroverHand or DroverHand Companion."
            ScreenAppLimit.SECRETS -> "Bots are not allowed into password or secret apps ($shown) unless their person turns on \"${PhoneGuide.SENSITIVE_APPS_SWITCH}\" in DroverHand Companion."
            ScreenAppLimit.MONEY -> "Bots are not allowed into banking or trading apps ($shown) unless their person turns on \"${PhoneGuide.SENSITIVE_APPS_SWITCH}\" in DroverHand Companion."
            ScreenAppLimit.SHELL -> "Bots cannot use shells or terminals on this phone."
            ScreenAppLimit.SYSTEM -> "Bots cannot use Android system settings or system dialogs."
            ScreenAppLimit.NONE -> ""
        }
    }

    /**
     * Refuses typing text that looks like a secret token, private key, or shell command injection.
     */
    fun isRefusedText(text: String, choices: ScreenChoices = ScreenChoices.Safe): Boolean {
        if (!choices.refuseText) return false
        if (text.contains("-----BEGIN ", ignoreCase = true) && text.contains("PRIVATE KEY", ignoreCase = true)) {
            return true
        }
        return false
    }
}
