package com.forresttechnologies.drover.react

import java.io.ByteArrayInputStream
import java.io.File
import java.nio.file.Files
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidPasteImageTest {

    @Test
    fun acceptsOnlyTheFormatsTheAttachmentPathTakes() {
        assertEquals(AndroidPasteImage.format(listOf("image/png")), "image/png")
        assertEquals(AndroidPasteImage.format(listOf("text/plain", "IMAGE/JPEG")), "image/jpeg")
        assertEquals(AndroidPasteImage.format(listOf(null, "image/heic", "image/webp")), "image/webp")
        assertNull(AndroidPasteImage.format(listOf("image/heic", "image/bmp", "text/plain")))
        assertNull(AndroidPasteImage.format(emptyList()))
    }

    @Test
    fun namesAPastedImageByItsFormat() {
        assertEquals(AndroidPasteImage.fileName("image/png"), "Pasted image.png")
        assertEquals(AndroidPasteImage.fileName("image/jpeg"), "Pasted image.jpeg")
        assertEquals(AndroidPasteImage.fileName("image/gif"), "Pasted image.gif")
        assertEquals(AndroidPasteImage.fileName("image/webp"), "Pasted image.webp")
    }

    @Test
    fun refusesMoreThanThirtyTwoMillionPixelsWithoutOverflowing() {
        assertFalse(AndroidPasteImage.exceedsPixels(8000, 4000))
        assertTrue(AndroidPasteImage.exceedsPixels(8001, 4000))
        assertTrue(AndroidPasteImage.exceedsPixels(Int.MAX_VALUE, 2))
    }

    @Test
    fun fitsAPreviewIntoOneHundredFortyFourPixelsWithoutEnlarging() {
        assertEquals(AndroidPasteImage.thumbnailSize(3, 1), 3 to 1)
        assertEquals(AndroidPasteImage.thumbnailSize(144, 100), 144 to 100)
        assertEquals(AndroidPasteImage.thumbnailSize(1440, 720), 144 to 72)
        assertEquals(AndroidPasteImage.thumbnailSize(720, 1440), 72 to 144)
        assertEquals(AndroidPasteImage.thumbnailSize(10_000, 10), 144 to 1)
    }

    @Test
    fun takesContentFromOtherAppsAndRefusesFilesAndItsOwnProvider() {
        val app = "ai.droverhand.client"
        assertTrue(AndroidPasteImage.isForeignContent("content", "com.android.providers.media.documents", app))
        assertTrue(AndroidPasteImage.isForeignContent("content", "media", app))
        // Its own staged files, with or without the user prefix Android ignores.
        assertFalse(AndroidPasteImage.isForeignContent("content", "$app.files", app))
        assertFalse(AndroidPasteImage.isForeignContent("content", app, app))
        assertFalse(AndroidPasteImage.isForeignContent("content", "0@$app.files", app))
        assertTrue(AndroidPasteImage.isForeignContent("content", "0@com.example.gallery", app))
        // A look-alike owner is another app.
        assertTrue(AndroidPasteImage.isForeignContent("content", "${app}x.files", app))
        assertFalse(AndroidPasteImage.isForeignContent("file", null, app))
        assertFalse(AndroidPasteImage.isForeignContent("file", "anything", app))
        assertFalse(AndroidPasteImage.isForeignContent("content", null, app))
        assertFalse(AndroidPasteImage.isForeignContent("content", "", app))
        assertFalse(AndroidPasteImage.isForeignContent("content", "0@", app))
    }

    @Test
    fun aPastedImageStagesWithoutAPreviewAndKeepsItsType() {
        val root = Files.createTempDirectory("drover-paste-test").toFile()
        try {
            val bytes = ByteArray(2048) { it.toByte() }
            val result = AndroidFileStaging.stageStream(
                stagingDir = File(root, AndroidFileStaging.STAGED_DIR_NAME),
                rawName = AndroidPasteImage.fileName("image/png"),
                rawMime = "image/png",
                declaredSize = bytes.size.toLong(),
                maxBytes = AndroidFileStaging.DEFAULT_MAX_UPLOAD_BYTES,
                purpose = "paste",
                stream = ByteArrayInputStream(bytes),
                idGenerator = { "pasted-1" },
            )

            assertNull(result.problem)
            assertEquals(result.name, "Pasted image.png")
            assertEquals(result.contentType, "image/png")
            assertEquals(result.kind, "image")
            assertEquals(result.size, bytes.size.toLong())
            // The bridge carries a 144 pixel thumbnail instead of the staged bytes.
            assertNull(result.previewDataUri)
            assertTrue(File(result.stagedPath!!).exists())
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun anOversizedPasteIsRefusedAndLeavesNothingStaged() {
        val root = Files.createTempDirectory("drover-paste-test").toFile()
        try {
            val staging = File(root, AndroidFileStaging.STAGED_DIR_NAME)
            val result = AndroidFileStaging.stageStream(
                stagingDir = staging,
                rawName = "Pasted image.png",
                rawMime = "image/png",
                declaredSize = null,
                maxBytes = 1024,
                purpose = "paste",
                stream = ByteArrayInputStream(ByteArray(4096)),
            )

            assertTrue(result.problem!!.contains("larger than"))
            assertNull(result.stagedPath)
            assertEquals(staging.listFiles()?.size ?: 0, 0)
        } finally {
            root.deleteRecursively()
        }
    }
}
