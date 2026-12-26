package com.forresttechnologies.drover.companion.core

enum class AccessibilitySetup { ON, ADVANCED_PROTECTION, ON_A_CALL, OFF }

/** What stands between the person and the accessibility switch. A service that is on needs nothing more. */
fun accessibilitySetup(on: Boolean, advancedProtection: Boolean, onACall: Boolean) = when {
    on -> AccessibilitySetup.ON
    advancedProtection -> AccessibilitySetup.ADVANCED_PROTECTION
    onACall -> AccessibilitySetup.ON_A_CALL
    else -> AccessibilitySetup.OFF
}

val AccessibilitySetup.sentence: String
    get() = when (this) {
        AccessibilitySetup.ON -> "On. Bots you allow can see and use apps."
        AccessibilitySetup.ADVANCED_PROTECTION ->
            "Advanced Protection is on, so Android does not let an app installed from a file use accessibility. " +
                "Companion cannot work on this phone while it is on."
        AccessibilitySetup.ON_A_CALL ->
            "You are on a call, and Android may refuse this until it ends. End the call, then turn it on."
        AccessibilitySetup.OFF -> "Needed before any bot can use this screen."
    }

/**
 * Android 13 and later hold back the accessibility switch of an app installed from a file. The way
 * around it helps only where nothing else is the reason.
 */
fun mayNeedRestrictedSettings(api: Int, setup: AccessibilitySetup): Boolean =
    api >= 33 && setup == AccessibilitySetup.OFF

fun batterySentence(unrestricted: Boolean): String = if (unrestricted) {
    "On. Android's battery optimization leaves Companion alone."
} else {
    "Optional. To save battery, Android can cut the link to your server while the screen is off, and some phones " +
        "close the app. In battery settings, find DroverHand Companion under all apps and choose not to optimize it."
}
