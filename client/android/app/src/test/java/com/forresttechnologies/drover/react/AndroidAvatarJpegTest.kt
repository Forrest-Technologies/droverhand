package com.forresttechnologies.drover.react

import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertNotNull
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidAvatarJpegTest {

    @Test
    fun readsTheSyntheticFixtureAndRejectsNonJpegOrEmptyPictures() {
        val jpeg = fixtureJpeg()
        val size = AndroidAvatarJpeg.readSize(jpeg)
        assertNotNull(size)
        assertEquals(size!!.width, 8)
        assertEquals(size.height, 6)
        assertTrue(AndroidAvatarJpeg.isJpeg(jpeg))

        assertNull(AndroidAvatarJpeg.readSize(byteArrayOf()))
        assertNull(AndroidAvatarJpeg.readSize("not-a-jpeg".toByteArray()))
        assertNull(AndroidAvatarJpeg.readSize(byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte(), 0xd9.toByte())))
        assertFalse(AndroidAvatarJpeg.isJpeg(byteArrayOf(0x00, 0x01, 0x02)))
    }

    @Test
    fun refusesAJpegWhoseLongEdgeExceedsTheAvatarBound() {
        val oversized = jpegWithSize(1281, 10)
        assertNull(AndroidAvatarJpeg.readSize(oversized))
        val allowed = jpegWithSize(1280, 720)
        val size = AndroidAvatarJpeg.readSize(allowed)
        assertNotNull(size)
        assertEquals(size!!.width, 1280)
        assertEquals(size.height, 720)
        assertNull(AndroidAvatarJpeg.readSize(jpegWithSize(1280, 721)))
    }

    @Test
    fun storeKeepsStillWhenTheDecoderRejectsAPictureAndClearsOnStall() {
        val store = AndroidAvatarStore { null }
        assertFalse(store.showLiveJpeg(fixtureJpeg()))
        assertEquals(store.face, AndroidAvatarStore.Face.STILL)
        store.showStalled()
        assertEquals(store.face, AndroidAvatarStore.Face.STALLED)
        store.showStill()
        assertEquals(store.face, AndroidAvatarStore.Face.STILL)
        assertFalse(store.showLiveJpeg("nope".toByteArray()))
    }

    private fun fixtureJpeg(): ByteArray {
        val stream = javaClass.classLoader?.getResourceAsStream("avatar-8x6.jpg")
        if (stream != null) return stream.readBytes()
        val candidates = listOf(
            java.io.File("src/test/resources/avatar-8x6.jpg"),
            java.io.File("../../tests/fixtures/avatar-8x6.jpg"),
            java.io.File("client/tests/fixtures/avatar-8x6.jpg"),
        )
        for (file in candidates) {
            if (file.isFile) return file.readBytes()
        }
        throw AssertionError("The synthetic avatar JPEG fixture is missing.")
    }

    private fun jpegWithSize(width: Int, height: Int): ByteArray {
        // Minimal JPEG wrapper around a SOF0 marker with the requested size. Decode is not required.
        val sof = byteArrayOf(
            0xff.toByte(), 0xc0.toByte(),
            0x00, 0x11,
            0x08,
            ((height shr 8) and 0xff).toByte(), (height and 0xff).toByte(),
            ((width shr 8) and 0xff).toByte(), (width and 0xff).toByte(),
            0x03, 0x01, 0x11, 0x00, 0x02, 0x11, 0x00, 0x03, 0x11, 0x01,
        )
        return byteArrayOf(0xff.toByte(), 0xd8.toByte()) + sof + byteArrayOf(0xff.toByte(), 0xd9.toByte())
    }
}
