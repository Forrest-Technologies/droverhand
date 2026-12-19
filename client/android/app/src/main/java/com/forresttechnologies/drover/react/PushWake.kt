package com.forresttechnologies.drover.react

/**
 * Notification data is untrusted. The only thing a wake carries to JavaScript is a short
 * `kind` token. Target URLs, thread ids, and every other field are dropped here, before
 * anything reaches the bridge. Pure, so it is unit tested on the JVM.
 */
object PushWake {
    const val KIND = "kind"

    /** Expo carries the notification `data` object as a JSON string under this FCM key. */
    const val EXPO_BODY = "body"
    private val kindPattern = Regex("^[a-z][a-z0-9_-]{0,31}$")
    private val bodyKind = Regex("\"kind\" *: *\"([a-z0-9_-]{1,32})\"")

    /** Returns the sanitized kind, or null when the payload is not a wake. */
    fun kindOf(data: Map<String, String?>): String? {
        val direct = data[KIND]
        if (direct != null) return direct.takeIf { kindPattern.matches(it) }
        val body = data[EXPO_BODY] ?: return null
        val embedded = bodyKind.find(body)?.groupValues?.get(1) ?: return null
        return embedded.takeIf { kindPattern.matches(it) }
    }

    /** Short, bounded display text from a push. Control characters never reach a notification. */
    fun displayText(raw: String?, fallback: String, maxLength: Int): String {
        val cleaned = raw.orEmpty().filter { !it.isISOControl() }.trim()
        if (cleaned.isEmpty()) return fallback
        return if (cleaned.length <= maxLength) cleaned else cleaned.take(maxLength)
    }
}

/** Notification permission as the shared client names it. */
object PushPermission {
    const val GRANTED = "granted"
    const val DENIED = "denied"
    const val UNDETERMINED = "undetermined"

    /**
     * Notifications that are enabled are granted. On Android 13 and later a runtime permission
     * that was never requested is undetermined; once requested and still off, it is denied.
     * Earlier releases have no runtime prompt, so off means denied.
     */
    fun name(sdkInt: Int, notificationsEnabled: Boolean, requestedBefore: Boolean): String = when {
        notificationsEnabled -> GRANTED
        sdkInt >= RUNTIME_PERMISSION_SDK && !requestedBefore -> UNDETERMINED
        else -> DENIED
    }

    const val RUNTIME_PERMISSION_SDK = 33
}
