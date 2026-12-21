package com.forresttechnologies.drover.react

import android.app.Application
import com.facebook.react.ReactApplication
import com.facebook.react.ReactHost
import com.facebook.react.defaults.DefaultNewArchitectureEntryPoint
import com.facebook.react.defaults.DefaultReactHost.getDefaultReactHost
import com.facebook.react.shell.MainReactPackage
import com.facebook.react.soloader.OpenSourceMergedSoMapping
import com.facebook.react.views.view.setEdgeToEdgeFeatureFlagOn
import com.facebook.soloader.SoLoader
import java.io.File

class DroverApplication : Application(), ReactApplication {
    lateinit var secureStorage: SecureStorageStore
        private set

    lateinit var heldFiles: AndroidHeldFiles
        private set

    // Null on every build that did not opt in to release push, which keeps push unavailable.
    private val pushConfig: PushConfig? by lazy {
        PushConfig.fromValues(
            expoProjectId = BuildConfig.PUSH_EXPO_PROJECT_ID,
            firebaseAppId = BuildConfig.PUSH_FIREBASE_APP_ID,
            firebaseApiKey = BuildConfig.PUSH_FIREBASE_API_KEY,
            firebaseProjectId = BuildConfig.PUSH_FIREBASE_PROJECT_ID,
            firebaseSenderId = BuildConfig.PUSH_FIREBASE_SENDER_ID,
        )
    }

    override val reactHost: ReactHost by lazy {
        getDefaultReactHost(
            context = applicationContext,
            packageList = listOf(
                MainReactPackage(),
                DroverPackage(secureStorage, heldFiles, pushConfig),
            ),
            jsMainModulePath = "index.android",
            jsBundleAssetPath = "index.android.bundle",
            useDevSupport = BuildConfig.USE_METRO_DEV_SERVER,
        )
    }

    override fun onCreate() {
        super.onCreate()
        AndroidFileStaging.cleanupStaleFiles(cacheDir)
        ShareFiles(cacheDir).clean(System.currentTimeMillis())
        heldFiles = AndroidHeldFiles(
            stagingDir = File(cacheDir, AndroidFileStaging.STAGED_DIR_NAME),
            savedDir = File(cacheDir, AndroidHeldFiles.SAVED_DIR_NAME),
        )
        secureStorage = AndroidSecureStorageFactory.create(this)
        // Binds the UnifiedPush store so a distributor broadcast can reach a cold process.
        // It never lists distributors, prompts, or registers.
        UnifiedPushEngine.of(this, secureStorage)
        // Creates the FirebaseApp only when push is configured. It never asks for a token or a permission.
        PushFirebase.initialize(this, pushConfig)
        SoLoader.init(this, OpenSourceMergedSoMapping)
        DefaultNewArchitectureEntryPoint.load()
        setEdgeToEdgeFeatureFlagOn()
    }
}
