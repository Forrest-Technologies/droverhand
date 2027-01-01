package com.forresttechnologies.drover.react

import android.content.res.Configuration
import android.graphics.BitmapFactory
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.text.InputType
import android.view.KeyEvent
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.BaseInputConnection
import android.widget.EditText
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.lifecycleScope
import androidx.window.layout.FoldingFeature
import androidx.window.layout.WindowInfoTracker
import com.facebook.react.ReactActivity
import com.facebook.react.ReactActivityDelegate
import com.facebook.react.bridge.Promise
import com.facebook.react.defaults.DefaultReactActivityDelegate
import com.forresttechnologies.drover.react.DroverModule.Companion.toWritableMap
import java.io.File
import java.util.concurrent.Executors
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

class MainActivity : ReactActivity() {

    private data class PendingPick(
        val maxBytes: Long,
        val purpose: String,
        val promise: Promise,
    )

    private val pickerExecutor = Executors.newSingleThreadExecutor()
    private lateinit var documentPickerLauncher: ActivityResultLauncher<Array<String>>
    private var pendingPick: PendingPick? = null
    private var foldJob: Job? = null

    @Volatile
    private var latestFoldPosture: FoldPosture = FoldPosture.NONE

    @Volatile
    private var latestRawInsets: RawInsetsPx = RawInsetsPx(0, 0, 0, 0, 0, false)

    @Volatile
    private var latestSnapshot: WindowMetricsSnapshot? = null

    @Volatile
    private var jsHandlesBack: Boolean = false

    override fun getMainComponentName(): String = "Drover"

    override fun createReactActivityDelegate(): ReactActivityDelegate =
        DefaultReactActivityDelegate(this, mainComponentName)

