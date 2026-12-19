package com.forresttechnologies.drover.react

import java.nio.file.Files
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidHeldFilesTest {

    @Test
    fun readsHeldBytesInBoundedChunksAndDeletesOnRelease() {
        val root = Files.createTempDirectory("drover-held").toFile()
        try {
            val staging = root.resolve(AndroidFileStaging.STAGED_DIR_NAME).apply { mkdirs() }
            val saved = root.resolve(AndroidHeldFiles.SAVED_DIR_NAME)
            val held = AndroidHeldFiles(staging, saved, maxChunkBytes = 4)
            val payload = byteArrayOf(0x00, 0xff.toByte(), 0x80.toByte(), 0xc3.toByte(), 0x28, 0x0a)
            val file = staging.resolve("android-file-1.bin")
            file.writeBytes(payload)
            held.hold("android-file-1", file)

            val first = held.read("android-file-1", 0, 4)
            val second = held.read("android-file-1", 4, 4)
            assertEquals(first, payload.copyOfRange(0, 4))
            assertEquals(second, payload.copyOfRange(4, 6))
            assertEquals(held.read("android-file-1", 6, 4).size, 0)

            held.release("android-file-1")
            assertFalse(file.exists())
            try {
                held.read("android-file-1", 0, 4)
                throw AssertionError("released files must not stay readable")
            } catch (ex: IllegalStateException) {
                assertEquals(ex.message, AndroidHeldFiles.GONE)
            }
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun refusesEscapesOversizedReadsAndKeepsSavedBytes() {
        val root = Files.createTempDirectory("drover-held-guard").toFile()
        try {
            val staging = root.resolve(AndroidFileStaging.STAGED_DIR_NAME).apply { mkdirs() }
            val saved = root.resolve(AndroidHeldFiles.SAVED_DIR_NAME)
            val held = AndroidHeldFiles(staging, saved, maxChunkBytes = 8, maxSaveBytes = 4)
            val outside = root.resolve("outside.bin").apply { writeBytes(byteArrayOf(1)) }
            try {
                held.hold("android-file-2", outside)
                throw AssertionError("a file outside staging must not be held")
            } catch (ex: IllegalArgumentException) {
                assertEquals(ex.message, AndroidHeldFiles.UNREADABLE)
            }
            try {
                held.hold("../escape", staging.resolve("android-file-2.bin").apply { writeBytes(byteArrayOf(1)) })
                throw AssertionError("a path id must not be held")
            } catch (ex: IllegalArgumentException) {
                assertEquals(ex.message, AndroidHeldFiles.UNREADABLE)
            }

            val file = staging.resolve("android-file-3.bin").apply { writeBytes(byteArrayOf(9, 8, 7)) }
            held.hold("android-file-3", file)
            try {
                held.read("android-file-3", 0, 9)
                throw AssertionError("a read past the chunk bound must fail")
            } catch (ex: IllegalArgumentException) {
                assertEquals(ex.message, AndroidHeldFiles.UNREADABLE)
            }

            val kept = held.save("notes a.md", byteArrayOf(1, 2, 3, 4))
            assertTrue(kept.exists())
            assertEquals(kept.readBytes(), byteArrayOf(1, 2, 3, 4))
            try {
                held.save("big.bin", byteArrayOf(1, 2, 3, 4, 5))
                throw AssertionError("an oversized save must fail")
            } catch (ex: IllegalArgumentException) {
                assertEquals(ex.message, AndroidHeldFiles.OVERSIZE)
            }
        } finally {
            root.deleteRecursively()
        }
    }
}
