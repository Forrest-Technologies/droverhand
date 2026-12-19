package com.forresttechnologies.drover.companion.core

/**
 * Parses clipboard or manually pasted pairing input into server address and one-time code.
 * Accepts:
 *   - `drover-connector https://drover.example ABCD-EFGH-JKLM`
 *   - `https://drover.example ABCD-EFGH-JKLM`
 *   - a standalone HTTPS URL or a standalone pairing code
 */
object PairingText {
    data class Parsed(val address: String? = null, val code: String? = null)

    private val codePattern = Regex("^[A-Za-z0-9]{4}(?:-[A-Za-z0-9]{4}){1,3}$")

    fun parse(raw: String?): Parsed {
        if (raw.isNullOrBlank()) return Parsed()
        val tokens = raw.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (tokens.isEmpty()) return Parsed()

        var address: String? = null
        var code: String? = null

        for (token in tokens) {
            val cleaned = token.trim('"', '\'', ',', ';')
            if (cleaned.equals("drover-connector", ignoreCase = true)) continue
            if (address == null && (cleaned.startsWith("https://", ignoreCase = true) ||
                    cleaned.startsWith("http://", ignoreCase = true))
            ) {
                address = cleaned
                continue
            }
            if (code == null && isLikelyCode(cleaned)) {
                code = cleaned.uppercase()
            }
        }
        return Parsed(address = address, code = code)
    }

    fun isLikelyCode(token: String): Boolean {
        val trimmed = token.trim()
        if (codePattern.matches(trimmed)) return true
        val stripped = trimmed.replace("-", "")
        return stripped.length in 8..16 && stripped.all { it.isLetterOrDigit() } && !trimmed.contains("://")
    }
}
