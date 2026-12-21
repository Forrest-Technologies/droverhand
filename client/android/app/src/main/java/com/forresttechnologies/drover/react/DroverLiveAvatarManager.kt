package com.forresttechnologies.drover.react

import com.facebook.react.uimanager.SimpleViewManager
import com.facebook.react.uimanager.ThemedReactContext

class DroverLiveAvatarManager : SimpleViewManager<DroverLiveAvatarView>() {
    override fun getName(): String = NAME

    override fun createViewInstance(reactContext: ThemedReactContext): DroverLiveAvatarView =
        DroverLiveAvatarView(reactContext)

    companion object {
        const val NAME = "DroverLiveAvatar"
    }
}
