package com.forresttechnologies.drover.companion

import android.content.Context
import com.forresttechnologies.drover.companion.core.ConnectorApi
import com.forresttechnologies.drover.companion.core.PhoneSettings
import kotlinx.serialization.encodeToString
import java.io.File

/**
 * Local-only settings file (`phone-settings.json`) in app-private storage.
 * Nothing the server sends reads or modifies these switches.
 */
class CompanionPreferences(context: Context) {
    private val file = File(context.filesDir, "phone-settings.json")

    @Synchronized
    fun load(): PhoneSettings {
        if (!file.exists()) return PhoneSettings()
        return try {
            ConnectorApi.wireJson.decodeFromString<PhoneSettings>(file.readText())
        } catch (_: Exception) {
            PhoneSettings()
        }
    }

    @Synchronized
    fun save(settings: PhoneSettings) {
        val tmp = File(file.parentFile, "${file.name}.tmp")
        tmp.writeText(ConnectorApi.wireJson.encodeToString(settings))
        tmp.renameTo(file)
    }
}
