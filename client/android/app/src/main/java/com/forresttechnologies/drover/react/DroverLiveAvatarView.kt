package com.forresttechnologies.drover.react

import android.content.Context
import android.widget.ImageView

/** Native live-face surface. Hidden while the call shows the still or stalled portrait. */
class DroverLiveAvatarView(
    context: Context,
) : ImageView(context), AndroidAvatarStore.Listener {
    init {
        scaleType = ScaleType.FIT_CENTER
        adjustViewBounds = true
        isClickable = false
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES
        contentDescription = LIVE_LABEL
        AndroidAvatarStore.shared.addListener(this)
        applyStore()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        AndroidAvatarStore.shared.addListener(this)
        applyStore()
    }

    override fun onDetachedFromWindow() {
        AndroidAvatarStore.shared.removeListener(this)
        super.onDetachedFromWindow()
    }

    override fun onAvatarChanged() {
        post { applyStore() }
    }

    private fun applyStore() {
        val store = AndroidAvatarStore.shared
        val picture = store.bitmap
        if (store.face == AndroidAvatarStore.Face.LIVE && picture != null && !picture.isRecycled) {
            setImageBitmap(picture)
            visibility = VISIBLE
            contentDescription = LIVE_LABEL
        } else {
            setImageBitmap(null)
            visibility = GONE
            contentDescription = if (store.face == AndroidAvatarStore.Face.STALLED) STALLED_LABEL else LIVE_LABEL
        }
    }

    companion object {
        const val LIVE_LABEL = "Live avatar"
        const val STALLED_LABEL = "Live avatar stalled"
    }
}