    override fun onCreate(savedInstanceState: Bundle?) {
        documentPickerLauncher = registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            completeDocumentPick(uri)
        }
        super.onCreate(savedInstanceState)
        // A recreated activity gets its original intent again; only a fresh launch is a tap.
        if (savedInstanceState == null) {
            if (ShareInbox.offer(intent)) setIntent(Intent(Intent.ACTION_MAIN)) else recordPushTap(intent)
        }
        attachWindowInsetHandling()
        val night = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
        updateSystemBarContrast(night != Configuration.UI_MODE_NIGHT_YES)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (!ShareInbox.offer(intent)) recordPushTap(intent)
    }

    /**
     * A tapped push notification carries only a wake `kind`. Everything else in the intent is
     * ignored, and the extras are removed so a later recreation cannot replay the tap.
     */
    private fun recordPushTap(tapped: Intent?) {
        if (tapped == null || (tapped.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return
        val extras = tapped.extras ?: return
        val kind = PushWake.kindOf(
            mapOf(
                PushWake.KIND to extras.getString(PushWake.KIND),
                PushWake.EXPO_BODY to extras.getString(PushWake.EXPO_BODY),
            ).filterValues { it != null },
        ) ?: return
        tapped.removeExtra(PushWake.KIND)
        tapped.removeExtra(PushWake.EXPO_BODY)
        PushWakeHub.shared.tapped(kind)
    }

    override fun onStart() {
        super.onStart()
        startFoldableTracking()
    }

    override fun onStop() {
        foldJob?.cancel()
        foldJob = null
        super.onStop()
    }

    companion object {
        @Volatile
        var inForeground = false
            private set
    }

    override fun onPause() {
        inForeground = false
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        inForeground = true
        setPrivateInputVisible(privateInputShown)
        refreshWindowInsets()
    }

    private var privateInputShown = false
    private var securedForInput = false

    fun setPrivateInputVisible(visible: Boolean) {
        privateInputShown = visible
        val secure = WindowManager.LayoutParams.FLAG_SECURE
        if (visible && (window.attributes.flags and secure) == 0) {
            window.addFlags(secure)
            securedForInput = true
        } else if (!visible && securedForInput && inForeground) {
            // Keep the recents snapshot protected while React clears a backgrounded form.
            window.clearFlags(secure)
            securedForInput = false
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            refreshWindowInsets()
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        refreshWindowInsets()
    }

    override fun onDestroy() {
        pendingPick?.promise?.resolve(null)
        pendingPick = null
        pickerExecutor.shutdownNow()
        super.onDestroy()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val focused = currentFocus as? EditText
        val editable = focused?.editableText
        val inMultiline = focused != null &&
            (focused.inputType and InputType.TYPE_TEXT_FLAG_MULTI_LINE) != 0
        val isComposing = editable != null && BaseInputConnection.getComposingSpanStart(editable) >= 0

        val module = DroverModule.current()
        if (module?.composerListOpen == true && focused?.tag == "chat-composer" &&
            !isComposing && event.hasNoModifiers()
        ) {
            val key = HardwareKeyboardDispatcher.choice(event.keyCode)
            if (key != null) {
                if (event.action == KeyEvent.ACTION_DOWN &&
                    (event.repeatCount == 0 || key == "ArrowUp" || key == "ArrowDown")
                ) module.emitComposerChoice(key)
                return true
            }
        }
        val action = HardwareKeyboardDispatcher.classify(
            HardwareKeyInput(
                isKeyDown = event.action == KeyEvent.ACTION_DOWN,
                isEnter = event.keyCode == KeyEvent.KEYCODE_ENTER || event.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER,
                isEscape = event.keyCode == KeyEvent.KEYCODE_ESCAPE,
                isCtrlPressed = event.isCtrlPressed,
                isMetaPressed = event.isMetaPressed,
                isAltPressed = event.isAltPressed,
                isShiftPressed = event.isShiftPressed,
                isComposing = isComposing,
                repeatCount = event.repeatCount,
                inMultilineEditor = inMultiline && focused?.tag == "chat-composer",
            ),
        )

        when (action) {
            HardwareKeyAction.COMPOSER_SEND -> {
                val text = focused?.text?.toString() ?: ""
                DroverModule.current()?.emitComposerReturn(text)
                return true
            }
            HardwareKeyAction.ESCAPE -> {
                DroverModule.current()?.emitHardwareKey("Escape")
            }
            HardwareKeyAction.NONE -> Unit
        }
        return super.dispatchKeyEvent(event)
    }

    fun updateSystemBarContrast(isLight: Boolean) {
        val currentWindow = window ?: return
        val controller = WindowInsetsControllerCompat(currentWindow, currentWindow.decorView)
        controller.isAppearanceLightStatusBars = isLight
        controller.isAppearanceLightNavigationBars = isLight
        // Host padding exposes the window behind the React surface. Match Daybreak's
        // base so the system-bar and IME inset strips follow the current light/dark mode.
        val insetBackground = if (isLight) Color.WHITE else getColor(R.color.droverhand_background)
        currentWindow.decorView.setBackgroundColor(insetBackground)
        findViewById<View>(android.R.id.content)?.setBackgroundColor(insetBackground)
    }

    fun updateBackHandlingEnabled(enabled: Boolean) {
        jsHandlesBack = enabled
    }

    fun isBackHandlingEnabled(): Boolean = jsHandlesBack

    fun currentWindowMetrics(): WindowMetricsSnapshot? = latestSnapshot

    fun launchDocumentPicker(
        mimeTypes: Array<String>,
        maxBytes: Long,
        purpose: String,
        promise: Promise,
    ) {
        if (pendingPick != null) {
            promise.reject("PICKER_BUSY", "Another file selection is already in progress.")
            return
        }
        pendingPick = PendingPick(maxBytes = maxBytes, purpose = purpose, promise = promise)
        try {
            documentPickerLauncher.launch(mimeTypes)
        } catch (ex: Exception) {
            pendingPick = null
            promise.reject("PICKER_FAILED", "Couldn’t open Android document picker.", ex)
        }
    }

    private fun completeDocumentPick(uri: Uri?) {
        val request = pendingPick ?: return
        pendingPick = null
        if (uri == null) {
            request.promise.resolve(null)
            return
        }
        pickerExecutor.execute {
            try {
                var displayName: String? = null
                var declaredSize: Long? = null
                contentResolver.query(
                    uri,
                    arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE),
                    null,
                    null,
                    null,
                )?.use { cursor ->
                    if (cursor.moveToFirst()) {
                        val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (nameIdx >= 0 && !cursor.isNull(nameIdx)) {
                            displayName = cursor.getString(nameIdx)
                        }
                        val sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE)
                        if (sizeIdx >= 0 && !cursor.isNull(sizeIdx)) {
                            declaredSize = cursor.getLong(sizeIdx)
                        }
                    }
                }
                val mimeType = contentResolver.getType(uri)
                val stagingDir = File(cacheDir, AndroidFileStaging.STAGED_DIR_NAME)
                val stream = contentResolver.openInputStream(uri)
                if (stream == null) {
                    request.promise.reject("FILE_UNREADABLE", "Couldn’t open the selected file.")
                    return@execute
                }
                val staged = stream.use { input ->
                    AndroidFileStaging.stageStream(
                        stagingDir = stagingDir,
                        rawName = displayName,
                        rawMime = mimeType,
                        declaredSize = declaredSize,
                        maxBytes = request.maxBytes,
                        purpose = request.purpose,
                        stream = input,
                    )
                }
                var width: Int? = null
                var height: Int? = null
                if (staged.kind == "image" && staged.stagedPath != null) {
                    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeFile(staged.stagedPath, bounds)
                    if (bounds.outWidth > 0 && bounds.outHeight > 0) {
                        width = bounds.outWidth
                        height = bounds.outHeight
                    }
                }
                if (staged.problem == null && staged.stagedPath != null) {
                    val held = (application as DroverApplication).heldFiles
                    held.hold(staged.id, File(staged.stagedPath))
                }
                request.promise.resolve(staged.toWritableMap(width = width, height = height))
            } catch (ex: Exception) {
                request.promise.reject("FILE_STAGE_FAILED", "Couldn’t read the selected file.", ex)
            }
        }
    }

    private fun attachWindowInsetHandling() {
        val contentRoot = findViewById<View>(android.R.id.content) ?: return
        ViewCompat.setOnApplyWindowInsetsListener(contentRoot) { view, windowInsets ->
            val system = windowInsets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout(),
            )
            val ime = windowInsets.getInsets(WindowInsetsCompat.Type.ime())
            val imeVisible = windowInsets.isVisible(WindowInsetsCompat.Type.ime())
            latestRawInsets = RawInsetsPx(
                systemTop = system.top,
                systemRight = system.right,
                systemBottom = system.bottom,
                systemLeft = system.left,
                imeBottom = ime.bottom,
                imeVisible = imeVisible,
            )
            val hostPadding = WindowInsetCalculator.computeHostPaddingPx(latestRawInsets)
            if (
                view.paddingLeft != hostPadding.left ||
                view.paddingTop != hostPadding.top ||
                view.paddingRight != hostPadding.right ||
                view.paddingBottom != hostPadding.bottom
            ) {
                view.setPadding(
                    hostPadding.left,
                    hostPadding.top,
                    hostPadding.right,
                    hostPadding.bottom,
                )
            }
            publishWindowMetrics(view)
            windowInsets
        }
        contentRoot.addOnLayoutChangeListener { view, _, _, _, _, _, _, _, _ ->
            publishWindowMetrics(view)
        }
        ViewCompat.requestApplyInsets(contentRoot)
    }

    private fun startFoldableTracking() {
        foldJob?.cancel()
        foldJob = lifecycleScope.launch {
            WindowInfoTracker.getOrCreate(this@MainActivity)
                .windowLayoutInfo(this@MainActivity)
                .collect { layoutInfo ->
                    val foldingFeature = layoutInfo.displayFeatures
                        .filterIsInstance<FoldingFeature>()
                        .firstOrNull()
                    latestFoldPosture = if (foldingFeature == null) {
                        FoldPosture.NONE
                    } else {
                        FoldPosture(
                            state = when (foldingFeature.state) {
                                FoldingFeature.State.HALF_OPENED -> "half-opened"
                                FoldingFeature.State.FLAT -> "flat"
                                else -> "none"
                            },
                            orientation = when (foldingFeature.orientation) {
                                FoldingFeature.Orientation.VERTICAL -> "vertical"
                                FoldingFeature.Orientation.HORIZONTAL -> "horizontal"
                                else -> "none"
                            },
                            isSeparating = foldingFeature.isSeparating,
                        )
                    }
                    findViewById<View>(android.R.id.content)?.let(::publishWindowMetrics)
                }
        }
    }

    private fun refreshWindowInsets() {
        val decor = window?.decorView ?: return
        decor.post {
            if (isFinishing || isDestroyed || !decor.isAttachedToWindow) return@post
            ViewCompat.requestApplyInsets(decor)
            findViewById<View>(android.R.id.content)?.let(::publishWindowMetrics)
        }
    }

    private fun publishWindowMetrics(view: View) {
        val density = resources.displayMetrics.density
        val widthPx = if (view.width > 0) view.width else resources.displayMetrics.widthPixels
        val heightPx = if (view.height > 0) view.height else resources.displayMetrics.heightPixels
        val next = WindowInsetCalculator.computeSnapshot(
            widthPx = widthPx,
            heightPx = heightPx,
            density = density,
            insets = latestRawInsets,
            foldPosture = latestFoldPosture,
        )
        if (next != latestSnapshot) {
            latestSnapshot = next
            DroverModule.current()?.emitWindowMetrics(next)
        }
    }
}
