package com.forresttechnologies.drover.companion.core

/** What decides which window a job acts on. A higher layer is nearer the person. */
data class PhoneWindow(
    val id: Int,
    val packageName: String?,
    val layer: Int,
    val active: Boolean,
    val application: Boolean,
    val bounds: RectInt,
)

/**
 * Follows one app from window to window. Android gives each activity and each dialog of an app a
 * window of its own, so the one a job names is often gone, or covered, after the first tap in it.
 * Only a window of the same app is ever followed. The caller checks the app's limits again.
 */
object PhoneWindows {
    /** The window to act on, or null when the app the job named is not in front any more. */
    fun follow(asked: Int, knownPackage: String?, windows: List<PhoneWindow>): PhoneWindow? {
        // An id that now belongs to another app is not the window the job was about.
        val named = windows.firstOrNull { it.id == asked }
            ?.takeIf { knownPackage == null || it.packageName == null || it.packageName == knownPackage }
        val app = knownPackage ?: named?.packageName ?: return named
        val inFront = windows
            .filter { it.id != asked && it.application && it.active && it.packageName == app }
            .maxByOrNull { it.layer }
        if (named == null) return inFront
        return inFront?.takeIf { it.layer > named.layer && it.bounds.overlaps(named.bounds) } ?: named
    }
}
