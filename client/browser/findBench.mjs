// Times find over a sample conversation of 2,000 messages: the search alone in Node, then the client in Chromium.
// Run after npm run browser. The numbers describe one computer, so nothing here passes or fails on time.
import assert from 'node:assert/strict'
import { cpus } from 'node:os'
import { fileURLToPath } from 'node:url'
import { setFlagsFromString } from 'node:v8'
import { runInNewContext } from 'node:vm'
import { createConversationFind } from '../src/conversationFind.ts'
import { findable } from '../src/findText.ts'
import { projectHistory, projectThread } from '../src/view.ts'
import { findConversation, findQueries } from '../tests/fixtures/findConversation.mjs'
import { conversationHost, within } from './findHost.mjs'
import { chromiumPath, loadPlaywright } from './playwright.mjs'

const rounds = 20
const sample = findConversation()

export const benchFind = (browser, out) => within(150, 'The find benchmark', () => bench(browser, out))

async function bench(browser, out) {
    const { messages } = projectHistory(projectThread(sample.thread), { messages: sample.rows, hasEarlier: false }, sample.user)
    const shown = messages.filter(row => row.role !== 'tool')
    const characters = shown.flatMap(findable).reduce((sum, { text }) => sum + text.length, 0)
    console.log(sample.thread.title)
    console.log([cpus()[0].model.trim(), cpus().length + ' threads', process.platform, 'Node ' + process.versions.node,
        'Chromium ' + browser.version()].join(', '))
    console.log(shown.length + ' messages, ' + characters + ' characters, ' + rounds + ' rounds')
    console.log('Search alone, in Node (milliseconds)')
    const { first, timings, bytes, streaming } = engine(shown)
    console.table(timings)
    console.log('The first search also reads every message: ' + first)
    console.log('Find then holds ' + (bytes / 1048576).toFixed(1) + ' MB, ' + (bytes / characters).toFixed(1) +
        ' bytes for each character')
    console.log('Each update of a reply being written, with find open: ' + inWords(streaming) + ' more')
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, serviceWorkers: 'block' })
    try {
        await inBrowser(await context.newPage(), out)
    } finally {
        await context.close()
    }
}

function engine(shown) {
    const queue = []
    const find = createConversationFind({
        changed: () => {}, bot: () => 'Sample scout', now: () => performance.now(),
        later: run => {
            queue.push(run)
            return () => queue.splice(queue.indexOf(run), 1)
        },
    })
    function drain() {
        const slices = []
        while (queue.length) {
            const started = performance.now()
            queue.shift()()
            slices.push(performance.now() - started)
        }
        return slices
    }
    function search(query) {
        find.type('')
        find.type(query.text)
        const slices = drain()
        assert.equal(find.view.matches.length, query.matches)
        return { total: slices.reduce((sum, slice) => sum + slice, 0), longest: Math.max(...slices) }
    }
    // The last reply grows a sentence at a time.
    function streamed() {
        const last = shown.at(-1)
        const times = Array.from({ length: rounds }, (_, round) => {
            const started = performance.now()
            find.update([...shown.slice(0, -1), { ...last, text: last.text + ' The gate is open.'.repeat(round + 1) }], false)
            drain()
            return performance.now() - started
        })
        find.update(shown, false)
        drain()
        return times
    }
    const before = heap()
    find.update(shown, false)
    find.show()
    const { total, longest } = search(findQueries[0])
    const bytes = heap() - before
    return {
        bytes, streaming: streamed(), first: rounded(total) + ' ms, longest slice ' + rounded(longest) + ' ms',
        timings: Object.fromEntries(findQueries.map(query => {
            const searches = Array.from({ length: rounds }, () => search(query))
            return [query.name, { matches: query.matches, ...spread(searches.map(({ total }) => total), 'search'),
                ...spread(searches.map(({ longest }) => longest), 'longest slice') }]
        })),
    }
}

function heap() {
    setFlagsFromString('--expose_gc')
    runInNewContext('gc')()
    return process.memoryUsage().heapUsed
}

async function inBrowser(page, out) {
    const host = conversationHost(page, out)
    host.adopt(sample)
    await host.start()
    await page.getByText(/^How is the trail near/).last().waitFor()
    const opened = await page.evaluate(measureOpening, rounds)
    const { first, timings, idle } = await page.evaluate(measure, { queries: findQueries, rounds })
    console.log('The whole client in Chromium, 1280 by 800 (milliseconds)')
    console.table(Object.fromEntries(timings.map(({ name, matches, settled, landed, step, blocked }) => [name, {
        matches, ...spread(settled, 'counted'), ...spread(landed, 'on screen'), ...spread(step, 'step'),
        ...spread(blocked, 'longest block'),
    }])))
    console.log('The key to the focused field: ' + inWords(opened))
    console.log('The first search also reads every message: counted in ' + rounded(first.counted) + ' ms')
    console.log('Steps past about 1,000 messages that were never drawn: ' + first.steps.map(rounded).join(' and ') + ' ms')
    console.log('Longest block with nothing to do: ' + rounded(idle) + ' ms')
    assert.deepEqual(host.errors, [])
}

