package com.forresttechnologies.drover.react

import android.content.Context
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging

/**
 * The only place that touches Firebase. FirebaseApp is created by hand from the opt-in
 * build configuration; no google-services plugin or json file is involved. An unconfigured
 * build never calls into this object beyond [initialize], which returns immediately.
 */
object PushFirebase {
    @Volatile
    private var ready = false

    val isReady: Boolean
        get() = ready

    /** Creates the default FirebaseApp. Fails closed: any failure leaves push unavailable. */
    fun initialize(context: Context, config: PushConfig?) {
        if (config == null) return
        ready = try {
            if (FirebaseApp.getApps(context).none { it.name == FirebaseApp.DEFAULT_APP_NAME }) {
                val options = FirebaseOptions.Builder()
                    .setApplicationId(config.firebaseAppId)
                    .setApiKey(config.firebaseApiKey)
                    .setProjectId(config.firebaseProjectId)
                    .setGcmSenderId(config.firebaseSenderId)
                    .build()
                FirebaseApp.initializeApp(context, options)
            }
            true
        } catch (_: RuntimeException) {
            false
        }
    }

    /**
     * Reads the FCM token, generating one on first use. Called only after the person has
     * turned notifications on. The token is handed to [onResult] and never logged.
     */
    @Suppress("DEPRECATION") // Expo exchanges the FCM registration token; see DroverMessagingService.
    fun fetchToken(onResult: (token: String?) -> Unit) {
        try {
            FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
                val token = if (task.isSuccessful) task.result else null
                if (token != null) {
                    // From here on FCM keeps the token fresh and calls onNewToken when it rotates.
                    FirebaseMessaging.getInstance().setAutoInitEnabled(true)
                }
                onResult(token?.takeIf { it.isNotBlank() })
            }
        } catch (_: RuntimeException) {
            onResult(null)
        }
    }
}
