package com.forresttechnologies.drover.companion.core

import org.testng.Assert.assertEquals
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class CompanionDesignTests {
    private val surfaces = listOf("base", "panel", "card", "elevated")
    private val textRoles = listOf("textPrimary", "textSecondary", "textTertiary")
    private val statusRoles = listOf("ember", "ion", "violet", "ok", "warn", "danger")

    @Test
    fun every_text_role_clears_4_5_to_1_on_every_surface() {
        for ((name, palette) in listOf("dark" to CompanionPalettes.dark, "light" to CompanionPalettes.light)) {
            for (role in textRoles) {
                for (surface in surfaces) {
                    val ratio = companionContrast(palette.color(role), palette.color(surface))
                    assertTrue(ratio >= 4.5, "$name $role on $surface is $ratio:1")
                }
            }
        }
    }

    @Test
    fun every_status_role_clears_4_5_to_1_on_every_surface() {
        for ((name, palette) in listOf("dark" to CompanionPalettes.dark, "light" to CompanionPalettes.light)) {
            for (role in statusRoles) {
                for (surface in surfaces) {
                    val ratio = companionContrast(palette.color(role), palette.color(surface))
                    assertTrue(ratio >= 4.5, "$name $role on $surface is $ratio:1")
                }
            }
        }
    }

    @Test
    fun the_primary_button_label_clears_4_5_to_1_on_its_fill() {
        for ((name, palette) in listOf("dark" to CompanionPalettes.dark, "light" to CompanionPalettes.light)) {
            val ratio = companionContrast(palette.onEmber, palette.ember)
            assertTrue(ratio >= 4.5, "$name button label on ember is $ratio:1")
        }
    }

    @Test
    fun middle_ellipsis_keeps_both_ends_and_the_limit() {
        assertEquals(CompanionText.middleEllipsis("https://drover.example"), "https://drover.example")
        val cut = CompanionText.middleEllipsis("https://drover.example/a/very/long/path/to/a/file.txt", 24)
        assertEquals(cut.length, 24)
        assertTrue(cut.startsWith("https://dr"))
        assertTrue(cut.endsWith("file.txt"))
        assertEquals(CompanionText.middleEllipsis("abcdefghij", 4), "ab\u2026ij")
    }

    private fun CompanionPalette.color(role: String): Long = when (role) {
        "base" -> base
        "panel" -> panel
        "card" -> card
        "elevated" -> elevated
        "textPrimary" -> textPrimary
        "textSecondary" -> textSecondary
        "textTertiary" -> textTertiary
        "ember" -> ember
        "ion" -> ion
        "violet" -> violet
        "ok" -> ok
        "warn" -> warn
        "danger" -> danger
        else -> error("unknown role $role")
    }
}
