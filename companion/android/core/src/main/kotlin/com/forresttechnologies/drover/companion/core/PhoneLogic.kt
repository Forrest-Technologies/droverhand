package com.forresttechnologies.drover.companion.core

import kotlinx.serialization.Serializable
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Shared user-facing sentences referenced by both the Android UI and connector error replies.
 */
object PhoneGuide {
    const val CHOOSE_FOLDER_WORDS = "Choose folder"
    const val SENSITIVE_APPS_SWITCH = "Allow password and money apps"
    const val NOTIFICATION_ACCESS_SENTENCE =
        "This phone has not allowed DroverHand Companion to read its notifications. " +
            "Its person turns that on in the phone's settings: Settings, Apps, Special app access, Notification access, then DroverHand Companion."
    const val CLIPBOARD_READ_REFUSAL =
        "Android lets only the app in front, or the keyboard, read the clipboard, so this phone cannot give a bot what it holds. Ask the person to paste it into the conversation."
    const val SHELL_REFUSAL = "A shell is not offered on an Android phone."
    const val AGENT_REFUSAL = "This computer has no agent."
    const val PAUSED_SENTENCE = "Paused. No bot can use this screen."
    const val OVERLAY_COVERED_SENTENCE = "Something else is over that point now. Look at the window again."
    const val STALE_ELEMENT_SENTENCE = "That element is no longer on the screen. Look at the window again."
    const val TAKEN_BACK_SENTENCE = "The person took the screen back. Ask them before you try again."
    const val INCOMPLETE_SENTENCE = "The job came without what it needs."
    const val FAILED_SENTENCE = "The screen could not do that."
    const val QUEUE_TIME_SENTENCE = "The steps took too long together, so the rest were not done."
    const val LOCKED_QUEUE_SENTENCE = "The computer was locked, so the rest of the steps were not done."
    const val QUEUE_MIX_SENTENCE =
        "A queue acts by points in a picture or by the window's tree, not both. Send them as two queues."
    const val TOUCH_SENTENCE =
        "A touch is 1 to 5 fingers, each through 1 to 16 places, and lasts at most 30 seconds. Only a touch of one finger holds still first."
    const val NO_TOUCH_SENTENCE = "This computer's screen takes no touches. Use a click, a key or a scroll."
    const val BAD_PICTURE_SENTENCE = "The screen gave no picture that can be sent. Try again."
    const val TREE_CUT_LINE = "(The rest of the tree was left out.)"
    const val LOCKED_GUIDE_SENTENCE = "The screen locked. Look again before continuing."
    const val DIRECTION_SENTENCE = "The direction is up, down, left or right."
    const val ONE_PLACE_SENTENCE = "Give element, or x and y, not both."
    const val WHOLE_POINT_SENTENCE = "Give both x and y for a point, or neither."
    const val NO_PLACE_SENTENCE =
        "Give element from the window's tree, or both x and y in the last picture's pixels."
    const val MARK_COUNT_SENTENCE = "Give at most ${ConnectorLimits.MAX_MARKS} marks."
    const val MARK_SECONDS_SENTENCE = "Marks stay for 1 to ${ConnectorLimits.MAX_MARK_SECONDS} seconds."
    const val MARK_SHAPE_SENTENCE = "A mark is a circle, a box, an arrow or a label."
    const val MARK_CORNER_SENTENCE = "Give both toX and toY, and only for a circle or a box that starts at x and y."
    const val MARK_TEXT_SENTENCE =
        "A mark's text is one line of 1 to ${ConnectorLimits.MAX_MARK_CHARACTERS} characters, and a label needs it."
    const val MARK_SECRET_SENTENCE = "A mark cannot ask for a password or a code."
    const val MARK_PASSWORD_SENTENCE = "Bots cannot mark a password field."
    const val MARK_CROWDED_SENTENCE =
        "This window has too much in it to tell where its password fields are. Mark an element of its tree instead."
}

@Serializable
data class OfferedFolder(
    val uri: String,
    val name: String,
)

@Serializable
enum class CompanionAppearance {
    DARK,
    LIGHT,
    SYSTEM,
}

@Serializable
data class PhoneSettings(
    val fullAuto: Boolean = false,
    val allowSensitiveApps: Boolean = false,
    val pauseOnTouch: Boolean = true,
    val offeredFolder: OfferedFolder? = null,
    val appearance: CompanionAppearance = CompanionAppearance.DARK,
    val paused: Boolean = false,
    val simPaused: Boolean = false,
    val askBeforeContinuing: Boolean = true,
    val announceAsAi: Boolean = true,
) {
    fun toScreenChoices(): ScreenChoices = ScreenChoices(
        askForEachApp = !fullAuto,
        refuseApps = !allowSensitiveApps,
        refuseKeys = true,
        refuseText = true,
        askOnceForTheScreen = true,
    )
}