// Runs in the page. It opens the bar with the key and leaves it open the last time.
async function measureOpening(rounds) {
    const press = change => document.activeElement.dispatchEvent(
        new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...change }))
    const bar = () => document.querySelector('[data-testid=find-bar]')
    const until = async done => {
        for (const started = performance.now(); !done();) {
            if (performance.now() - started > 5000) throw new Error('Find did not open or close')
            await new Promise(resolve => setTimeout(resolve))
        }
    }
    const times = []
    for (let round = 0; round < rounds; round++) {
        if (round) {
            press({ key: 'Escape' })
            await until(() => !bar())
        }
        const started = performance.now()
        press({ key: 'f', ctrlKey: true })
        await until(() => bar()?.contains(document.activeElement))
        times.push(performance.now() - started)
    }
    return times
}

// Runs in the page, so no time is lost between the page and this script.
async function measure({ queries, rounds }) {
    const bar = document.querySelector('[data-testid=find-bar]')
    const list = document.querySelector('[data-testid=chat-history]')
    const field = bar.querySelector('input')
    const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
    const type = value => {
        setValue.call(field, value)
        field.dispatchEvent(new Event('input', { bubbles: true }))
    }
    const turn = new MessageChannel()
    let longest = 0
    // Waits turn by turn. A long time between two turns is a time nothing else could run.
    async function until(done, limit = 5000) {
        const started = performance.now()
        for (let last = started; !done();) {
            if (last - started > limit) throw new Error('Waited too long at "' + bar.innerText.split('\n')[0] + '" for ' + field.value)
            await new Promise(resolve => {
                turn.port1.onmessage = resolve
                turn.port2.postMessage(0)
            })
            const now = performance.now()
            longest = Math.max(longest, now - last)
            last = now
        }
        return performance.now()
    }
    const pause = time => new Promise(resolve => setTimeout(resolve, time))
    const status = () => bar.innerText.match(/(\d+) of (\d+)/)
    function current() {
        const mark = list.querySelector('[data-find=current]')
        if (!mark) return
        const at = mark.getBoundingClientRect()
        const view = list.getBoundingClientRect()
        return at.top >= view.top && at.bottom <= view.bottom ? mark : undefined
    }
    async function step(limit) {
        const place = status()[1]
        const started = performance.now()
        field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
        return await until(() => status()[1] !== place && current(), limit) - started
    }
    const timings = []
    const opened = performance.now()
    type(queries[0].text)
    const counted = await until(() => status()?.[2] === String(queries[0].matches), 20_000) - opened
    await until(current)
    const first = { counted, steps: [await step(30_000), await step(30_000)] }
    for (const { name, text, matches } of queries) {
        const timing = { name, matches, settled: [], landed: [], step: [], blocked: [] }
        for (let round = 0; round < rounds; round++) {
            type('')
            await pause(20)
            longest = 0
            const started = performance.now()
            type(text)
            timing.settled.push(await until(() => status()?.[2] === String(matches)) - started)
            timing.landed.push(await until(current) - started)
            timing.blocked.push(longest)
        }
        for (let round = 0; round < rounds; round++) {
            await pause(20)
            longest = 0
            timing.step.push(await step())
            timing.blocked.push(longest)
        }
        timings.push(timing)
    }
    type('')
    await pause(200)
    longest = 0
    const end = performance.now() + 1000
    await until(() => performance.now() > end)
    return { first, timings, idle: longest }
}

function spread(times, name) {
    const sorted = times.toSorted((a, b) => a - b)
    const middle = sorted.length / 2
    return {
        [name + ' median']: rounded((sorted[middle - 1] + sorted[middle]) / 2),
        [name + ' p95']: rounded(sorted[Math.ceil(sorted.length * 0.95) - 1]),
    }
}

const inWords = times => Object.entries(spread(times, 'time')).map(([name, time]) => name.slice(5) + ' ' + time + ' ms').join(', ')

const rounded = time => Math.round(time * 10) / 10

if (process.argv[1] === fileURLToPath(import.meta.url)) {
    const { chromium } = await loadPlaywright()
    const browser = await chromium.launch({ executablePath: await chromiumPath(), headless: true })
    try {
        await benchFind(browser)
    } finally {
        await browser.close()
    }
}
