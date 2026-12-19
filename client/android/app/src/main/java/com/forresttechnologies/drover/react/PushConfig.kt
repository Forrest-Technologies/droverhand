package com.forresttechnologies.drover.react

/**
 * Build-time push configuration. Pure: no Android types, so it is unit tested on the JVM.
 *
 * `tools/android_push_config.py` is the build-time gate and refuses partial or malformed
 * input. This type checks the same shape again at runtime so a hand-edited BuildConfig can
 * never half-configure push: [fromValues] returns null unless every value is valid.
 */
class PushConfig private constructor(
    val expoProjectId: String,
    val firebaseAppId: String,
    val firebaseApiKey: String,
    val firebaseProjectId: String,
    val firebaseSenderId: String,
) {
    // Never print the API key or other options: a stray log line must not carry them.
    override fun toString(): String = "PushConfig(configured)"

    companion object {
        private val projectIdPattern =
            Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", RegexOption.IGNORE_CASE)
        private val appIdPattern = Regex("^1:([0-9]{6,20}):android:[0-9a-f]{8,40}$")
        private val apiKeyPattern = Regex("^AIza[0-9A-Za-z_-]{35}$")
        private val firebaseProjectPattern = Regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
        private val senderIdPattern = Regex("^[0-9]{6,20}$")

        /** UUID project identifiers only. Empty or malformed values are unconfigured. */
        fun expoProjectIdValid(value: String?): Boolean =
            value != null && projectIdPattern.matches(value.trim())

        fun fromValues(
            expoProjectId: String?,
            firebaseAppId: String?,
            firebaseApiKey: String?,
            firebaseProjectId: String?,
            firebaseSenderId: String?,
        ): PushConfig? {
            val project = expoProjectId?.trim().orEmpty()
            val appId = firebaseAppId?.trim().orEmpty()
            val apiKey = firebaseApiKey?.trim().orEmpty()
            val firebaseProject = firebaseProjectId?.trim().orEmpty()
            val sender = firebaseSenderId?.trim().orEmpty()
            if (!projectIdPattern.matches(project)) return null
            val appIdMatch = appIdPattern.matchEntire(appId) ?: return null
            if (!apiKeyPattern.matches(apiKey)) return null
            if (!firebaseProjectPattern.matches(firebaseProject)) return null
            if (!senderIdPattern.matches(sender)) return null
            if (appIdMatch.groupValues[1] != sender) return null
            return PushConfig(project, appId, apiKey, firebaseProject, sender)
        }
    }
}