/** Only a touch during control can take the phone back. Unknown foregrounds fail safe. */
fun PhoneSettings.shouldPauseForTouch(
    controlling: Boolean,
    consentPending: Boolean,
    foregroundPackage: () -> String?,
): Boolean {
    if (!pauseOnTouch || paused || !controlling || consentPending) return false
    val foreground = foregroundPackage()
    return when (ScreenLimits.limitFor(foreground)) {
        ScreenAppLimit.SYSTEM, ScreenAppLimit.ITSELF -> false
        else -> true
    }
}

object PhoneKeys {
    val supportedKeys: Set<String> = setOf(
        "enter",
        "backspace",
        "escape",
        "super",
        "home",
        "menu",
        "page_up",
        "page_down",
    )

    fun normalize(keys: List<String>): Result<String> {
        val cleaned = keys.map { it.trim().lowercase() }.filter { it.isNotEmpty() }
        if (cleaned.isEmpty()) {
            return Result.failure(ConnectorRefusedException("A key name is needed."))
        }
        if (cleaned.size > 1) {
            return Result.failure(
                ConnectorRefusedException("A phone has no key combination like that. Send one key at a time."),
            )
        }
        val key = when (cleaned.single()) {
            "home" -> "super"
            "esc" -> "escape"
            else -> cleaned.single()
        }
        if (key !in supportedKeys) {
            return Result.failure(
                ConnectorRefusedException(
                    "A phone has no key like that (${cleaned[0]}). Available keys: enter, backspace, escape, super, menu, page_up, page_down.",
                ),
            )
        }
        return Result.success(key)
    }
}

data class RectInt(val left: Int, val top: Int, val right: Int, val bottom: Int) {
    val width: Int get() = max(0, right - left)
    val height: Int get() = max(0, bottom - top)
    val centerX: Int get() = left + width / 2
    val centerY: Int get() = top + height / 2
    fun contains(x: Int, y: Int): Boolean = x in left until right && y in top until bottom
    fun overlaps(other: RectInt): Boolean =
        left < other.right && other.left < right && top < other.bottom && other.top < bottom
}

/**
 * Maps coordinates between display pixels and scaled screenshot picture pixels.
 */
object PhonePicture {
    data class PictureScale(
        val crop: RectInt,
        val pictureWidth: Int,
        val pictureHeight: Int,
        val scale: Double,
    )

    fun computeScale(crop: RectInt, maxSide: Int = ConnectorLimits.DEFAULT_PICTURE_SIDE): PictureScale {
        val boundedMax = maxSide.coerceIn(256, 2048)
        val w = max(1, crop.width)
        val h = max(1, crop.height)
        val longest = max(w, h)
        val scale = if (longest > boundedMax) boundedMax.toDouble() / longest.toDouble() else 1.0
        val outW = max(1, (w * scale).roundToInt())
        val outH = max(1, (h * scale).roundToInt())
        return PictureScale(crop, outW, outH, scale)
    }

    fun inPicture(displayX: Int, displayY: Int, scale: PictureScale): Pair<Int, Int> {
        val px = ((displayX - scale.crop.left) * scale.scale).roundToInt().coerceIn(0, scale.pictureWidth - 1)
        val py = ((displayY - scale.crop.top) * scale.scale).roundToInt().coerceIn(0, scale.pictureHeight - 1)
        return px to py
    }

    fun onDisplay(pictureX: Int, pictureY: Int, scale: PictureScale): Pair<Int, Int> {
        val dx = scale.crop.left + (pictureX / scale.scale).roundToInt()
        val dy = scale.crop.top + (pictureY / scale.scale).roundToInt()
        return dx.coerceIn(scale.crop.left, max(scale.crop.left, scale.crop.right - 1)) to
            dy.coerceIn(scale.crop.top, max(scale.crop.top, scale.crop.bottom - 1))
    }
}

/**
 * Computes edge-safe swipe coordinates so scrolls never trigger Android system Back/Home/Notification gestures.
 */
object PhoneSwipe {
    data class SwipePoints(val startX: Int, val startY: Int, val endX: Int, val endY: Int)

