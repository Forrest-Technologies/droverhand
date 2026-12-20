package com.forresttechnologies.drover.companion.ui

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathBuilder
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp

/**
 * DroverHand's cut icon set: straight segments, mitered joins, no rounded strokes.
 * Icons are 24 dp and inherit the tint passed to [androidx.compose.material3.Icon].
 */
object CompanionIcons {
    val Phone = icon("phone") {
        stroke {
            moveTo(8f, 3f); lineTo(16f, 3f); lineTo(16f, 21f); lineTo(8f, 21f); close()
            moveTo(10.5f, 18.5f); lineTo(13.5f, 18.5f)
        }
    }

    val Shield = icon("shield") {
        stroke {
            moveTo(12f, 3f); lineTo(19f, 6f); lineTo(19f, 11f); lineTo(17f, 15f)
            lineTo(12f, 20f); lineTo(7f, 15f); lineTo(5f, 11f); lineTo(5f, 6f); close()
            moveTo(8.5f, 11.5f); lineTo(11f, 14f); lineTo(15.5f, 9.5f)
        }
    }

    val Bell = icon("bell") {
        stroke {
            moveTo(6f, 17f); lineTo(8f, 14f); lineTo(8f, 10f); lineTo(9f, 7f)
            lineTo(12f, 5f); lineTo(15f, 7f); lineTo(16f, 10f); lineTo(16f, 14f)
            lineTo(18f, 17f); close()
            moveTo(10f, 20f); lineTo(14f, 20f)
        }
    }

    val Folder = icon("folder") {
        stroke {
            moveTo(3f, 6f); lineTo(10f, 6f); lineTo(12f, 8f); lineTo(21f, 8f)
            lineTo(21f, 19f); lineTo(3f, 19f); close()
        }
    }

    val FolderOff = icon("folder-off") {
        stroke {
            moveTo(3f, 6f); lineTo(10f, 6f); lineTo(12f, 8f); lineTo(21f, 8f)
            lineTo(21f, 19f); lineTo(3f, 19f); close()
            moveTo(4f, 4f); lineTo(20f, 20f)
        }
    }

    val Pause = icon("pause") {
        fill {
            moveTo(7f, 5f); lineTo(10f, 5f); lineTo(10f, 19f); lineTo(7f, 19f); close()
            moveTo(14f, 5f); lineTo(17f, 5f); lineTo(17f, 19f); lineTo(14f, 19f); close()
        }
    }

    val Play = icon("play") {
        fill {
            moveTo(8f, 5f); lineTo(19f, 12f); lineTo(8f, 19f); close()
        }
    }

    val Update = icon("update") {
        stroke {
            moveTo(12f, 4f); lineTo(12f, 16f)
            moveTo(7f, 11f); lineTo(12f, 16f); lineTo(17f, 11f)
            moveTo(5f, 20f); lineTo(19f, 20f)
        }
    }

    val Chevron = icon("chevron") {
        stroke {
            moveTo(9f, 6f); lineTo(15f, 12f); lineTo(9f, 18f)
        }
    }

    val Warning = icon("warning") {
        stroke {
            moveTo(12f, 3f); lineTo(22f, 20f); lineTo(2f, 20f); close()
            moveTo(12f, 9f); lineTo(12f, 14f)
            moveTo(12f, 16.5f); lineTo(12f, 17.5f)
        }
    }

    val Check = icon("check") {
        stroke {
            moveTo(5f, 12f); lineTo(10f, 17f); lineTo(19f, 7f)
        }
    }

    val Sim = icon("sim") {
        stroke {
            moveTo(7f, 3f); lineTo(17f, 3f); lineTo(20f, 6f); lineTo(20f, 21f)
            lineTo(4f, 21f); lineTo(4f, 6f); close()
            moveTo(8f, 8f); lineTo(8f, 12f)
            moveTo(12f, 8f); lineTo(12f, 12f)
            moveTo(16f, 8f); lineTo(16f, 12f)
        }
    }

    val AppInfo = icon("app-info") {
        stroke {
            moveTo(5f, 3f); lineTo(19f, 3f); lineTo(19f, 21f); lineTo(5f, 21f); close()
            moveTo(12f, 9f); lineTo(12f, 10f)
            moveTo(12f, 13f); lineTo(12f, 17f)
        }
    }

    val Unpair = icon("unpair") {
        stroke {
            moveTo(5f, 5f); lineTo(19f, 19f)
            moveTo(19f, 5f); lineTo(5f, 19f)
        }
    }

    private fun icon(name: String, block: ImageVector.Builder.() -> Unit): ImageVector =
        ImageVector.Builder(
            name = name,
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply(block).build()

    private fun ImageVector.Builder.stroke(block: PathBuilder.() -> Unit) {
        path(
            fill = null,
            stroke = SolidColor(Color.Black),
            strokeLineWidth = 1.6f,
            strokeLineCap = StrokeCap.Butt,
            strokeLineJoin = StrokeJoin.Miter,
            pathBuilder = block,
        )
    }

    private fun ImageVector.Builder.fill(block: PathBuilder.() -> Unit) {
        path(
            fill = SolidColor(Color.Black),
            pathBuilder = block,
        )
    }
}
