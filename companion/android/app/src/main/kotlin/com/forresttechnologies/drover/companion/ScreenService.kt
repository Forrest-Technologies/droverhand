package com.forresttechnologies.drover.companion

import android.accessibilityservice.AccessibilityService
import android.content.res.Configuration
import android.graphics.PixelFormat
import android.view.Gravity
import android.view.InputDevice
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import java.util.concurrent.atomic.AtomicReference

/**
 * Bound by Android while enabled in Accessibility settings.
 * Hosts [PhoneScreen] and a one-pixel accessibility overlay that detects physical
 * screen touches to pause an active bot session immediately. The bot's pointer and marks have a
 * window of their own, [ScreenOverlay].
 */
class ScreenService : AccessibilityService() {
    private var touchOverlay: View? = null
    lateinit var overlay: ScreenOverlay
        private set
    lateinit var phoneScreen: PhoneScreen
        private set

    override fun onServiceConnected() {
        super.onServiceConnected()
        // Android may connect a service again without destroying it first.
        if (::overlay.isInitialized) overlay.close()
        overlay = ScreenOverlay(this)
        phoneScreen = PhoneScreen(this)
        instance.set(this)
        removeTouchOverlay()
        installTouchOverlay()
        CompanionRuntime.onScreenServiceConnected(this)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Windows are read on demand when a bot invokes a screen job. Only marks have to follow them.
        if (::phoneScreen.isInitialized) phoneScreen.windowsChanged()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (::overlay.isInitialized) overlay.clear()
    }

    override fun onInterrupt() {
        if (::overlay.isInitialized) overlay.clear()
        CompanionRuntime.onScreenInterrupted()
    }

    override fun onDestroy() {
        if (::overlay.isInitialized) overlay.close()
        removeTouchOverlay()
        instance.compareAndSet(this, null)
        CompanionRuntime.onScreenServiceDisconnected()
        super.onDestroy()
    }

    private fun installTouchOverlay() {
        val wm = getSystemService(WindowManager::class.java) ?: return
        val view = View(this).apply {
            setOnTouchListener { _, event ->
                if (event.action == MotionEvent.ACTION_OUTSIDE && isPhysicalTouch(event)) {
                    CompanionRuntime.onPhysicalTouchDetected {
                        runCatching { rootInActiveWindow?.packageName?.toString() }.getOrNull()
                    }
                }
                false
            }
        }
        val params = WindowManager.LayoutParams(
            1,
            1,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                WindowManager.LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            title = ScreenOverlay.TITLE
        }
        try {
            wm.addView(view, params)
            touchOverlay = view
        } catch (_: Exception) {
            // Overlay is best-effort; Stop in the notification always works.
        }
    }

    private fun removeTouchOverlay() {
        val view = touchOverlay ?: return
        touchOverlay = null
        try {
            getSystemService(WindowManager::class.java)?.removeView(view)
        } catch (_: Exception) {
            // Ignore teardown errors.
        }
    }

    private fun isPhysicalTouch(event: MotionEvent): Boolean {
        if (event.deviceId <= 0) return false
        val device = InputDevice.getDevice(event.deviceId) ?: return false
        if (device.isVirtual) return false
        return event.isFromSource(InputDevice.SOURCE_TOUCHSCREEN) ||
            event.isFromSource(InputDevice.SOURCE_STYLUS)
    }

    companion object {
        private val instance = AtomicReference<ScreenService?>(null)
        fun current(): ScreenService? = instance.get()
    }
}
