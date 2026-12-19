package com.forresttechnologies.drover.react

import android.graphics.BitmapFactory
import android.os.Bundle
import android.util.Log
import com.facebook.imagepipeline.nativecode.NativeJpegTranscoder
import com.facebook.imagepipeline.nativecode.NativeJpegTranscoderSoLoader
import com.facebook.react.ReactActivity
import com.facebook.react.ReactActivityDelegate
import com.facebook.react.defaults.DefaultReactActivityDelegate
import java.io.File

class BoltsProbeActivity : ReactActivity() {
    override fun getMainComponentName(): String = "BoltsProbe"

    override fun createReactActivityDelegate(): ReactActivityDelegate =
        DefaultReactActivityDelegate(this, mainComponentName)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        transcodeProbeJpeg()
    }

    private fun transcodeProbeJpeg() {
        val outDir = File(filesDir, "bolts-probe")
        outDir.mkdirs()
        val report = File(outDir, "transcode.txt")
        try {
            NativeJpegTranscoderSoLoader.ensure()
            val input = assets.open("bolts-probe.jpg")
            val original = input.use { stream -> stream.readBytes() }
            val before = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(original, 0, original.size, before)
            val output = File(outDir, "transcoded.jpg")
            output.outputStream().use { dest ->
                original.inputStream().use { source ->
                    NativeJpegTranscoder.transcodeJpeg(source, dest, 90, 4, 70)
                }
            }
            val encoded = output.readBytes()
            val after = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(encoded, 0, encoded.size, after)
            val jpeg = encoded.size >= 2 && encoded[0] == 0xFF.toByte() && encoded[1] == 0xD8.toByte()
            val text = buildString {
                appendLine("ok=${jpeg && after.outWidth > 0 && after.outHeight > 0}")
                appendLine("before=${before.outWidth}x${before.outHeight}")
                appendLine("after=${after.outWidth}x${after.outHeight}")
                appendLine("bytes=${encoded.size}")
                appendLine("jpeg=$jpeg")
            }
            report.writeText(text)
            Log.i("BoltsProbe", "transcode $text")
        } catch (error: Exception) {
            report.writeText("ok=false\nerror=${error.javaClass.name}: ${error.message}\n")
            Log.e("BoltsProbe", "transcode failed", error)
        }
    }
}
