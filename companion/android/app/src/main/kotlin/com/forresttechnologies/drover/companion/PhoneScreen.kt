package com.forresttechnologies.drover.companion

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.app.KeyguardManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.view.Display
import android.view.WindowManager
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import androidx.annotation.RequiresApi
import com.forresttechnologies.drover.companion.core.ConnectorLimits
import com.forresttechnologies.drover.companion.core.ConnectorRefusalCodes
import com.forresttechnologies.drover.companion.core.ConnectorRefusedException
import com.forresttechnologies.drover.companion.core.LocalScreenNotificationsResult
import com.forresttechnologies.drover.companion.core.MarkGeometry
import com.forresttechnologies.drover.companion.core.PhoneApp
import com.forresttechnologies.drover.companion.core.PhoneLaunch
import com.forresttechnologies.drover.companion.core.PhoneGuide
import com.forresttechnologies.drover.companion.core.PhonePicture
import com.forresttechnologies.drover.companion.core.PhoneSwipe
import com.forresttechnologies.drover.companion.core.PhoneWindow
import com.forresttechnologies.drover.companion.core.PhoneWindows
import com.forresttechnologies.drover.companion.core.RectInt
import com.forresttechnologies.drover.companion.core.ScreenChoices
import com.forresttechnologies.drover.companion.core.ScreenDriver
import com.forresttechnologies.drover.companion.core.ScreenFeedback
import com.forresttechnologies.drover.companion.core.ScreenFrames
import com.forresttechnologies.drover.companion.core.ScreenLimits
import com.forresttechnologies.drover.companion.core.ScreenLookResult
import com.forresttechnologies.drover.companion.core.ScreenMark
import com.forresttechnologies.drover.companion.core.ScreenMarkTarget
import com.forresttechnologies.drover.companion.core.ScreenNotifications
import com.forresttechnologies.drover.companion.core.ScreenStepWords
import com.forresttechnologies.drover.companion.core.ScreenStroke
import com.forresttechnologies.drover.companion.core.ScreenWindowInfo
import com.forresttechnologies.drover.companion.core.touching
import com.forresttechnologies.drover.companion.core.walkTree
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.asExecutor
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayOutputStream
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * [ScreenDriver] backed by Android's [AccessibilityService].
 * Enforces window refusal, password-field protection, overlay-point checks,
 * and Android 11/12+ screenshot rate limits.
 */
