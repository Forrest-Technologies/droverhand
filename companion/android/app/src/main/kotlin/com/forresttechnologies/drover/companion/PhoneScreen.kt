package com.forresttechnologies.drover.companion

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.app.KeyguardManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.view.Display
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import com.forresttechnologies.drover.companion.core.ConnectorLimits
import com.forresttechnologies.drover.companion.core.ConnectorRefusalCodes
import com.forresttechnologies.drover.companion.core.ConnectorRefusedException
import com.forresttechnologies.drover.companion.core.LocalScreenNotificationsResult
import com.forresttechnologies.drover.companion.core.PhoneGuide
import com.forresttechnologies.drover.companion.core.PhonePicture
import com.forresttechnologies.drover.companion.core.PhoneSwipe
import com.forresttechnologies.drover.companion.core.RectInt
import com.forresttechnologies.drover.companion.core.ScreenChoices
import com.forresttechnologies.drover.companion.core.ScreenDriver
import com.forresttechnologies.drover.companion.core.ScreenLimits
import com.forresttechnologies.drover.companion.core.ScreenLookResult
import com.forresttechnologies.drover.companion.core.ScreenNotifications
import com.forresttechnologies.drover.companion.core.ScreenStroke
import com.forresttechnologies.drover.companion.core.ScreenWindowInfo
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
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

    private data class CachedElement(
        val windowId: String,
        val bounds: RectInt,
        val password: Boolean,
        val editable: Boolean,
        val clickable: Boolean,
        val viewId: String?,
        val text: String?,
    )

    private val elements = ConcurrentHashMap<String, CachedElement>()
    private val lastPictureScale = ConcurrentHashMap<String, PhonePicture.PictureScale>()
    private val lastScreenshotAt = AtomicLong(0L)

    override val displayWidth: Int
        get() = service.resources.displayMetrics.widthPixels

    override val displayHeight: Int
        get() = service.resources.displayMetrics.heightPixels

    override val isLocked: Boolean
        get() {
            val km = service.getSystemService(KeyguardManager::class.java)
            val pm = service.getSystemService(PowerManager::class.java)
            return (km?.isKeyguardLocked == true) || (pm?.isInteractive == false)
        }

    override val isPaused: Boolean
        get() = CompanionRuntime.isPaused()

    override val phoneName: String
        get() = Build.MODEL?.takeIf { it.isNotBlank() } ?: "this phone"

    override fun conversationDecision(conversationId: String): Boolean? =
        ScreenNotices.decision(conversationId)

    override suspend fun requestConversationConsent(conversationId: String, botName: String): Boolean =
        ScreenNotices.requestConsent(service, conversationId, botName, phoneName)

    override suspend fun listWindows(choices: ScreenChoices): List<ScreenWindowInfo> = withContext(Dispatchers.Main) {
        val homePkg = resolveHomePackage()
        val raw = service.windows ?: emptyList()
        val mapped = raw.mapNotNull { w ->
            if (w.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD ||
                w.type == AccessibilityWindowInfo.TYPE_SPLIT_SCREEN_DIVIDER ||
                w.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY
            ) {
                return@mapNotNull null
            }
            val root = w.root
            val pkg = root?.packageName?.toString()
            val label = pkg?.let { appLabelFor(it) }
            val refused = ScreenLimits.isRefused(pkg, label, choices)
            val isHome = !refused && pkg != null && pkg == homePkg
            ScreenWindowInfo(
                id = w.id.toString(),
                title = if (refused) null else (w.title?.toString() ?: label),
                app = if (refused) null else label,
                packageName = pkg,
                active = w.isActive,
                usable = !refused,
                isHome = isHome,
            )
        }
        mapped.sortedWith(compareByDescending<ScreenWindowInfo> { it.usable }.thenByDescending { it.active })
    }

    override suspend fun readTree(windowId: String, find: String?, choices: ScreenChoices): String =
        withContext(Dispatchers.Main) {
            val window = requireAllowedWindow(windowId, choices)
            val bounds = Rect().also { window.getBoundsInScreen(it) }
            val scale = PhonePicture.computeScale(RectInt(bounds.left, bounds.top, bounds.right, bounds.bottom))
            lastPictureScale.remove(windowId)
            val root = window.root ?: throw ConnectorRefusedException("That window has no readable content.")
            serializeTree(windowId, root, scale, find)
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
            withContext(Dispatchers.Main) { requireAllowedWindow(windowId, choices) }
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
            lastPictureScale.remove(windowId)
        }

        val tree = if (window != null) {
            withContext(Dispatchers.Main) {
                window.root?.let { serializeTree(windowId!!, it, scale, find) }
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

        val bytes = captureScreenshot(scale, quality)
        if (windowId != null && !isPaused && !isLocked) lastPictureScale[windowId] = scale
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

    private fun pictureForPoint(windowId: String, bounds: RectInt, x: Int, y: Int): Pair<Int, Int> {
        val scale = lastPictureScale[windowId]
        if (scale == null || scale.crop != bounds || x !in 0 until scale.pictureWidth || y !in 0 until scale.pictureHeight) {
            throw ConnectorRefusedException("Look at the window again before touching a point.")
        }
        return PhonePicture.onDisplay(x, y, scale)
    }

    override suspend fun clearPicture(windowId: String) {
        lastPictureScale.remove(windowId)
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
        val (displayX, displayY) = withContext(Dispatchers.Main) {
            val window = requireAllowedWindow(windowId, choices)
            if (element != null) {
                val cached = elements[element]
                if (cached == null || cached.windowId != windowId) {
                    throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                }
                if (button == "left" && !doubleClick) {
                    val root = window.root
                    val target = root?.let { findNodeNear(it, cached) }
                    if (target != null && performClickableAction(target)) {
                        return@withContext Int.MIN_VALUE to Int.MIN_VALUE
                    }
                }
                cached.bounds.centerX to cached.bounds.centerY
            } else {
                val px = x ?: throw ConnectorRefusedException("An element id or x, y point is needed.")
                val py = y ?: throw ConnectorRefusedException("An element id or x, y point is needed.")
                val bounds = Rect().also { window.getBoundsInScreen(it) }.toRectInt()
                val point = pictureForPoint(windowId, bounds, px, py)
                ensurePointNotCovered(window.id, point.first, point.second)
                point
            }
        }
        if (displayX == Int.MIN_VALUE) return "Clicked element."

        val durationMs = if (button == "right") 650L else 60L
        dispatchTap(displayX.toFloat(), displayY.toFloat(), durationMs)
        if (doubleClick) {
            delay(100L)
            dispatchTap(displayX.toFloat(), displayY.toFloat(), 60L)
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
        val root = window.root ?: throw ConnectorRefusedException("That window has no readable content.")
        val target = if (element != null) {
            val cached = elements[element]
            if (cached == null || cached.windowId != windowId) {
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
        val existing = target.text?.toString().orEmpty()
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, existing + text)
        }
        val ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        if (!ok) throw ConnectorRefusedException("Android refused to set text on that field.")
        "Typed ${text.length} characters."
    }

    override suspend fun key(windowId: String?, keyName: String, choices: ScreenChoices): String =
        withContext(Dispatchers.Main) {
            when (keyName) {
                "super" -> {
                    service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)
                    "Pressed Home."
                }
                "escape" -> {
                    service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
                    "Pressed Back."
                }
                "menu" -> {
                    service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_RECENTS)
                    "Opened Recents."
                }
                "enter" -> {
                    val window = windowId?.let { requireAllowedWindow(it, choices) }
                    val focused = window?.root?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                    if (focused != null && !focused.isPassword) {
                        focused.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
                        "Pressed Enter."
                    } else {
                        throw ConnectorRefusedException("No focused field to press Enter in.")
                    }
                }
                "backspace" -> {
                    val window = windowId?.let { requireAllowedWindow(it, choices) }
                    val focused = window?.root?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
                    if (focused != null && focused.isEditable && !focused.isPassword) {
                        val current = focused.text?.toString().orEmpty()
                        if (current.isNotEmpty()) {
                            val args = Bundle().apply {
                                putCharSequence(
                                    AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,
                                    current.dropLast(1),
                                )
                            }
                            focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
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
                pictureForPoint(windowId, rect, x, y).also {
                    ensurePointNotCovered(window.id, it.first, it.second)
                }
            } else {
                null
            }
            PhoneSwipe.compute(
                displayWidth = displayWidth,
                displayHeight = displayHeight,
                window = rect,
                direction = direction,
                clicks = clicks,
                anchorX = anchor?.first,
                anchorY = anchor?.second,
            )
        }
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
        val prepared: List<Pair<List<Pair<Int, Int>>, ScreenStroke>> = withContext(Dispatchers.Main) {
            val window = requireAllowedWindow(windowId, choices)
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
                            val cached = elements[point.element]
                            if (cached == null || cached.windowId != windowId) {
                                throw ConnectorRefusedException(PhoneGuide.STALE_ELEMENT_SENTENCE)
                            }
                            cached.bounds.centerX to cached.bounds.centerY
                        }
                        px != null && py != null -> pictureForPoint(windowId, raw, px, py)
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
            dispatchGestureSuspend(GestureDescription.Builder().addStroke(held).build())
            var moved = false
            try {
                withContext(Dispatchers.Main) {
                    if (isPaused || isLocked) throw ConnectorRefusedException("The phone stopped the gesture.")
                    val current = requireAllowedWindow(windowId, choices)
                    for ((x, y) in places) ensurePointNotCovered(current.id, x, y)
                }
                val continued = held.continueStroke(
                    pathThrough(places),
                    0L,
                    stroke.ms.toLong(),
                    false,
                )
                dispatchGestureSuspend(GestureDescription.Builder().addStroke(continued).build())
                moved = true
            } finally {
                if (!moved) {
                    try {
                        val lift = held.continueStroke(
                            pathThrough(listOf(places.first())),
                            0L,
                            1L,
                            false,
                        )
                        dispatchGestureSuspend(GestureDescription.Builder().addStroke(lift).build())
                    } catch (_: Exception) {
                        // Android already ended the touch, which lifts its fingers.
                    }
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

    override suspend fun open(target: String, choices: ScreenChoices): String = withContext(Dispatchers.Main) {
        val trimmed = target.trim()
        if (trimmed.startsWith("https://", ignoreCase = true) || trimmed.startsWith("http://", ignoreCase = true)) {
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(trimmed)).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            service.startActivity(intent)
            return@withContext "Opened link $trimmed."
        }
        val pm = service.packageManager
        val launchIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = pm.queryIntentActivities(launchIntent, 0)
        val lower = trimmed.lowercase()
        val match = apps.firstOrNull { it.activityInfo.packageName.equals(trimmed, ignoreCase = true) }
            ?: apps.firstOrNull { it.loadLabel(pm).toString().equals(trimmed, ignoreCase = true) }
            ?: apps.firstOrNull { it.loadLabel(pm).toString().lowercase().startsWith(lower) }
            ?: apps.firstOrNull { it.loadLabel(pm).toString().lowercase().contains(lower) }
            ?: throw ConnectorRefusedException("No launchable app matched \"$trimmed\".")

        val pkg = match.activityInfo.packageName
        val label = match.loadLabel(pm).toString()
        val limit = ScreenLimits.limitFor(pkg, label)
        if (ScreenLimits.isRefused(pkg, label, choices)) {
            throw ConnectorRefusedException(ScreenLimits.refusalSentence(limit, label))
        }
        val start = pm.getLaunchIntentForPackage(pkg)
            ?: throw ConnectorRefusedException("Android could not start $label.")
        start.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        service.startActivity(start)
        "Opened $label."
    }

    override suspend fun writeClipboard(text: String): String = withContext(Dispatchers.Main) {
        val cm = service.getSystemService(ClipboardManager::class.java)
            ?: throw ConnectorRefusedException("Clipboard service is unavailable.")
        cm.setPrimaryClip(ClipData.newPlainText("DroverHand", text))
        "Copied ${text.length} characters to the clipboard."
    }

    override suspend fun readNotifications(choices: ScreenChoices): LocalScreenNotificationsResult {
        val reader = NotificationReader.current()
            ?: throw ConnectorRefusedException(PhoneGuide.NOTIFICATION_ACCESS_SENTENCE)
        val raw = reader.snapshot()
        return ScreenNotifications.shape(raw) { n ->
            ScreenLimits.isRefused(n.packageName, n.app, choices)
        }
    }

    private fun requireAllowedWindow(windowId: String, choices: ScreenChoices): AccessibilityWindowInfo {
        val id = windowId.toIntOrNull()
            ?: throw ConnectorRefusedException("Invalid window id: $windowId.")
        val window = (service.windows ?: emptyList()).firstOrNull { it.id == id }
            ?: throw ConnectorRefusedException("That window is no longer on the screen. List windows again.")
        val pkg = window.root?.packageName?.toString()
        val label = pkg?.let { appLabelFor(it) }
        val limit = ScreenLimits.limitFor(pkg, label)
        if (ScreenLimits.isRefused(pkg, label, choices)) {
            throw ConnectorRefusedException(ScreenLimits.refusalSentence(limit, label))
        }
        return window
    }

    private fun ensurePointNotCovered(targetWindowId: Int, displayX: Int, displayY: Int) {
        val windows = service.windows ?: return
        val target = windows.firstOrNull { it.id == targetWindowId } ?: return
        val targetLayer = target.layer
        for (other in windows) {
            if (other.id == targetWindowId) continue
            if (other.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY) continue
            if (other.layer <= targetLayer) continue
            val r = Rect().also { other.getBoundsInScreen(it) }
            if (r.contains(displayX, displayY)) {
                throw ConnectorRefusedException(PhoneGuide.OVERLAY_COVERED_SENTENCE)
            }
        }
    }

    private fun serializeTree(
        windowId: String,
        root: AccessibilityNodeInfo,
        scale: PhonePicture.PictureScale,
        find: String?,
    ): String {
        elements.entries.removeIf { it.value.windowId == windowId }
        val lines = mutableListOf<String>()
        val filter = find?.trim()?.lowercase()?.takeIf { it.isNotEmpty() }
        var counter = 0

        fun visit(node: AccessibilityNodeInfo, depth: Int) {
            if (counter >= ConnectorLimits.MAX_TREE_NODES) return
            val rect = Rect().also { node.getBoundsInScreen(it) }
            val r = rect.toRectInt()
            if (r.width > 0 && r.height > 0) {
                val kind = node.className?.toString()?.substringAfterLast('.') ?: "View"
                val text = if (node.isPassword) {
                    null
                } else {
                    (node.text?.toString() ?: node.contentDescription?.toString())
                        ?.replace(Regex("\\s+"), " ")
                        ?.trim()
                        ?.take(ConnectorLimits.MAX_NODE_TEXT_CHARACTERS)
                        ?.takeIf { it.isNotEmpty() }
                }
                val actionable = node.isClickable || node.isEditable || node.isCheckable || node.isScrollable
                if (text != null || actionable) {
                    counter++
                    val id = "e$counter"
                    elements[id] = CachedElement(
                        windowId = windowId,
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
            for (i in 0 until node.childCount) {
                val child = node.getChild(i) ?: continue
                visit(child, depth + 1)
            }
        }
        visit(root, 0)
        return lines.joinToString("\n")
    }

    private fun findNodeNear(root: AccessibilityNodeInfo, cached: CachedElement): AccessibilityNodeInfo? {
        val stack = ArrayDeque<AccessibilityNodeInfo>()
        stack.add(root)
        while (stack.isNotEmpty()) {
            val node = stack.removeFirst()
            val r = Rect().also { node.getBoundsInScreen(it) }.toRectInt()
            if (r == cached.bounds) {
                return node
            }
            for (i in 0 until node.childCount) {
                node.getChild(i)?.let { stack.addLast(it) }
            }
        }
        return null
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

    private suspend fun captureScreenshot(scale: PhonePicture.PictureScale, quality: Int?): ByteArray {
        val minIntervalMs = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) 350L else 1100L
        val elapsed = System.currentTimeMillis() - lastScreenshotAt.get()
        if (elapsed in 0 until minIntervalMs) {
            delay(minIntervalMs - elapsed)
        }
        val deferred = CompletableDeferred<Bitmap?>()
        service.takeScreenshot(
            Display.DEFAULT_DISPLAY,
            service.mainExecutor,
            object : AccessibilityService.TakeScreenshotCallback {
                override fun onSuccess(screenshot: AccessibilityService.ScreenshotResult) {
                    val hw = Bitmap.wrapHardwareBuffer(screenshot.hardwareBuffer, screenshot.colorSpace)
                    val copy = hw?.copy(Bitmap.Config.ARGB_8888, false)
                    hw?.recycle()
                    screenshot.hardwareBuffer.close()
                    deferred.complete(copy)
                }

                override fun onFailure(errorCode: Int) {
                    deferred.complete(null)
                }
            },
        )
        lastScreenshotAt.set(System.currentTimeMillis())
        val raw = deferred.await() ?: throw ConnectorRefusedException("Android could not take a screenshot right now.")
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
        val started = withContext(Dispatchers.Main) {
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
        if (!done.await()) throw ConnectorRefusedException("That gesture was cancelled.")
    }

    private fun resolveHomePackage(): String? {
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
        return service.packageManager.resolveActivity(intent, 0)?.activityInfo?.packageName
    }

    private fun appLabelFor(packageName: String): String = try {
        val info = service.packageManager.getApplicationInfo(packageName, 0)
        service.packageManager.getApplicationLabel(info).toString()
    } catch (_: Exception) {
        packageName
    }

    private fun Rect.toRectInt(): RectInt = RectInt(left, top, right, bottom)
}
