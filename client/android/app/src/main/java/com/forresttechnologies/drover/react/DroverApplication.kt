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

class DroverApplication : Application(), ReactApplication {
    lateinit var secureStorage: SecureStorageStore
        private set

    override val reactHost: ReactHost by lazy {
        getDefaultReactHost(
            context = applicationContext,
            packageList = listOf(
                MainReactPackage(),
                DroverPackage(secureStorage),
            ),
            jsMainModulePath = "index.android",
            jsBundleAssetPath = "index.android.bundle",
            useDevSupport = BuildConfig.USE_METRO_DEV_SERVER,
        )
    }

    override fun onCreate() {
        super.onCreate()
        AndroidFileStaging.cleanupStaleFiles(cacheDir)
        secureStorage = AndroidSecureStorageFactory.create(this)
        SoLoader.init(this, OpenSourceMergedSoMapping)
        DefaultNewArchitectureEntryPoint.load()
        setEdgeToEdgeFeatureFlagOn()
    }
}