class PhoneScreen(
    private val service: ScreenService,
) : ScreenDriver {

    /** A picture's geometry, and the window that was in it. */
    private data class Pictured(val windowId: Int, val scale: PhonePicture.PictureScale)

    private data class CachedElement(
        /** The window the element is in, which may be one the asked-for window opened. */
        val windowId: Int,
        val kind: String?,
        val bounds: RectInt,
        val password: Boolean,
        val editable: Boolean,
        val clickable: Boolean,
        val viewId: String?,
        val text: String?,
    )

    private val elements = ConcurrentHashMap<Pair<String, String>, CachedElement>()
    private val lastPicture = ConcurrentHashMap<String, Pictured>()
    private val windowPackages = ConcurrentHashMap<Int, String>()
    private val spaces = Regex("\\s+")
    private var expectedPackage: String? = null
    private val lastScreenshotAt = AtomicLong(0L)

    /** Copying a picture of the display takes long enough to hold up the main thread. */
    private val background = Dispatchers.Default.asExecutor()

    /** The middle of the window a job last used, for a step that has no place of its own. */
    @Volatile private var middle: Pair<Int, Int>? = null

    /** Who the pointer belongs to. Jobs run one at a time, and each names its bot. */
    @Volatile var botName: String = ""

    /** The whole display, which a picture of it holds too. Before Android 15 the resources leave out its bars. */
    private val display: RectInt?
        get() = service.getSystemService(WindowManager::class.java)?.maximumWindowMetrics?.bounds?.toRectInt()

    override val displayWidth: Int
        get() = display?.width ?: service.resources.displayMetrics.widthPixels

    override val displayHeight: Int
        get() = display?.height ?: service.resources.displayMetrics.heightPixels

    override val isLocked: Boolean
        get() {
            val km = service.getSystemService(KeyguardManager::class.java)
            val pm = service.getSystemService(PowerManager::class.java)
            return (km?.isKeyguardLocked == true) || (pm?.isInteractive == false)
        }

    override val isPaused: Boolean
        get() = CompanionRuntime.isPaused()

    override val setupProblem: String?
        get() = when {
            ScreenService.current()?.phoneScreen !== this ->
                "This phone's screen service is off. Turn on DroverHand Companion in Android Accessibility settings."
            !ScreenNotices.notificationsReady(service) ->
                "Turn on screen status and permission notifications for DroverHand Companion."
            else -> null
        }

    override val phoneName: String
        get() = Build.MODEL?.takeIf { it.isNotBlank() } ?: "this phone"

    override fun conversationDecision(conversationId: String): Boolean? =
        ScreenNotices.decision(conversationId)

    override suspend fun requestConversationConsent(conversationId: String, botName: String): Boolean =
        ScreenNotices.requestConsent(service, conversationId, botName, phoneName)

    override suspend fun listWindows(choices: ScreenChoices): List<ScreenWindowInfo> = withContext(Dispatchers.Main) {
        val homePkg = resolveHomePackage()
        val expected = expectedPackage
        expectedPackage = null
        var current = visibleWindows()
        for (retry in 1..20) {
            if (expected == null || current.any { rootOf(it)?.packageName?.toString() == expected }) break
            delay(50)
            checkAvailable()
            current = visibleWindows()
        }
        windowPackages.clear()
        val mapped = current.mapNotNull { w ->
            if (w.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD ||
                w.type == AccessibilityWindowInfo.TYPE_SPLIT_SCREEN_DIVIDER ||
                w.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY
            ) {
                return@mapNotNull null
            }
            val root = rootOf(w)
            val pkg = root?.packageName?.toString()
            val label = pkg?.let { appLabelFor(it) }
            val refused = ScreenLimits.isRefused(pkg, label, choices)
            if (pkg != null && !refused) windowPackages[w.id] = pkg
            val isHome = !refused && pkg != null && pkg == homePkg && w.type == AccessibilityWindowInfo.TYPE_APPLICATION
            ScreenWindowInfo(
                id = w.id.toString(),
                title = if (refused) null else (w.title?.toString() ?: label),
                app = if (refused) null else label,
                packageName = if (refused) null else pkg,
                active = w.isActive,
                usable = !refused,
                isHome = isHome,
            )
        }
        mapped.sortedWith(compareByDescending<ScreenWindowInfo> { it.usable }.thenByDescending { it.active })
    }

    // Reading asks the app about each node, so it stays off the main thread, which has Stop to answer.
    override suspend fun readTree(windowId: String, find: String?, choices: ScreenChoices): String =
        withContext(Dispatchers.Default) {
            val window = requireAllowedWindow(windowId, choices)
            val bounds = Rect().also { window.getBoundsInScreen(it) }
            val scale = PhonePicture.computeScale(RectInt(bounds.left, bounds.top, bounds.right, bounds.bottom))
            lastPicture.remove(windowId)
            val root = rootOf(window) ?: throw ConnectorRefusedException(
                "That window has no readable content.",
                ConnectorRefusalCodes.NO_TREE,
                // An activity that is just opening has a window before it has content.
                passing = true,
            )
            serializeTree(windowId, window.id, root, scale, find)
        }

    override suspend fun look(
        windowId: String?,
        treeOnly: Boolean,
        find: String?,
        maxSide: Int,
        quality: Int?,
        choices: ScreenChoices,
    ): ScreenLookResult {
        val window = if (windowId != null) {
            withContext(Dispatchers.Default) { requireAllowedWindow(windowId, choices) }
        } else {
            null
        }
        val crop = if (window != null) {
            val r = Rect().also { window.getBoundsInScreen(it) }
            RectInt(r.left, r.top, r.right, r.bottom)
        } else {
            RectInt(0, 0, displayWidth, displayHeight)
        }
        val scale = PhonePicture.computeScale(crop, maxSide)
        if (windowId != null) {
            lastPicture.remove(windowId)
        }

        val tree = if (window != null) {
            withContext(Dispatchers.Default) {
                rootOf(window)?.let { serializeTree(windowId!!, window.id, it, scale, find) }
            }
        } else {
            null
        }

        if (treeOnly) {
            return ScreenLookResult(
                windowId = windowId,
                width = scale.pictureWidth,
                height = scale.pictureHeight,
                tree = tree,
                pictureBytes = null,
            )
        }

        checkCapture(windowId, window?.id, choices, crop)
        val bytes = captureScreenshot(scale, quality)
        checkCapture(windowId, window?.id, choices, crop)
        if (windowId != null && window != null && !isPaused && !isLocked) {
            lastPicture[windowId] = Pictured(window.id, scale)
        }
        val mediaType = if (quality != null) "image/jpeg" else "image/png"
        return ScreenLookResult(
            windowId = windowId,
            width = scale.pictureWidth,
            height = scale.pictureHeight,
            tree = tree,
            pictureBytes = bytes,
            mediaType = mediaType,
        )
    }

    private suspend fun checkCapture(
        windowId: String?,
        pictured: Int?,
        choices: ScreenChoices,
        crop: RectInt,
    ) =
        withContext(Dispatchers.Main) {
            checkAvailable()
            val target = windowId?.let { requireAllowedWindow(it, choices) }
            if (target != null && (target.id != pictured || boundsOf(target) != crop)) {
                throw ConnectorRefusedException("The window moved. Look again.")
            }
            // The display capture includes overlays even when cropped to an application. This app's own
            // are empty or hidden meanwhile.
            val windows = service.windows ?: throw ConnectorRefusedException(PhoneGuide.BAD_PICTURE_SENTENCE)
            for (other in windows) {
                if (target != null && other.layer <= target.layer) continue
                if (other.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY) continue
                val bounds = Rect().also { other.getBoundsInScreen(it) }
                if (!bounds.intersects(crop.left, crop.top, crop.right, crop.bottom)) continue
                if (other.type != AccessibilityWindowInfo.TYPE_APPLICATION && !other.isActive) continue
                val pkg = other.root?.packageName?.toString()
                if (ScreenLimits.isRefused(pkg, pkg?.let { appLabelFor(it) }, choices)) {
                    throw ConnectorRefusedException("A protected window is visible. Read the app's tree instead.")
                }
            }
        }

    private fun pictureForPoint(
        windowId: String,
        window: AccessibilityWindowInfo,
        x: Int,
        y: Int,
    ): Pair<Int, Int> {
        val scale = lastPicture[windowId]?.takeIf { it.windowId == window.id }?.scale
        if (scale == null || scale.crop != boundsOf(window) || x !in 0 until scale.pictureWidth || y !in 0 until scale.pictureHeight) {
            throw ConnectorRefusedException("Look at the window again before touching a point.")
        }
        return PhonePicture.onDisplay(x, y, scale)
    }

    fun clearTargets() {
        elements.clear()
        lastPicture.clear()
        service.overlay.clear()
    }

    /** Shows the person a step as it is done, once nothing refuses it any more. */
    private fun showStep(words: String, place: Pair<Int, Int>? = null, press: Boolean = false) {
        val otherwise = middle ?: (displayWidth / 2 to displayHeight / 2)
        service.overlay.step(ScreenStepWords.label(botName, words), place, otherwise, press)
    }

    override fun showReading() = showStep("Read the window")

    /** Called when Android's windows change. Marks go with their window, and nothing stays over the lock screen. */
    fun windowsChanged() {
        if (service.overlay.isEmpty) return
        if (isLocked) return service.overlay.clear()
        val marked = service.overlay.markedWindow ?: return
        val windows = visibleWindows()
        val window = windows.firstOrNull { it.id == marked }
        val above = if (window == null) emptyList() else windowsAbove(window, windows).map(::boundsOf)
        service.overlay.windowNow(marked, window?.let(::boundsOf), above)
    }

    override suspend fun showMarks(
        windowId: String,
        marks: List<ScreenMark>,
        seconds: Int,
        choices: ScreenChoices,
    ) = withContext(Dispatchers.Main) {
        val window = requireAllowedWindow(windowId, choices)
        val bounds = boundsOf(window)
        val root = if (marks.isEmpty()) null else rootOf(window)
        val passwords = if (root != null && marks.any { it.element == null }) passwordAreas(root) else emptyList()
        val above = windowsAbove(window, visibleWindows()).map(::boundsOf)
        fun ensureSeen(x: Int, y: Int) {
            ensurePointNotCovered(window.id, x, y)
            if (above.any { it.contains(x, y) }) {
                throw ConnectorRefusedException(PhoneGuide.OVERLAY_COVERED_SENTENCE)
            }
        }
        fun point(x: Int, y: Int) = pictureForPoint(windowId, window, x, y).also { ensureSeen(it.first, it.second) }
        // Every place is found before the marks that are up give way.
        val drawings = marks.map { mark ->
            val x = mark.x
            val y = mark.y
            val toX = mark.toX
            val toY = mark.toY
            val target = if (x != null && y != null) {
                ScreenMarkTarget(
                    point = point(x, y),
                    corner = if (toX != null && toY != null) point(toX, toY) else null,
                )
            } else {
                val cached = elements[windowId to mark.element.orEmpty()]?.takeIf { it.windowId == window.id }
                val node = cached?.let { known -> root?.let { findNodeNear(it, known) } }
                    ?: throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                // A mark there would ask the person to fill it in.
                if (node.isPassword) throw ConnectorRefusedException(PhoneGuide.MARK_PASSWORD_SENTENCE)
                val place = boundsOf(node)
                ensureSeen(place.centerX, place.centerY)
                ScreenMarkTarget(element = place)
            }
            MarkGeometry.drawing(mark, target, bounds, service.resources.displayMetrics.density).also { drawing ->
                // A box between two points can have a password field or another window within it.
                if (target.element == null && passwords.any { it.overlaps(drawing.area) || it.contains(drawing.area.left, drawing.area.top) }) {
                    throw ConnectorRefusedException(PhoneGuide.MARK_PASSWORD_SENTENCE)
                }
                if (above.any { it.contains(drawing.area.centerX, drawing.area.centerY) }) {
                    throw ConnectorRefusedException(PhoneGuide.OVERLAY_COVERED_SENTENCE)
                }
            }
        }
        service.overlay.show(window.id, bounds, drawings, seconds)
    }

    override suspend fun clearPicture(windowId: String) {
        lastPicture.remove(windowId)
    }

    override suspend fun click(
        windowId: String,
        element: String?,
        x: Int?,
        y: Int?,
        button: String,
        doubleClick: Boolean,
        choices: ScreenChoices,
    ): String {
        var tapped = -1
        var under: List<Any?>? = null
        val verb = when {
            button == "right" -> "Right-click"
            doubleClick -> "Double-click"
            else -> "Click"
        }
        var words = verb
        val (displayX, displayY) = withContext(Dispatchers.Main) {
            val window = requireAllowedWindow(windowId, choices)
            tapped = window.id
            val spot = if (element != null) {
                val cached = elements[windowId to element]
                if (cached == null || cached.windowId != window.id) {
                    throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                }
                val target = rootOf(window)?.let { findNodeNear(it, cached) }
                    ?: throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                words = ScreenStepWords.named(verb, nameOf(target))
                if (button == "left" && !doubleClick) {
                    // Pressing may take the element away, so its place is read first.
                    val pressed = boundsOf(target)
                    if (performClickableAction(target)) {
                        showStep(words, pressed.centerX to pressed.centerY, press = true)
                        return@withContext Int.MIN_VALUE to Int.MIN_VALUE
                    }
                }
                val place = boundsOf(target)
                ensurePointNotCovered(window.id, place.centerX, place.centerY)
                place.centerX to place.centerY
            } else {
                val px = x ?: throw ConnectorRefusedException("An element id or x, y point is needed.")
                val py = y ?: throw ConnectorRefusedException("An element id or x, y point is needed.")
                val point = pictureForPoint(windowId, window, px, py)
                ensurePointNotCovered(window.id, point.first, point.second)
                point
            }
            if (doubleClick) under = shownAt(window, spot.first, spot.second)
            showStep(words, spot, press = true)
            spot
        }
        if (displayX == Int.MIN_VALUE) return "Clicked element."

        val durationMs = if (button == "right") 650L else 60L
        dispatchTap(displayX.toFloat(), displayY.toFloat(), durationMs)
        if (doubleClick) {
            delay(100L)
            val same = withContext(Dispatchers.Main) {
                try {
                    val window = requireAllowedWindow(windowId, choices)
                    if (window.id == tapped) ensurePointNotCovered(window.id, displayX, displayY)
                    window.id == tapped && shownAt(window, displayX, displayY) == under
                } catch (refused: ConnectorRefusedException) {
                    if (refused.reason != null) throw refused
                    false
                }
            }
            // The first tap changed what is there, and a second one would press that. The first was
            // felt, so this is no refusal: a refused action is one that may be tried again.
            if (!same) return "Tapped once at $displayX,$displayY. That changed the screen."
            afterTouching { dispatchTap(displayX.toFloat(), displayY.toFloat(), 60L) }
        }
        return if (button == "right") "Long-pressed at $displayX,$displayY." else "Tapped at $displayX,$displayY."
    }

    override suspend fun type(
        windowId: String,
        element: String?,
        text: String,
        choices: ScreenChoices,
    ): String = withContext(Dispatchers.Main) {
        val window = requireAllowedWindow(windowId, choices)
        val root = rootOf(window) ?: throw ConnectorRefusedException("That window has no readable content.")
        val target = if (element != null) {
            val cached = elements[windowId to element]
            if (cached == null || cached.windowId != window.id) {
                throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
            }
            findNodeNear(root, cached) ?: throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
        } else {
            root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                ?: throw ConnectorRefusedException("No text field has focus. Name an element to type into.")
        }

        if (target.isPassword) {
            throw ConnectorRefusedException(
                "Bots cannot type into password fields.",
                ConnectorRefusalCodes.NEEDS_PERSON,
            )
        }
        if (!target.isEditable) {
            throw ConnectorRefusedException("That element is not an editable text field.")
        }
        val field = boundsOf(target)
        showStep("Type", field.centerX to field.centerY)
        val existing = typedIn(target)
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, existing + text)
        }
        val ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        if (!ok) throw ConnectorRefusedException("Android refused to set text on that field.")
        "Typed ${text.length} characters."
    }

    override suspend fun key(windowId: String?, keyName: String, choices: ScreenChoices): String =
        withContext(Dispatchers.Main) {
            checkAvailable()
            // Paging is a scroll here and shows itself as one.
            val pages = keyName == "page_up" || keyName == "page_down"
            val done = when (keyName) {
                "super" -> {
                    if (!service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)) {
                        throw ConnectorRefusedException("Android refused the navigation action.")
                    }
                    expectedPackage = resolveHomePackage()
                    "Pressed Home."
                }
                "escape" -> {
                    // Back goes to whatever is in front, which has to be the app the job is about.
                    if (windowId != null && !requireAllowedWindow(windowId, choices).isActive) {
                        throw ConnectorRefusedException("Another app is in front. Look again.", passing = true)
                    }
                    if (!service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)) {
                        throw ConnectorRefusedException("Android refused the navigation action.")
                    }
                    "Pressed Back."
                }
                "menu" -> {
                    if (!service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_RECENTS)) {
                        throw ConnectorRefusedException("Android refused the navigation action.")
                    }
                    "Opened Recents."
                }
                "enter" -> {
                    val window = windowId?.let { requireAllowedWindow(it, choices) }
                    val focused = window?.let { rootOf(it) }?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                    if (focused != null && !focused.isPassword) {
                        if (!focused.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)) {
                            throw ConnectorRefusedException("That field did not accept Enter.")
                        }
                        "Pressed Enter."
                    } else {
                        throw ConnectorRefusedException("No focused field to press Enter in.")
                    }
                }
                "backspace" -> {
                    val window = windowId?.let { requireAllowedWindow(it, choices) }
                    val focused = window?.let { rootOf(it) }?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                    if (focused != null && focused.isEditable && !focused.isPassword) {
                        val current = typedIn(focused)
                        if (current.isNotEmpty()) {
                            val args = Bundle().apply {
                                putCharSequence(
                                    AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                                    current.dropLast(1),
                                )
                            }
                            if (!focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) {
                                throw ConnectorRefusedException("That field did not accept Backspace.")
                            }
                        }
                        "Pressed Backspace."
                    } else {
                        throw ConnectorRefusedException("No editable field focused for Backspace.")
                    }
                }
                "page_up", "page_down" -> {
                    val wid = windowId ?: throw ConnectorRefusedException("A window id is needed for $keyName.")
                    val direction = if (keyName == "page_up") "up" else "down"
                    scroll(wid, direction, 5, null, null, null, choices)
                }
                else -> throw ConnectorRefusedException("Unsupported key: $keyName.")
            }
            if (!pages) showStep(ScreenStepWords.key(keyName))
            done
        }

    override suspend fun scroll(
        windowId: String,
        direction: String,
        clicks: Int,
        element: String?,
        x: Int?,
        y: Int?,
        choices: ScreenChoices,
    ): String {
        val swipe = withContext(Dispatchers.Main) {
            val window = requireAllowedWindow(windowId, choices)
            val rect = Rect().also { window.getBoundsInScreen(it) }.toRectInt()
            val anchor = if (x != null && y != null) {
                pictureForPoint(windowId, window, x, y).also {
                    ensurePointNotCovered(window.id, it.first, it.second)
                }
            } else {
                null
            }
            if (element != null) {
                val cached = elements[windowId to element]?.takeIf { it.windowId == window.id }
                    ?: throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                var node = rootOf(window)?.let { findNodeNear(it, cached) }
                while (node != null && !node.isScrollable) node = node.parent
                val scrollable = node ?: throw ConnectorRefusedException("That element cannot scroll.")
                val place = boundsOf(scrollable)
                showStep("Scroll $direction", place.centerX to place.centerY)
                val action = when (direction) {
                    "up" -> AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_UP
                    "down" -> AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_DOWN
                    "left" -> AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_LEFT
                    else -> AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_RIGHT
                }
                val id = when {
                    action in scrollable.actionList -> action.id
                    direction == "up" || direction == "left" -> AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                    else -> AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                }
                repeat(clicks) {
                    checkAvailable()
                    if (!scrollable.performAction(id)) {
                        if (it == 0) throw ConnectorRefusedException("That element could not scroll further.")
                        return@withContext null
                    }
                }
                return@withContext null
            }
            PhoneSwipe.compute(
                displayWidth = displayWidth,
                displayHeight = displayHeight,
                window = rect,
                direction = direction,
                clicks = clicks,
                anchorX = anchor?.first,
                anchorY = anchor?.second,
            ).also {
                ensurePointNotCovered(window.id, it.startX, it.startY)
                ensurePointNotCovered(window.id, it.endX, it.endY)
                showStep("Scroll $direction", it.startX to it.startY)
            }
        } ?: return "Scrolled $direction."
        dispatchSwipe(swipe.startX.toFloat(), swipe.startY.toFloat(), swipe.endX.toFloat(), swipe.endY.toFloat())
        return "Scrolled $direction."
    }

    override suspend fun touch(
        windowId: String,
        strokes: List<ScreenStroke>,
        choices: ScreenChoices,
    ): String {
        if (strokes.isEmpty() || strokes.any { it.points.isEmpty() }) {
            throw ConnectorRefusedException(PhoneGuide.TOUCH_SENTENCE)
        }
        var touched = -1
        val prepared: List<Pair<List<Pair<Int, Int>>, ScreenStroke>> = withContext(Dispatchers.Main) {
            val window = requireAllowedWindow(windowId, choices)
            touched = window.id
            val raw = Rect().also { window.getBoundsInScreen(it) }.toRectInt()
            val display = RectInt(0, 0, displayWidth, displayHeight)
            val area = RectInt(
                max(raw.left, display.left),
                max(raw.top, display.top),
                min(raw.right, display.right),
                min(raw.bottom, display.bottom),
            )
            val side = max(1, min(area.width, area.height))
            strokes.map { stroke ->
                val places = stroke.points.map { point ->
                    val px = point.x
                    val py = point.y
                    val base = when {
                        point.element != null -> {
                            val cached = elements[windowId to point.element]
                            if (cached == null || cached.windowId != window.id) {
                                throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                            }
                            val place = rootOf(window)?.let { findNodeNear(it, cached) }?.let(::boundsOf)
                                ?: throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                            place.centerX to place.centerY
                        }
                        px != null && py != null -> pictureForPoint(windowId, window, px, py)
                        point.x != null || point.y != null ->
                            throw ConnectorRefusedException("Give both x and y for a point, or neither.")
                        else -> ((area.left + area.right) / 2) to ((area.top + area.bottom) / 2)
                    }
                    val x = (base.first + (point.dx * side).roundToInt())
                        .coerceIn(area.left, max(area.left, area.right - 1))
                    val y = (base.second + (point.dy * side).roundToInt())
                        .coerceIn(area.top, max(area.top, area.bottom - 1))
                    ensurePointNotCovered(window.id, x, y)
                    x to y
                }
                places to stroke
            }.also { fingers ->
                val tap = fingers.all { (places, _) -> places.distinct().size == 1 }
                showStep(if (tap) "Click" else "Drag", fingers.first().first.first(), press = tap)
            }
        }
        if (prepared.size == 1 && prepared[0].second.holdMs > 0 && prepared[0].second.points.size > 1) {
            val places = prepared[0].first
            val stroke = prepared[0].second
            val held = GestureDescription.StrokeDescription(
                pathThrough(listOf(places.first())),
                0L,
                stroke.holdMs.toLong(),
                true,
            )
            touching(
                down = { dispatchGestureSuspend(GestureDescription.Builder().addStroke(held).build()) },
                // The finger rests where it went down.
                lift = { endTouch(held, places.first()) },
            ) {
                afterTouching {
                    withContext(Dispatchers.Main) {
                        if (isPaused || isLocked) throw ConnectorRefusedException("The phone stopped the gesture.")
                        val current = requireAllowedWindow(windowId, choices)
                        if (current.id != touched) {
                            // The hold was felt, so nobody may think that nothing was done.
                            throw ConnectorRefusedException(
                                "Holding opened another window, so nothing was dragged. Look again.",
                                ConnectorRefusalCodes.NEEDS_PERSON,
                            )
                        }
                        for ((x, y) in places) ensurePointNotCovered(current.id, x, y)
                    }
                    val continued = held.continueStroke(
                        pathThrough(places),
                        0L,
                        stroke.ms.toLong(),
                        false,
                    )
                    dispatchGestureSuspend(GestureDescription.Builder().addStroke(continued).build())
                }
            }
            return "Touched ${places.size} place${if (places.size == 1) "" else "s"}."
        }
        val builder = GestureDescription.Builder()
        for ((places, stroke) in prepared) {
            val duration = (stroke.holdMs + stroke.ms).toLong().coerceAtLeast(1L)
            val description = GestureDescription.StrokeDescription(
                pathThrough(places),
                stroke.startMs.toLong(),
                duration,
            )
            builder.addStroke(description)
        }
        dispatchGestureSuspend(builder.build())
        return "Touched ${prepared.size} finger${if (prepared.size == 1) "" else "s"}."
    }

    override suspend fun prepareOpen(launch: PhoneLaunch, choices: ScreenChoices): suspend () -> String {
        val pm = service.packageManager
        val pkg: String
        val start: Intent
        if (launch.isLink) {
            val view = Intent(Intent.ACTION_VIEW, Uri.parse(launch.target)).addCategory(Intent.CATEGORY_BROWSABLE)
            pkg = pm.resolveActivity(view, PackageManager.MATCH_DEFAULT_ONLY)?.activityInfo?.packageName
                ?: throw ConnectorRefusedException("No app can open that web link.")
            if (pkg == "android") throw ConnectorRefusedException("Choose a default browser on the phone first.")
            start = view.setPackage(pkg)
        } else {
            val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            val apps = pm.queryIntentActivities(launcher, 0).flatMap { entry ->
                val info = entry.activityInfo
                listOf(
                    PhoneApp(entry.loadLabel(pm).toString(), info.packageName, info.name),
                    PhoneApp(info.applicationInfo.loadLabel(pm).toString(), info.packageName),
                )
            }
            val chosen = launch.namedApp(apps)
            pkg = chosen.packageName
            start = chosen.activity?.let { launcher.setClassName(pkg, it) }
                ?: pm.getLaunchIntentForPackage(pkg)
                ?: throw ConnectorRefusedException("Android could not start that app.")
        }
        val label = appLabelFor(pkg)
        fun checkTarget(settings: ScreenChoices) {
            if (ScreenLimits.isRefused(pkg, label, settings)) {
                throw ConnectorRefusedException(ScreenLimits.refusalSentence(ScreenLimits.limitFor(pkg, label), label))
            }
        }
        checkTarget(choices)
        return {
            withContext(Dispatchers.Main) {
                checkAvailable()
                checkTarget(CompanionRuntime.state.value.settings.toScreenChoices())
                service.startActivity(start.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                expectedPackage = pkg
                showStep(ScreenStepWords.named("Open", label))
                "Opened $label."
            }
        }
    }

    override suspend fun writeClipboard(text: String): String = withContext(Dispatchers.Main) {
        checkAvailable()
        val cm = service.getSystemService(ClipboardManager::class.java)
            ?: throw ConnectorRefusedException("Clipboard service is unavailable.")
        cm.setPrimaryClip(ClipData.newPlainText("DroverHand", text))
        "Copied ${text.length} characters to the clipboard."
    }

    override suspend fun readNotifications(choices: ScreenChoices): LocalScreenNotificationsResult {
        checkAvailable()
        val reader = NotificationReader.current()
            ?: throw ConnectorRefusedException(PhoneGuide.NOTIFICATION_ACCESS_SENTENCE)
        val raw = reader.snapshot()
        return ScreenNotifications.shape(raw) { n ->
            ScreenLimits.isRefused(n.packageName, n.app, choices)
        }
    }

    /** What a field holds. An empty field reports its hint as its text, and nobody typed that. */
    private fun typedIn(field: AccessibilityNodeInfo): String =
        if (field.isShowingHintText) "" else field.text?.toString().orEmpty()

    private fun checkAvailable() {
        if (isPaused) throw ConnectorRefusedException(PhoneGuide.PAUSED_SENTENCE, ConnectorRefusalCodes.PAUSED)
        if (isLocked) throw ConnectorRefusedException(PhoneGuide.LOCKED_GUIDE_SENTENCE, ConnectorRefusalCodes.NEEDS_PERSON)
        setupProblem?.let { throw ConnectorRefusedException(it, ConnectorRefusalCodes.NEEDS_PERSON) }
    }

    private fun visibleWindows(): List<AccessibilityWindowInfo> {
        val windows = service.windows.orEmpty()
        val active = service.rootInActiveWindow?.window
        return if (active != null && windows.none { it.id == active.id }) windows + active else windows
    }

    private fun rootOf(window: AccessibilityWindowInfo): AccessibilityNodeInfo? =
        window.root ?: service.rootInActiveWindow?.takeIf { it.windowId == window.id }

    private fun requireAllowedWindow(windowId: String, choices: ScreenChoices): AccessibilityWindowInfo {
        checkAvailable()
        val id = windowId.toIntOrNull()
            ?: throw ConnectorRefusedException("Invalid window id: $windowId.")
        val visible = visibleWindows()
        val followed = PhoneWindows.follow(
            id,
            windowPackages[id],
            visible.map {
                PhoneWindow(
                    id = it.id,
                    packageName = rootOf(it)?.packageName?.toString(),
                    layer = it.layer,
                    active = it.isActive,
                    application = it.type == AccessibilityWindowInfo.TYPE_APPLICATION,
                    bounds = boundsOf(it),
                )
            },
        )
        val window = visible.firstOrNull { it.id == followed?.id }
            ?: throw ConnectorRefusedException(
                "That window is no longer on the screen. List windows again.",
                passing = true,
            )
        val pkg = rootOf(window)?.packageName?.toString()
        val label = pkg?.let { appLabelFor(it) }
        val limit = ScreenLimits.limitFor(pkg, label)
        if (ScreenLimits.isRefused(pkg, label, choices)) {
            // A window that is just opening or closing has no content yet, so nothing names its app.
            throw ConnectorRefusedException(ScreenLimits.refusalSentence(limit, label), passing = pkg == null)
        }
        if (pkg != null) windowPackages[id] = pkg
        middle = boundsOf(window).let { it.centerX to it.centerY }
        return window
    }

    private fun boundsOf(window: AccessibilityWindowInfo): RectInt =
        Rect().also { window.getBoundsInScreen(it) }.toRectInt()

    private fun boundsOf(node: AccessibilityNodeInfo): RectInt =
        Rect().also { node.getBoundsInScreen(it) }.toRectInt()

    private fun ensurePointNotCovered(targetWindowId: Int, displayX: Int, displayY: Int) {
        val windows = visibleWindows()
        val target = windows.firstOrNull { it.id == targetWindowId }
            ?: throw ConnectorRefusedException(PhoneGuide.OVERLAY_COVERED_SENTENCE)
        val bounds = Rect().also { target.getBoundsInScreen(it) }
        if (!bounds.contains(displayX, displayY)) throw ConnectorRefusedException(PhoneGuide.OVERLAY_COVERED_SENTENCE)
        val targetLayer = target.layer
        for (other in windows) {
            if (other.id == targetWindowId) continue
            // The bot's own pointer and marks are such an overlay, and let every touch through.
            if (other.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY) continue
            if (other.layer <= targetLayer) continue
            val r = Rect().also { other.getBoundsInScreen(it) }
            if (r.contains(displayX, displayY)) {
                throw ConnectorRefusedException(PhoneGuide.OVERLAY_COVERED_SENTENCE)
            }
        }
    }

    private fun childrenOf(node: AccessibilityNodeInfo): Sequence<AccessibilityNodeInfo> =
        (0 until node.childCount).asSequence().mapNotNull { node.getChild(it) }

    private suspend fun serializeTree(
        asked: String,
        windowId: Int,
        root: AccessibilityNodeInfo,
        scale: PhonePicture.PictureScale,
        find: String?,
    ): String {
        elements.keys.removeIf { it.first == asked }
        val lines = mutableListOf<String>()
        val filter = find?.trim()?.lowercase()?.takeIf { it.isNotEmpty() }
        var counter = 0

        val whole = walkTree(root, ::childrenOf) { node, depth ->
            val rect = Rect().also { node.getBoundsInScreen(it) }
            val r = rect.toRectInt()
            if (r.width > 0 && r.height > 0) {
                val kind = node.className?.toString()?.substringAfterLast('.') ?: "View"
                val text = if (node.isPassword) {
                    null
                } else {
                    wordsOf(node)
                }
                val actionable = node.isClickable || node.isEditable || node.isCheckable || node.isScrollable
                if (text != null || actionable) {
                    counter++
                    val id = "e$counter"
                    elements[asked to id] = CachedElement(
                        windowId = windowId,
                        kind = node.className?.toString(),
                        bounds = r,
                        password = node.isPassword,
                        editable = node.isEditable,
                        clickable = node.isClickable,
                        viewId = node.viewIdResourceName,
                        text = text,
                    )
                    val (px, py) = PhonePicture.inPicture(r.centerX, r.centerY, scale)
                    val flags = buildList {
                        if (node.isChecked) add("checked")
                        if (!node.isEnabled) add("disabled")
                        if (node.isFocused) add("focused")
                        if (node.isPassword) add("password")
                    }.joinToString(",")
                    val flagStr = if (flags.isNotEmpty()) " [$flags]" else ""
                    val labelStr = if (text != null) " \"$text\"" else ""
                    val line = "${"  ".repeat(depth.coerceAtMost(8))}$id $kind$labelStr$flagStr at $px,$py"
                    if (filter == null || line.lowercase().contains(filter)) {
                        lines.add(line)
                    }
                }
            }
            true
        }
        val tree = lines.joinToString("\n").take(ConnectorLimits.MAX_TREE_CHARACTERS)
        return if (whole) tree else "$tree\n${PhoneGuide.TREE_CUT_LINE}".trimStart('\n')
    }

    private fun wordsOf(node: AccessibilityNodeInfo): String? =
        (node.text?.toString() ?: node.contentDescription?.toString())
            ?.replace(spaces, " ")
            ?.trim()
            ?.take(ConnectorLimits.MAX_NODE_TEXT_CHARACTERS)
            ?.takeIf { it.isNotEmpty() }

    /**
     * The element where it was, or the one element of the same kind, size and words when the window
     * is still sliding. Two that fit are no answer. A control that now says something else is another
     * control, even in the same place. A text field stays itself while its text changes. It reads as far
     * as the tree a bot was given does, and what it did not read could be a second one that fits.
     */
    private suspend fun findNodeNear(root: AccessibilityNodeInfo, cached: CachedElement): AccessibilityNodeInfo? {
        val moved = mutableListOf<AccessibilityNodeInfo>()
        var there: AccessibilityNodeInfo? = null
        val whole = walkTree(root, ::childrenOf) { node, _ ->
            val r = boundsOf(node)
            if (node.className?.toString() == cached.kind && node.viewIdResourceName == cached.viewId &&
                node.isPassword == cached.password && node.isEditable == cached.editable &&
                node.isClickable == cached.clickable
            ) {
                val same = node.isPassword || wordsOf(node) == cached.text
                if (r == cached.bounds && (same || node.isEditable)) there = node
                if (same && cached.text != null && !node.isPassword &&
                    r.width == cached.bounds.width && r.height == cached.bounds.height
                ) {
                    moved.add(node)
                }
            }
            there == null
        }
        return there ?: moved.singleOrNull()?.takeIf { whole }
    }

    private fun performClickableAction(node: AccessibilityNodeInfo): Boolean {
        var current: AccessibilityNodeInfo? = node
        while (current != null) {
            if (current.isClickable) {
                return current.performAction(AccessibilityNodeInfo.ACTION_CLICK)
            }
            current = current.parent
        }
        return false
    }

    /** What the person sees named there. What they typed into a field is not its name. */
    private fun nameOf(node: AccessibilityNodeInfo): String? = when {
        node.isPassword -> null
        node.isEditable -> (node.contentDescription ?: node.hintText)?.toString()
        else -> wordsOf(node)
    }

    /**
     * The picture of a step for the person's own conversation, with the pointer and the marks drawn
     * into it, or null when there may be none. It is best effort, and cancelled by the next job.
     */
    suspend fun frame(windowId: String, choices: ScreenChoices, sinceMs: Long): ByteArray? =
        withContext(Dispatchers.Default) {
            // Android 11 allows one picture a second, so this one would hold up the bot's next look.
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return@withContext null
            val window = requireAllowedWindow(windowId, choices)
            val crop = boundsOf(window)
            if (crop.width == 0 || crop.height == 0 || showsPassword(window)) return@withContext null
            val seen = service.overlay.forPicture(window.id, crop, sinceMs)
            val alone = Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE
            val raw = if (alone) {
                captureWindow(window.id)
            } else {
                checkCapture(windowId, window.id, choices, crop)
                if (isCovered(window, crop)) return@withContext null
                captureDisplay()
            } ?: return@withContext null
            try {
                // The window may have changed while its picture was taken.
                checkCapture(windowId, window.id, choices, crop)
                val now = requireAllowedWindow(windowId, choices)
                if (now.id != window.id || showsPassword(now)) return@withContext null
                if (!alone && isCovered(now, crop)) return@withContext null
                val picture = drawFrame(raw, crop, alone, seen) ?: return@withContext null
                checkAvailable()
                picture
            } finally {
                raw.recycle()
            }
        }

    private fun drawFrame(raw: Bitmap, crop: RectInt, alone: Boolean, seen: ScreenFeedback.View): ByteArray? {
        // A window's own picture may have a margin for its shadow, the same on opposite sides.
        val left = if (alone) (raw.width - crop.width) / 2 else crop.left
        val top = if (alone) (raw.height - crop.height) / 2 else crop.top
        val from = Rect(left, top, left + crop.width, top + crop.height)
        if (!Rect(0, 0, raw.width, raw.height).contains(from)) return null
        val scale = PhonePicture.computeScale(crop, ScreenFrames.MAX_SIDE)
        val picture = Bitmap.createBitmap(scale.pictureWidth, scale.pictureHeight, Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(picture)
            canvas.drawBitmap(
                raw,
                from,
                Rect(0, 0, picture.width, picture.height),
                Paint(Paint.FILTER_BITMAP_FLAG),
            )
            canvas.scale(scale.scale.toFloat(), scale.scale.toFloat())
            canvas.translate(-crop.left.toFloat(), -crop.top.toFloat())
            FeedbackPainter(service).draw(canvas, seen, crop)
            val out = ByteArrayOutputStream()
            picture.compress(Bitmap.CompressFormat.JPEG, ScreenFrames.QUALITY, out)
            return out.toByteArray()
        } finally {
            picture.recycle()
        }
    }

    /** True as well when that cannot be told, since a picture may only leave when it is known. */
    private suspend fun showsPassword(window: AccessibilityWindowInfo): Boolean {
        val stack = ArrayDeque<AccessibilityNodeInfo>()
        stack.add(rootOf(window) ?: return true)
        var read = 0
        while (stack.isNotEmpty()) {
            currentCoroutineContext().ensureActive()
            if (++read > ConnectorLimits.MAX_TREE_NODES) return true
            val node = stack.removeLast()
            if (node.isPassword) return true
            for (i in 0 until node.childCount) stack.addLast(node.getChild(i) ?: return true)
        }
        return false
    }

    private suspend fun passwordAreas(root: AccessibilityNodeInfo): List<RectInt> {
        val stack = ArrayDeque(listOf(root))
        val found = mutableListOf<RectInt>()
        var read = 0
        while (stack.isNotEmpty()) {
            val node = stack.removeLast()
            if (node.isPassword) found.add(boundsOf(node))
            for (i in 0 until node.childCount) {
                // Each child is a question to the app, so it is what counts.
                currentCoroutineContext().ensureActive()
                if (++read > ConnectorLimits.MAX_TREE_NODES) {
                    throw ConnectorRefusedException(PhoneGuide.MARK_CROWDED_SENTENCE)
                }
                node.getChild(i)?.let(stack::addLast)
            }
        }
        return found
    }

    /** The windows over [window], but for the ones of this app that show the pointer and the marks. */
    private fun windowsAbove(window: AccessibilityWindowInfo, all: List<AccessibilityWindowInfo>) = all.filter {
        it.id != window.id && it.layer > window.layer && !ScreenOverlay.isOwn(it)
    }

    /**
     * A picture of the display also holds what lies over the window: another app, a notification or the
     * keyboard with its suggestions. Only the bars of the system are over every app.
     */
    private fun isCovered(window: AccessibilityWindowInfo, crop: RectInt): Boolean {
        val display = display ?: return true
        val density = service.resources.displayMetrics.density
        return windowsAbove(window, visibleWindows()).any {
            val bounds = boundsOf(it)
            val bar = it.type == AccessibilityWindowInfo.TYPE_SYSTEM && ScreenFrames.isSystemBar(bounds, display, density)
            !bar && bounds.overlaps(crop)
        }
    }

    /** One window without what lies over it. Android counts these apart from pictures of the display. */
    @RequiresApi(Build.VERSION_CODES.UPSIDE_DOWN_CAKE)
    private suspend fun captureWindow(id: Int): Bitmap? =
        // The app draws this one itself, and one that hangs never answers.
        withTimeoutOrNull(2_000L) { pictureFrom { service.takeScreenshotOfWindow(id, background, it) } }

    /** The picture that [ask] gets from Android. One that comes after its job was given up is freed at once. */
    private suspend fun pictureFrom(ask: (AccessibilityService.TakeScreenshotCallback) -> Unit): Bitmap? =
        suspendCancellableCoroutine { waiting ->
            ask(object : AccessibilityService.TakeScreenshotCallback {
                override fun onSuccess(screenshot: AccessibilityService.ScreenshotResult) {
                    val copy = screenshot.hardwareBuffer.use { buffer ->
                        if (!waiting.isActive) return
                        val hardware = Bitmap.wrapHardwareBuffer(buffer, screenshot.colorSpace)
                        try {
                            hardware?.copy(Bitmap.Config.ARGB_8888, false)
                        } finally {
                            hardware?.recycle()
                        }
                    }
                    waiting.resume(copy) { _, unused, _ -> unused?.recycle() }
                }

                override fun onFailure(errorCode: Int) {
                    waiting.resume(null) { _, _, _ -> }
                }
            })
        }

    private suspend fun captureDisplay(): Bitmap? {
        val minIntervalMs = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) 350L else 1100L
        val elapsed = System.currentTimeMillis() - lastScreenshotAt.get()
        if (elapsed in 0 until minIntervalMs) {
            delay(minIntervalMs - elapsed)
        }
        return service.overlay.without {
            lastScreenshotAt.set(System.currentTimeMillis())
            pictureFrom { service.takeScreenshot(Display.DEFAULT_DISPLAY, background, it) }
        }
    }

    private suspend fun captureScreenshot(scale: PhonePicture.PictureScale, quality: Int?): ByteArray {
        val raw = captureDisplay() ?: throw ConnectorRefusedException("Android could not take a screenshot right now.")
        return withContext(Dispatchers.Default) {
            try {
                val cropLeft = scale.crop.left.coerceIn(0, (raw.width - 1).coerceAtLeast(0))
                val cropTop = scale.crop.top.coerceIn(0, (raw.height - 1).coerceAtLeast(0))
                val cropW = scale.crop.width.coerceIn(1, (raw.width - cropLeft).coerceAtLeast(1))
                val cropH = scale.crop.height.coerceIn(1, (raw.height - cropTop).coerceAtLeast(1))
                val cropped = Bitmap.createBitmap(raw, cropLeft, cropTop, cropW, cropH)
                val scaled = if (cropped.width != scale.pictureWidth || cropped.height != scale.pictureHeight) {
                    Bitmap.createScaledBitmap(cropped, scale.pictureWidth, scale.pictureHeight, true).also {
                        if (it !== cropped) cropped.recycle()
                    }
                } else {
                    cropped
                }
                val out = ByteArrayOutputStream()
                if (quality != null) {
                    scaled.compress(Bitmap.CompressFormat.JPEG, quality.coerceIn(30, 95), out)
                } else {
                    scaled.compress(Bitmap.CompressFormat.PNG, 100, out)
                }
                scaled.recycle()
                out.toByteArray()
            } finally {
                raw.recycle()
            }
        }
    }

    /** What is drawn at a point: the innermost element there, or null where the window names none. */
    private fun shownAt(window: AccessibilityWindowInfo, x: Int, y: Int): List<Any?>? {
        var found: AccessibilityNodeInfo? = null
        fun visit(node: AccessibilityNodeInfo) {
            val bounds = boundsOf(node)
            if (x !in bounds.left until bounds.right || y !in bounds.top until bounds.bottom) return
            found = node
            for (i in 0 until node.childCount) node.getChild(i)?.let(::visit)
        }
        rootOf(window)?.let(::visit)
        return found?.let {
            val words = if (it.isPassword || it.isEditable) null else wordsOf(it)
            listOf(it.className?.toString(), it.viewIdResourceName, words, boundsOf(it))
        }
    }

    /** What follows a touch that was felt. A failure now may not read as if nothing was done. */
    private suspend fun <T> afterTouching(rest: suspend () -> T): T = try {
        rest()
    } catch (refused: ConnectorRefusedException) {
        if (refused.reason != null) throw refused
        throw ConnectorRefusedException(
            "Only part of the touch was done. ${refused.message.orEmpty()}",
            ConnectorRefusalCodes.NEEDS_PERSON,
        )
    }

    private suspend fun dispatchTap(x: Float, y: Float, durationMs: Long) {
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs)
        dispatchGestureSuspend(GestureDescription.Builder().addStroke(stroke).build())
    }

    private suspend fun dispatchSwipe(x1: Float, y1: Float, x2: Float, y2: Float) {
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 280L)
        dispatchGestureSuspend(GestureDescription.Builder().addStroke(stroke).build())
    }

    private fun pathThrough(places: List<Pair<Int, Int>>): Path {
        val path = Path()
        val first = places.first()
        path.moveTo(first.first.toFloat(), first.second.toFloat())
        if (places.size == 1) {
            path.lineTo(first.first.toFloat(), first.second.toFloat())
        } else {
            for (index in 1 until places.size) {
                path.lineTo(places[index].first.toFloat(), places[index].second.toFloat())
            }
        }
        return path
    }

    private suspend fun dispatchGestureSuspend(gesture: GestureDescription) {
        val done = CompletableDeferred<Boolean>()
        try {
            val started = withContext(Dispatchers.Main) {
                checkAvailable()
                service.dispatchGesture(
                    gesture,
                    object : AccessibilityService.GestureResultCallback() {
                        override fun onCompleted(gestureDescription: GestureDescription?) {
                            done.complete(true)
                        }

                        override fun onCancelled(gestureDescription: GestureDescription?) {
                            done.complete(false)
                        }
                    },
                    null,
                )
            }
            if (!started) throw ConnectorRefusedException("Android could not start that gesture.")
            if (!done.await()) {
                // Part of it may have been felt, so it is not one that may be tried again.
                throw ConnectorRefusedException("That gesture was cancelled.", ConnectorRefusalCodes.NEEDS_PERSON)
            }
        } catch (cancelled: CancellationException) {
            // Stop, a touch or the end of the job. A touch can take half a minute, and its fingers are still down.
            // Going on from a finger that never was makes Android cancel what is there and touch nothing.
            endTouch(GestureDescription.StrokeDescription(pathThrough(listOf(0 to 0)), 0L, 1L, true), 0 to 0)
            throw cancelled
        }
    }

    /** Lifts the finger of [stroke] at [place]. It has no check and no answer to wait for: a finger never stays down. */
    private suspend fun endTouch(stroke: GestureDescription.StrokeDescription, place: Pair<Int, Int>) =
        withContext(NonCancellable + Dispatchers.Main) {
            try {
                val lift = stroke.continueStroke(pathThrough(listOf(place)), 0L, 1L, false)
                service.dispatchGesture(GestureDescription.Builder().addStroke(lift).build(), null, null)
            } catch (_: Exception) {
                // The service is gone, and its touches with it.
            }
        }

    private fun resolveHomePackage(): String? {
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
        return service.packageManager.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY)?.activityInfo?.packageName
            ?.takeUnless { it == "android" }
    }

    private fun appLabelFor(packageName: String): String = try {
        val info = service.packageManager.getApplicationInfo(packageName, 0)
        service.packageManager.getApplicationLabel(info).toString()
    } catch (_: Exception) {
        packageName
    }

    private fun Rect.toRectInt(): RectInt = RectInt(left, top, right, bottom)
}
