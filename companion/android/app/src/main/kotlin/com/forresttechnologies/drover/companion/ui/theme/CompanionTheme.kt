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
import com.forresttechnologies.drover.companion.core.CompanionPalette
import com.forresttechnologies.drover.companion.core.CompanionPalettes

/** The Front Office roles the companion draws with. */
@Immutable
data class CompanionColors(
    val base: Color,
    val panel: Color,
    val card: Color,
    val elevated: Color,
    val line: Color,
    val edge: Color,
    val textPrimary: Color,
    val textSecondary: Color,
    val textTertiary: Color,
    val ember: Color,
    val onEmber: Color,
    val ion: Color,
    val violet: Color,
    val ok: Color,
    val warn: Color,
    val danger: Color,
)

private fun CompanionPalette.toColors() = CompanionColors(
    base = Color(base),
    panel = Color(panel),
    card = Color(card),
    elevated = Color(elevated),
    line = Color(line),
    edge = Color(edge),
    textPrimary = Color(textPrimary),
    textSecondary = Color(textSecondary),
    textTertiary = Color(textTertiary),
    ember = Color(ember),
    onEmber = Color(onEmber),
    ion = Color(ion),
    violet = Color(violet),
    ok = Color(ok),
    warn = Color(warn),
    danger = Color(danger),
)

val LocalCompanionColors = staticCompositionLocalOf { CompanionPalettes.dark.toColors() }

private fun CompanionColors.toDarkScheme() = darkColorScheme(
    primary = ember,
    onPrimary = onEmber,
    secondary = ion,
    onSecondary = base,
    tertiary = violet,
    background = base,
    onBackground = textPrimary,
    surface = panel,
    onSurface = textPrimary,
    surfaceVariant = card,
    onSurfaceVariant = textSecondary,
    surfaceContainer = panel,
    surfaceContainerHigh = card,
    surfaceContainerHighest = elevated,
    outline = line,
    outlineVariant = line,
    error = danger,
    onError = base,
    scrim = base,
)

private fun CompanionColors.toLightScheme() = lightColorScheme(
    primary = ember,
    onPrimary = onEmber,
    secondary = ion,
    onSecondary = Color.White,
    tertiary = violet,
    background = base,
    onBackground = textPrimary,
    surface = panel,
    onSurface = textPrimary,
    surfaceVariant = card,
    onSurfaceVariant = textSecondary,
    surfaceContainer = panel,
    surfaceContainerHigh = card,
    surfaceContainerHighest = elevated,
    outline = line,
    outlineVariant = line,
    error = danger,
    onError = Color.White,
    scrim = base,
)

private val Interface = FontFamily.SansSerif
private val Machine = FontFamily.Monospace

private val CompanionTypography = Typography(
    displaySmall = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.SemiBold,
        fontSize = 28.sp,
        lineHeight = 34.sp,
        letterSpacing = (-0.4).sp,
    ),
    headlineSmall = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.SemiBold,
        fontSize = 20.sp,
        lineHeight = 26.sp,
        letterSpacing = (-0.1).sp,
    ),
    titleLarge = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.SemiBold,
        fontSize = 17.sp,
        lineHeight = 24.sp,
    ),
    titleMedium = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Medium,
        fontSize = 17.sp,
        lineHeight = 24.sp,
    ),
    titleSmall = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Medium,
        fontSize = 15.sp,
        lineHeight = 21.sp,
    ),
    bodyLarge = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Normal,
        fontSize = 15.sp,
        lineHeight = 22.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Normal,
        fontSize = 13.sp,
        lineHeight = 20.sp,
    ),
    bodySmall = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Normal,
        fontSize = 12.sp,
        lineHeight = 17.sp,
    ),
    labelLarge = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Medium,
        fontSize = 15.sp,
        lineHeight = 20.sp,
    ),
    labelMedium = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Medium,
        fontSize = 13.sp,
        lineHeight = 18.sp,
    ),
    labelSmall = TextStyle(
        fontFamily = Interface,
        fontWeight = FontWeight.Medium,
        fontSize = 12.sp,
        lineHeight = 16.sp,
        letterSpacing = 0.sp,
    ),
)

private val CompanionShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(8.dp),
    medium = RoundedCornerShape(14.dp),
    large = RoundedCornerShape(20.dp),
)

/** Machine text (an address, a folder name, a version) always uses the machine face. */
val MachineText = TextStyle(
    fontFamily = Machine,
    fontWeight = FontWeight.Normal,
    fontSize = 13.sp,
    lineHeight = 19.sp,
)

@Composable
fun CompanionTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit,
) {
    val colors = (if (darkTheme) CompanionPalettes.dark else CompanionPalettes.light).toColors()
    val scheme = if (darkTheme) colors.toDarkScheme() else colors.toLightScheme()

    CompositionLocalProvider(LocalCompanionColors provides colors) {
        MaterialTheme(
            colorScheme = scheme,
            typography = CompanionTypography,
            shapes = CompanionShapes,
            content = content,
        )
    }
}
