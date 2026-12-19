package com.forresttechnologies.drover.react

import com.facebook.react.BaseReactPackage
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.module.model.ReactModuleInfo
import com.facebook.react.module.model.ReactModuleInfoProvider

class DroverPackage(
    private val secureStorage: SecureStorageStore,
    private val heldFiles: AndroidHeldFiles,
    private val pushConfig: PushConfig?,
) : BaseReactPackage() {

    override fun getModule(name: String, reactContext: ReactApplicationContext): NativeModule? =
        when (name) {
            DroverModule.NAME -> DroverModule(reactContext, secureStorage, heldFiles)
            DroverHttpModule.NAME -> DroverHttpModule(reactContext)
            DroverPushModule.NAME -> DroverPushModule(reactContext, pushConfig, PushWakeHub.shared)
            else -> null
        }

    override fun getReactModuleInfoProvider(): ReactModuleInfoProvider = ReactModuleInfoProvider {
        mapOf(
            DroverModule.NAME to ReactModuleInfo(
                name = DroverModule.NAME,
                className = DroverModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
            DroverHttpModule.NAME to ReactModuleInfo(
                name = DroverHttpModule.NAME,
                className = DroverHttpModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
            DroverPushModule.NAME to ReactModuleInfo(
                name = DroverPushModule.NAME,
                className = DroverPushModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
        )
    }
}
