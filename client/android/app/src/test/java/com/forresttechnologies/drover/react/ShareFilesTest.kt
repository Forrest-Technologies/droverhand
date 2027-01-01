package com.forresttechnologies.drover.react

import java.nio.file.Files
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class ShareFilesTest {
    @Test
    fun allowsOnlyExternalContentAuthorities() {
        val own = "sample.files"
        assertTrue(ShareFiles.readable("content", "sample.external", own))
        for (scheme in listOf(null, "file", "https", "android.resource")) {
            assertFalse(ShareFiles.readable(scheme, "sample.external", own))
        }
        for (authority in listOf(null, "", "sample.files", "SAMPLE.files", "0@sample.files")) {
            assertFalse(ShareFiles.readable("content", authority, own))
        }
    }

    @Test
    fun grantsNeverAliasAndExpiredCopiesAreRemoved() {
        val root = Files.createTempDirectory("share-test").toFile()
        try {
            val files = ShareFiles(root)
            files.begin("../sample\u202E.txt")
            files.append(byteArrayOf(1))
            files.append(byteArrayOf(2))
            val first = files.finish()
            assertEquals(first.name, "sample.txt")
            files.begin(first.name)
            files.append(byteArrayOf(3))
            val second = files.finish()
            assertEquals(first.readBytes(), byteArrayOf(1, 2))
            assertEquals(second.readBytes(), byteArrayOf(3))
            files.begin("partial")
            assertTrue(runCatching { files.append(ByteArray(AndroidHeldFiles.MAX_CHUNK_BYTES + 1)) }.isFailure)
            files.cancel()
            assertEquals(root.resolve(ShareFiles.DIRECTORY).listFiles()?.size, 2)
            files.clean(System.currentTimeMillis() + ShareFiles.LIFETIME_MS)
            assertFalse(first.exists())
            assertFalse(second.exists())
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun sharingMeasuresTheStreamAndCleansPartialBytesOnCancellation() {
        val root = Files.createTempDirectory("share-stage").toFile()
        try {
            fun stage(limit: Long, cancellation: () -> Unit = {}) = AndroidFileStaging.stageStream(
                root, "sample.txt", "text/plain", 1, limit, "share",
                ByteArray(20_000).inputStream(), checkCancelled = cancellation,
            )
            assertTrue(stage(19_999).problem != null)
            assertTrue(root.listFiles().isNullOrEmpty())
            var reads = 0
            assertTrue(stage(20_000) { check(++reads < 2) }.problem != null)
            assertTrue(root.listFiles().isNullOrEmpty())
            val result = stage(20_000)
            assertEquals(result.size, 20_000L)
            assertEquals(result.previewText, null)
            assertEquals(result.previewDataUri, null)
        } finally {
            root.deleteRecursively()
        }
    }
}
