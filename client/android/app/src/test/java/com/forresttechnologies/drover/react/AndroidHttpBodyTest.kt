package com.forresttechnologies.drover.react

import java.util.Base64
import org.testng.Assert.assertEquals
import org.testng.Assert.assertNull
import org.testng.Assert.assertTrue
import org.testng.annotations.Test

class AndroidHttpBodyTest {

    @Test
    fun keepsJsonAsUtf8AndBinaryAsExactBytes() {
        val json = AndroidHttpBody.decode("{\"ok\":true}", null)
        assertEquals(String(json!!, Charsets.UTF_8), "{\"ok\":true}")

        val payload = byteArrayOf(0x00, 0xff.toByte(), 0x80.toByte(), 0xc3.toByte(), 0x28, 0x0a, 0x7f, 0xfe.toByte())
        val encoded = Base64.getEncoder().encodeToString(payload)
        val decoded = AndroidHttpBody.decode(null, encoded)
        assertTrue(decoded!!.contentEquals(payload))
        assertNull(AndroidHttpBody.decode(null, null))
    }

    @Test
    fun refusesAMixedBodyAndInvalidBase64() {
        try {
            AndroidHttpBody.decode("text", "YQ==")
            throw AssertionError("a request cannot carry both bodies")
        } catch (ex: IllegalArgumentException) {
            assertEquals(ex.message, AndroidHttpBody.UNOPENABLE)
        }
        try {
            AndroidHttpBody.decode(null, "not base64!")
            throw AssertionError("invalid Base64 must fail")
        } catch (ex: IllegalArgumentException) {
            assertEquals(ex.message, AndroidHttpBody.UNOPENABLE)
        }
    }
}
