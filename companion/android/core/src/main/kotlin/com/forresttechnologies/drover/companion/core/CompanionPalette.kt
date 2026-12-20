package com.forresttechnologies.drover.companion.core

/**
 * The Front Office palette from DESIGN.md, as 0xAARRGGBB values.
 *
 * Kept out of the Compose module so the contrast gate runs as an ordinary JVM test.
 */
data class CompanionPalette(
    val base: Long,
    val panel: Long,
    val card: Long,
    val elevated: Long,
    val line: Long,
    val edge: Long,
    val textPrimary: Long,
    val textSecondary: Long,
    val textTertiary: Long,
    val ember: Long,
    val onEmber: Long,
    val ion: Long,
    val violet: Long,
    val ok: Long,
    val warn: Long,
    val danger: Long,
)

object CompanionPalettes {
    val dark = CompanionPalette(
        base = 0xFF16181C,
        panel = 0xFF1C1F24,
        card = 0xFF24282E,
        elevated = 0xFF2E333B,
        line = 0xFF383E47,
        edge = 0xFF626A73,
        textPrimary = 0xFFEDEEF0,
        textSecondary = 0xFFB6BAC2,
        textTertiary = 0xFF9DA2AA,
        ember = 0xFFF08D5F,
        onEmber = 0xFF16181C,
        ion = 0xFF6BD8DE,
        violet = 0xFFD398E0,
        ok = 0xFF6AD18A,
        warn = 0xFFE2C157,
        danger = 0xFFF47B76,
    )

    val light = CompanionPalette(
        base = 0xFFF6F6F7,
        panel = 0xFFFFFFFF,
        card = 0xFFEEEEF0,
        elevated = 0xFFE2E3E6,
        line = 0xFFD3D5DA,
        edge = 0xFF858A91,
        textPrimary = 0xFF131518,
        textSecondary = 0xFF454A53,
        textTertiary = 0xFF5F636A,
        ember = 0xFFA24A1C,
        onEmber = 0xFFFFFFFF,
        ion = 0xFF006E73,
        violet = 0xFF8A3D9A,
        ok = 0xFF007338,
        warn = 0xFF786101,
        danger = 0xFFA83636,
    )
}

/** WCAG 2.x relative luminance of an opaque 0xAARRGGBB colour. */
fun companionLuminance(argb: Long): Double {
    fun channel(shift: Int): Double {
        val value = ((argb shr shift) and 0xFF) / 255.0
        return if (value <= 0.03928) value / 12.92 else Math.pow((value + 0.055) / 1.055, 2.4)
    }
    return 0.2126 * channel(16) + 0.7152 * channel(8) + 0.0722 * channel(0)
}

/** WCAG 2.x contrast ratio between two opaque 0xAARRGGBB colours. */
fun companionContrast(foreground: Long, background: Long): Double {
    val first = companionLuminance(foreground)
    val second = companionLuminance(background)
    val lighter = maxOf(first, second)
    val darker = minOf(first, second)
    return (lighter + 0.05) / (darker + 0.05)
}
