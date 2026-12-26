package com.forresttechnologies.drover.companion.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.testng.Assert.assertEquals
import org.testng.Assert.assertFalse
import org.testng.Assert.assertTrue
import org.testng.annotations.Test
import java.util.concurrent.atomic.AtomicInteger

class PhoneControlTests {
    @Test
    fun aFingerIsLiftedHoweverTheTouchEnds() = runBlocking {
        suspend fun lifts(down: suspend () -> Unit, rest: suspend () -> Unit, cancel: Boolean): Int {
            val lifted = AtomicInteger()
            val started = CompletableDeferred<Unit>()
            val touch = CoroutineScope(SupervisorJob() + Dispatchers.Default).async {
                touching(
                    down = {
                        started.complete(Unit)
                        down()
                    },
                    lift = {
                        // The lift itself waits, which cancelled work cannot do.
                        delay(5)
                        lifted.incrementAndGet()
                    },
                    rest = rest,
                )
            }
            started.await()
            if (cancel) touch.cancel()
            touch.join()
            return lifted.get()
        }
        assertEquals(lifts(down = { awaitCancellation() }, rest = {}, cancel = true), 1)
        assertEquals(lifts(down = {}, rest = { awaitCancellation() }, cancel = true), 1)
        assertEquals(lifts(down = {}, rest = { throw ConnectorRefusedException("Paused.") }, cancel = false), 1)
        assertEquals(lifts(down = {}, rest = {}, cancel = false), 0)
    }

    @Test
    fun aTouchTakesTheScreenBackBetweenABotsSteps() {
        var time = 0L
        val session = PhoneSession { time }
        fun pauses(app: String = "com.example.notes", consentPending: Boolean = false) = PhoneSettings()
            .shouldPauseForTouch(session.controlling(), consentPending) { app }

        assertFalse(pauses())
        // Marks alone are no control.
        session.begin("talk", control = false)
        assertFalse(pauses())
        session.begin("talk")
        session.finish("talk")
        time += 60_000
        assertTrue(pauses())
        // Marks after a step do not end the control.
        session.begin("talk", control = false)
        assertTrue(pauses())
        // Answering the question, in its notification or beside it, and chatting pause nothing.
        assertFalse(pauses(consentPending = true))
        assertFalse(pauses("com.android.systemui"))
        assertFalse(pauses("ai.droverhand.client"))
        time += 120_000
        assertFalse(pauses())
        session.begin("other")
        assertTrue(pauses())
        session.release()
        assertFalse(pauses())
    }

    private class Node(val name: String, vararg val below: Node)

    private fun chain(length: Int): Node = (length - 1 downTo 1).fold(Node("$length")) { node, at -> Node("$at", node) }

    @Test
    fun aTreeIsReadInOrderUpToItsLimit() = runBlocking {
        val tree = Node("a", Node("b", Node("c")), Node("d"))
        fun below(node: Node) = node.below.asSequence()
        val all = mutableListOf<String>()
        assertTrue(walkTree(tree, ::below) { node, depth -> all.add("${node.name}$depth") })
        assertEquals(all, listOf("a0", "b1", "c2", "d1"))

        val some = mutableListOf<String>()
        assertFalse(walkTree(tree, ::below, limit = 3) { node, _ -> some.add(node.name) })
        assertEquals(some, listOf("a", "b", "c"))
        assertTrue(walkTree(tree, ::below, limit = 4) { _, _ -> true })

        // Nodes that say nothing count as well, since each was asked for.
        val wide = Node("root", *Array(ConnectorLimits.MAX_TREE_NODES * 2) { Node("") })
        var asked = 0
        assertFalse(walkTree(wide, ::below) { _, _ -> ++asked > 0 })
        assertEquals(asked, ConnectorLimits.MAX_TREE_NODES)

        assertTrue(walkTree(chain(81), ::below) { _, _ -> true })
        assertFalse(walkTree(chain(82), ::below) { _, _ -> true })
    }

    @Test
    fun readingATreeStopsWithItsJob() = runBlocking {
        val wide = Node("root", *Array(100) { Node("") })
        var read = 0
        val ended = runCatching {
            coroutineScope {
                walkTree(wide, { it.below.asSequence() }) { _, _ ->
                    if (++read == 10) cancel()
                    true
                }
            }
        }
        assertTrue(ended.exceptionOrNull() is CancellationException)
        assertEquals(read, 10)
    }
}
