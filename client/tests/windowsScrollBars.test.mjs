import assert from 'node:assert/strict'
import test from 'node:test'
import { watchScrollBars } from '../src/windowsScrollBars.ts'

const size = (height, width = 100) => ({ width, height })
const settled = () => new Promise((resolve) => setTimeout(resolve))

// Windows as it is: a bar that finds everything in view stays hidden until it is asked for anew.
function start() {
    const asked = []
    const watch = watchScrollBars(async () => {}, (bars) => asked.push(bars.down))
    return { watch, asked }
}

test('a bar is asked for only while there is something to scroll', async () => {
    const { watch, asked } = start()
    watch.framed(size(400))
    watch.filled(size(300))
    await settled()
    assert.deepEqual(asked, [])
    watch.filled(size(500))
    await settled()
    assert.deepEqual(asked, [true])
    // A reply that grows asks for nothing new, so the bar does not blink.
    for (let height = 510; height < 900; height += 10) {
        watch.filled(size(height))
        await settled()
    }
    watch.framed(size(380))
    await settled()
    assert.deepEqual(asked, [true])
    watch.filled(size(200))
    await settled()
    assert.deepEqual(asked, [true, false])
})

test('a bar that Windows hid between two sizes is asked for again', async () => {
    for (const frameFirst of [true, false]) {
        const { watch, asked } = start()
        watch.framed(size(250))
        watch.filled(size(280))
        await settled()
        // The new content fits the old frame.
        if (frameFirst) watch.framed(size(126))
        watch.filled(size(192))
        if (!frameFirst) watch.framed(size(126))
        await settled()
        assert.deepEqual(asked, [true, false, true])
    }
})

test('another display scale asks again, and a removed view asks for nothing', async () => {
    const { watch, asked } = start()
    watch.framed(size(100))
    watch.filled(size(200))
    await settled()
    watch.rescale()
    await settled()
    assert.deepEqual(asked, [true, false, true])
    watch.filled(size(50))
    watch.stop()
    await settled()
    assert.deepEqual(asked, [true, false, true])
})

test('each direction has its own bar', async () => {
    const shown = []
    const watch = watchScrollBars(async () => {}, (bars) => shown.push(bars))
    watch.framed(size(100, 100))
    watch.filled(size(100, 300))
    await settled()
    assert.deepEqual(shown, [{ down: false, across: true }])
})
