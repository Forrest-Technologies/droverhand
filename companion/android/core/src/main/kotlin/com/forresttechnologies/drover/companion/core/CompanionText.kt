package com.forresttechnologies.drover.companion.core

/**
 * Text shaping the companion needs in more than one place. Kept here so the rules
 * are covered by ordinary JVM tests rather than only by looking at a phone.
 */
object CompanionText {
    private const val ELLIPSIS = '\u2026'

    /**
     * Cut a machine value in the middle, keeping its start and end, so a server
     * address or a folder name stays recognisable in one line (DESIGN.md).
     */
    fun middleEllipsis(value: String, max: Int = 48): String {
        require(max >= 5) { "max must be at least 5" }
        val points = value.codePoints().toArray()
        if (points.size <= max) return value
        val head = (max - 1) / 2
        val tail = max - 1 - head
        return String(points, 0, head) + ELLIPSIS + String(points, points.size - tail, tail)
    }
}
