package com.forresttechnologies.drover.react

import com.facebook.react.BaseReactPackage
import com.facebook.react.bridge.ModuleSpec
import com.facebook.react.bridge.NativeModule
import com.facebook.react.bridge.ReactApplicationContext
import com.facebook.react.module.model.ReactModuleInfo
import com.facebook.react.module.model.ReactModuleInfoProvider
import javax.inject.Provider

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
            DroverUnifiedPushModule.NAME -> DroverUnifiedPushModule(reactContext, secureStorage)
            DroverRunStatusModule.NAME -> DroverRunStatusModule(reactContext)
            DroverSocketModule.NAME -> DroverSocketModule(reactContext)
            DroverVoiceModule.NAME -> DroverVoiceModule(reactContext)
            else -> null
        }

    override fun getViewManagers(reactContext: ReactApplicationContext): List<ModuleSpec> =
        listOf(
            ModuleSpec.viewManagerSpec(
                object : Provider<DroverLiveAvatarManager> {
                    override fun get(): DroverLiveAvatarManager = DroverLiveAvatarManager()
                },
            ),
        )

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
            DroverUnifiedPushModule.NAME to ReactModuleInfo(
                name = DroverUnifiedPushModule.NAME,
                className = DroverUnifiedPushModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
            DroverRunStatusModule.NAME to ReactModuleInfo(
                name = DroverRunStatusModule.NAME,
                className = DroverRunStatusModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
            DroverSocketModule.NAME to ReactModuleInfo(
                name = DroverSocketModule.NAME,
                className = DroverSocketModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
            DroverVoiceModule.NAME to ReactModuleInfo(
                name = DroverVoiceModule.NAME,
                className = DroverVoiceModule::class.java.name,
                canOverrideExistingModule = false,
                needsEagerInit = false,
                isCxxModule = false,
                isTurboModule = false,
            ),
        )
    }
}
