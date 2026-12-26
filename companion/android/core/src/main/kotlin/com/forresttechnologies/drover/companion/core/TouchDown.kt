package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext

/**
 * Puts a finger down with [down] and does the [rest] of the touch. Whatever ends it before the rest
 * is done, also while the finger goes down, [lift] runs, even in work that is already cancelled.
 */
suspend fun touching(down: suspend () -> Unit, lift: suspend () -> Unit, rest: suspend () -> Unit) {
    var done = false
    try {
        down()
        rest()
        done = true
    } finally {
        if (!done) withContext(NonCancellable) { lift() }
    }
}
