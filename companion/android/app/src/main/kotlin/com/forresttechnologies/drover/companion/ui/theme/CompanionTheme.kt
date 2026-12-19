package com.forresttechnologies.drover.companion.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Immutable
data class CompanionExtendedColors(
    val base: Color,
    val panel: Color,
    val card: Color,
    val elevated: Color,
    val line: Color,
    val textPrimary: Color,
    val textSecondary: Color,
    val ember: Color,
    val onEmber: Color,
    val ion: Color,
    val ok: Color,
    val warn: Color,
    val danger: Color,
)

private val DarkExtended = CompanionExtendedColors(
    base = Color(0xFF0B1022),
    panel = Color(0xFF10172C),
    card = Color(0xFF18213A),
    elevated = Color(0xFF202D4A),
    line = Color(0xFF2A3551),
    textPrimary = Color(0xFFF5F7FF),
    textSecondary = Color(0xFFC1CFE9),
    ember = Color(0xFF98BAFF),
    onEmber = Color(0xFF0B1022),
    ion = Color(0xFF00E5FF),
    ok = Color(0xFF68DDBD),
    warn = Color(0xFFFFC37E),
    danger = Color(0xFFFF969F),
)

private val LightExtended = CompanionExtendedColors(
    base = Color(0xFFFFFFFF),
    panel = Color(0xFFF4F7FE),
    card = Color(0xFFEDF2FC),
    elevated = Color(0xFFE5ECFA),
    line = Color(0xFFD5DFF0),
    textPrimary = Color(0xFF0B1022),
    textSecondary = Color(0xFF40516B),
    ember = Color(0xFF2858CD),
    onEmber = Color(0xFFFFFFFF),
    ion = Color(0xFF006A7A),
    ok = Color(0xFF00664C),
    warn = Color(0xFF88460A),
    danger = Color(0xFFB62B49),
)

val LocalCompanionColors = staticCompositionLocalOf { DarkExtended }

private val DarkScheme = darkColorScheme(
    primary = DarkExtended.ember,
    onPrimary = DarkExtended.onEmber,
    secondary = DarkExtended.ion,
    onSecondary = DarkExtended.base,
    background = DarkExtended.base,
    onBackground = DarkExtended.textPrimary,
    surface = DarkExtended.panel,
    onSurface = DarkExtended.textPrimary,
    surfaceVariant = DarkExtended.card,
    onSurfaceVariant = DarkExtended.textSecondary,
    outline = DarkExtended.line,
    outlineVariant = DarkExtended.line,
    error = DarkExtended.danger,
    onError = DarkExtended.base,
)

private val LightScheme = lightColorScheme(
    primary = LightExtended.ember,
    onPrimary = LightExtended.onEmber,
    secondary = LightExtended.ion,
    onSecondary = Color.White,
    background = LightExtended.base,
    onBackground = LightExtended.textPrimary,
    surface = LightExtended.panel,
    onSurface = LightExtended.textPrimary,
    surfaceVariant = LightExtended.card,
    onSurfaceVariant = LightExtended.textSecondary,
    outline = LightExtended.line,
    outlineVariant = LightExtended.line,
    error = LightExtended.danger,
    onError = Color.White,
)

private val CompanionTypography = Typography(
    headlineSmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 22.sp,
        lineHeight = 28.sp,
        letterSpacing = (-0.2).sp,
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 16.sp,
        lineHeight = 22.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 21.sp,
    ),
    bodySmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 12.sp,
        lineHeight = 18.sp,
    ),
    labelLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    ),
)

private val CompanionShapes = Shapes(
    small = RoundedCornerShape(8.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(24.dp),
)

@Composable
fun CompanionTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val extended = if (darkTheme) DarkExtended else LightExtended
    val scheme = if (darkTheme) DarkScheme else LightScheme

    CompositionLocalProvider(LocalCompanionColors provides extended) {
        MaterialTheme(
            colorScheme = scheme,
            typography = CompanionTypography,
            shapes = CompanionShapes,
            content = content,
        )
    }
}
