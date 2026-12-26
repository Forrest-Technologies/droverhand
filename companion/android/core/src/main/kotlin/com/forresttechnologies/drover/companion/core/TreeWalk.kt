package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

/** Deeper than any app nests, so that a tree that never ends does. */
private const val MAX_TREE_DEPTH = 80

/**
 * Visits a window's nodes, each before its children, until [visit] answers false. It reads at most
 * [limit] of them, since each is a question to the app, and stops as soon as the work is cancelled.
 * Two walks over the same tree reach the same nodes. False when some were left out.
 */
suspend fun <N> walkTree(
    root: N,
    children: (N) -> Sequence<N>,
    limit: Int = ConnectorLimits.MAX_TREE_NODES,
    visit: (node: N, depth: Int) -> Boolean,
): Boolean {
    val open = ArrayDeque(listOf(sequenceOf(root).iterator()))
    var read = 0
    var whole = true
    while (open.isNotEmpty()) {
        currentCoroutineContext().ensureActive()
        val siblings = open.last()
        if (!siblings.hasNext()) {
            open.removeLast()
            continue
        }
        if (read++ == limit) return false
        val node = siblings.next()
        val depth = open.size - 1
        if (!visit(node, depth)) return whole
        val below = children(node).iterator()
        if (depth < MAX_TREE_DEPTH) open.addLast(below) else if (below.hasNext()) whole = false
    }
    return whole
}
