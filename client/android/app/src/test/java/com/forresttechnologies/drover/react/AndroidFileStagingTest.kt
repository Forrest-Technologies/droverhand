package com.forresttechnologies.drover.react

import java.io.ByteArrayInputStream
import java.io.File
import java.nio.charset.StandardCharsets
import java.nio.file.Files
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidFileStagingTest {

    @Test
    fun sanitizesPathTraversalAndControlCharacters() {
        assertEquals(AndroidFileStaging.sanitizeDisplayName("../../etc/passwd"), "passwd")
        assertEquals(AndroidFileStaging.sanitizeDisplayName("C:\\temp\\notes\u0000.txt"), "notes.txt")
        assertEquals(AndroidFileStaging.sanitizeDisplayName("..."), "file")
        assertEquals(AndroidFileStaging.sanitizeDisplayName(null), "file")
    }

    @Test
    fun stagesTextAndTruncatesPreviewAtContractBoundary() {
        val tempRoot = Files.createTempDirectory("drover-stage-test").toFile()
        try {
            val content = "a".repeat(AndroidFileStaging.MAX_TEXT_PREVIEW_CHARS + 500)
            val result = AndroidFileStaging.stageStream(
                stagingDir = File(tempRoot, AndroidFileStaging.STAGED_DIR_NAME),
                rawName = "sample-log.txt",
                rawMime = "text/plain",
                declaredSize = content.length.toLong(),
                maxBytes = AndroidFileStaging.DEFAULT_MAX_UPLOAD_BYTES,
                purpose = "attachment",
                stream = ByteArrayInputStream(content.toByteArray(StandardCharsets.UTF_8)),
                idGenerator = { "staged-1" },
            )

            assertNull(result.problem)
            assertEquals(result.id, "staged-1")
            assertEquals(result.kind, "text")
            assertEquals(result.previewText?.length, AndroidFileStaging.MAX_TEXT_PREVIEW_CHARS)
            assertTrue(result.previewCut)
            assertTrue(File(result.stagedPath!!).exists())

            AndroidFileStaging.cleanupStaleFiles(tempRoot)
            assertFalse(File(result.stagedPath!!).exists())
        } finally {
            tempRoot.deleteRecursively()
        }
    }

    @Test
    fun rejectsOversizedFilesAndNonImagePortraits() {
        val tempRoot = Files.createTempDirectory("drover-stage-limit").toFile()
        try {
            val badPortrait = AndroidFileStaging.stageStream(
                stagingDir = tempRoot,
                rawName = "doc.pdf",
                rawMime = "application/pdf",
                declaredSize = 100L,
                maxBytes = AndroidFileStaging.DEFAULT_MAX_UPLOAD_BYTES,
                purpose = "portrait",
                stream = ByteArrayInputStream(byteArrayOf(1, 2, 3)),
            )
            assertNotNull(badPortrait.problem)

            val oversized = AndroidFileStaging.stageStream(
                stagingDir = tempRoot,
                rawName = "big.txt",
                rawMime = "text/plain",
                declaredSize = null,
                maxBytes = 1024L,
                purpose = "attachment",
                stream = ByteArrayInputStream(ByteArray(2048)),
            )
            assertNotNull(oversized.problem)
            assertNull(oversized.stagedPath)
        } finally {
            tempRoot.deleteRecursively()
        }
    }
}
