import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { contentSecurityPolicy } from '../browser/playwright.mjs'
import { createResponder, harnessModule, launchArgs, origin } from '../browser/speech.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

test('the Chromium speech proof stays opt-in, adds no dependencies, and starts no server', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.check.includes('speech.mjs'), false)
    for (const name of ['playwright', 'esbuild']) {
        assert.equal(manifest.dependencies[name], undefined)
        assert.equal(manifest.devDependencies[name], undefined)
    }
    const source = fs.readFileSync(path.join(root, 'browser/speech.mjs'), 'utf8')
    assert.doesNotMatch(source, /node:http|node:net|createServer|\.listen\(|docker/i)
})

test('the proof launches Chromium muted, on a fake microphone, with a gesture required for audio', () => {
    assert.ok(launchArgs.includes('--use-fake-device-for-media-stream'))
    assert.ok(launchArgs.includes('--mute-audio'))
    assert.ok(launchArgs.includes('--autoplay-policy=document-user-activation-required'))
    assert.equal(launchArgs.includes('--use-fake-ui-for-media-stream'), false)
    assert.equal(new URL(origin).hostname, '127.0.0.1')
})

test('intercepted responses carry the Python policy and hold the two shipped modules', async () => {
    const csp = await contentSecurityPolicy()
    const { respond, served } = await createResponder(csp)

    for (const pathname of ['/', '/away', '/harness.js', '/clip.wav', '/clip.pcm']) {
        const response = await respond(origin + pathname)
        assert.equal(response.status, 200, pathname)
        assert.equal(response.headers['content-security-policy'], csp, pathname)
    }
    assert.doesNotMatch((await respond(`${origin}/`)).body, /<script(?![^>]*\ssrc=)/)

    for (const name of ['browserRecorder', 'browserSpeechPlayback']) {
        assert.match(harnessModule(), new RegExp(`from '/src/${name}\\.ts'`))
        const response = await respond(`${origin}/src/${name}.ts`)
        assert.equal(response.headers['content-type'], 'text/javascript')
        assert.match(response.body, /export function createBrowser/)
        // Types are gone and the runtime imports are kept for the browser to follow.
        assert.doesNotMatch(response.body, /import type|export type|: Promise</)
        assert.match(response.body, /from '\.\/call\/browserAudio\.ts'/)
    }
    assert.deepEqual([...served].sort(), ['/src/browserRecorder.ts', '/src/browserSpeechPlayback.ts'])
})

test('anything else is refused: other origins, queries, missing files, and paths outside src', async () => {
    const { respond, served } = await createResponder('default-src \'self\'')
    for (const url of [
        'https://example.test/',
        'http://127.0.0.1:8080/',
        `${origin}/api/session`,
        `${origin}/?probe=1`,
        `${origin}/src/missing.ts`,
        `${origin}/package.json`,
        `${origin}/src/..%2Fbrowser%2Fspeech.mjs`,
        `${origin}/src/..%2F..%2Fclient%2Findex.ts`,
    ]) {
        assert.equal(await respond(url), null, url)
    }
    assert.equal(served.size, 0)
})
