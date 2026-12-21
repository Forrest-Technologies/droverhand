package com.forresttechnologies.drover.companion.core

import java.net.URI

data class PhoneApp(val name: String, val packageName: String, val activity: String? = null)

data class PhoneLaunch(val target: String, val isLink: Boolean) {
    companion object {
        fun parse(app: String?, link: String?): PhoneLaunch {
            if (app.isNullOrBlank() == link.isNullOrBlank()) {
                throw ConnectorRefusedException("Give one app name or one web link.")
            }
            if (!app.isNullOrBlank()) {
                if (app.trim().length > 80 || app.any { it.isISOControl() }) {
                    throw ConnectorRefusedException("Give the app name on one line, up to 80 characters.")
                }
                return PhoneLaunch(app.trim(), false)
            }
            val url = link.orEmpty()
            val uri = if (url.length <= 2048) runCatching { URI(url) }.getOrNull() else null
            if (uri?.host.isNullOrBlank() || uri?.scheme?.lowercase() !in setOf("https", "http")) {
                throw ConnectorRefusedException("Give a web link starting with https:// or http://.")
            }
            return PhoneLaunch(url, true)
        }
    }

    fun namedApp(apps: List<PhoneApp>): PhoneApp {
        apps.firstOrNull { it.packageName == target && it.activity == null }?.let { return it }
        val matches = listOf<(String) -> Boolean>(
            { it.equals(target, ignoreCase = true) },
            { it.startsWith(target, ignoreCase = true) },
            { it.contains(target, ignoreCase = true) },
        )
        for (matchesName in matches) {
            val found = apps.filter { matchesName(it.name.trim()) }.distinctBy { it.packageName }
            if (found.size == 1) return found.single()
            if (found.size > 1) {
                val names = found.take(8).joinToString { it.packageName }
                throw ConnectorRefusedException("Several apps match. Give an exact package from $names.")
            }
        }
        throw ConnectorRefusedException("No app matched. Give the name under its icon or an exact package.")
    }
}