    fun compute(
        displayWidth: Int,
        displayHeight: Int,
        window: RectInt,
        direction: String,
        clicks: Int,
        anchorX: Int? = null,
        anchorY: Int? = null,
    ): SwipePoints {
        val marginX = max(1, (displayWidth * 0.10).roundToInt())
        val marginY = max(1, (displayHeight * 0.10).roundToInt())
        val safeLeft = max(window.left, marginX)
        val safeRight = min(window.right, displayWidth - marginX).coerceAtLeast(safeLeft + 1)
        val safeTop = max(window.top, marginY)
        val safeBottom = min(window.bottom, displayHeight - marginY).coerceAtLeast(safeTop + 1)

        val safeW = max(1, safeRight - safeLeft)
        val safeH = max(1, safeBottom - safeTop)
        val boundedClicks = clicks.coerceIn(1, 7)
        val fraction = (0.30 + (boundedClicks - 1) * 0.10).coerceAtMost(0.90)

        val cx = (anchorX ?: ((safeLeft + safeRight) / 2)).coerceIn(safeLeft, safeRight)
        val cy = (anchorY ?: ((safeTop + safeBottom) / 2)).coerceIn(safeTop, safeBottom)

        return when (direction.lowercase()) {
            "down" -> {
                val dist = (safeH * fraction).roundToInt()
                val startY = (cy + dist / 2).coerceIn(safeTop, safeBottom)
                val endY = (startY - dist).coerceIn(safeTop, safeBottom)
                SwipePoints(cx, startY, cx, endY)
            }
            "up" -> {
                val dist = (safeH * fraction).roundToInt()
                val startY = (cy - dist / 2).coerceIn(safeTop, safeBottom)
                val endY = (startY + dist).coerceIn(safeTop, safeBottom)
                SwipePoints(cx, startY, cx, endY)
            }
            "right" -> {
                val dist = (safeW * fraction).roundToInt()
                val startX = (cx + dist / 2).coerceIn(safeLeft, safeRight)
                val endX = (startX - dist).coerceIn(safeLeft, safeRight)
                SwipePoints(startX, cy, endX, cy)
            }
            "left" -> {
                val dist = (safeW * fraction).roundToInt()
                val startX = (cx - dist / 2).coerceIn(safeLeft, safeRight)
                val endX = (startX + dist).coerceIn(safeLeft, safeRight)
                SwipePoints(startX, cy, endX, cy)
            }
            else -> throw ConnectorRefusedException("Direction must be up, down, left, or right.")
        }
    }
}

/**
 * Strict GitHub release update helper: constructs the APK URL from repository + tag
 * and never follows arbitrary URLs returned in JSON responses.
 */
object CompanionUpdates {
    const val REPOSITORY = "Forrest-Technologies/droverhand"
    const val ASSET_NAME = "droverhand-companion.apk"

    data class UpdateAvailable(val version: String, val downloadUrl: String)

    data class Release(
        val tag: String,
        val draft: Boolean,
        val prerelease: Boolean,
        val assetNames: List<String>,
        val title: String? = null,
    )

    private val semverPattern = Regex("^(?:android-)?v?(\\d+)\\.(\\d+)\\.(\\d+)(?:-[A-Za-z0-9.]+)?$")

    /**
     * Pick the first published release that carries the companion APK and is newer
     * than the installed build. Drafts are ignored; a prerelease is allowed only on
     * the companion and android-v preview channels.
     */
    fun select(releases: List<Release>, currentVersion: String): UpdateAvailable? {
        for (release in releases) {
            if (release.draft) continue
            if (release.tag == "companion" && ASSET_NAME in release.assetNames) {
                val version = release.title?.removePrefix("DroverHand Companion ") ?: continue
                if (compareVersions(version, currentVersion) > 0) {
                    return UpdateAvailable(version, "https://github.com/$REPOSITORY/releases/download/companion/$ASSET_NAME")
                }
                continue
            }
            if (release.prerelease && !release.tag.startsWith("android-v")) continue
            if (ASSET_NAME !in release.assetNames) continue
            if (compareVersions(release.tag, currentVersion) <= 0) break
            val url = buildDownloadUrl(release.tag) ?: continue
            val label = release.tag.removePrefix("android-").removePrefix("v")
            return UpdateAvailable(label, url)
        }
        return null
    }

    fun compareVersions(a: String, b: String): Int {
        val pa = parseTuple(a) ?: return 0
        val pb = parseTuple(b) ?: return 0
        for (i in 0..2) {
            if (pa[i] != pb[i]) return pa[i].compareTo(pb[i])
        }
        return 0
    }

    fun buildDownloadUrl(tagName: String): String? {
        val cleanTag = tagName.trim()
        if (!semverPattern.matches(cleanTag)) return null
        return "https://github.com/$REPOSITORY/releases/download/$cleanTag/$ASSET_NAME"
    }

    private fun parseTuple(version: String): IntArray? {
        val match = semverPattern.matchEntire(version.trim()) ?: return null
        return intArrayOf(
            match.groupValues[1].toInt(),
            match.groupValues[2].toInt(),
            match.groupValues[3].toInt(),
        )
    }
}
