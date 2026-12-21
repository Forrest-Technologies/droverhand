package com.forresttechnologies.drover.companion.core

enum class SimSetup { UNAVAILABLE, CHECKING, ENABLED, PAUSED, RECHECK, OFF }

// The provider starts disabled. Only the consent flow can enable it and request Shizuku access.
fun simSetup(api: Int, checking: Boolean, enabled: Boolean, paused: Boolean, configured: Boolean) = when {
    api < 36 -> SimSetup.UNAVAILABLE
    checking -> SimSetup.CHECKING
    enabled -> SimSetup.ENABLED
    paused -> SimSetup.PAUSED
    configured -> SimSetup.RECHECK
    else -> SimSetup.OFF
}
