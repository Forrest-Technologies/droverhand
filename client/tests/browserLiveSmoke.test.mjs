import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { contentSecurityPolicy } from '../browser/playwright.mjs'
import { postgresImage, servingSettings } from '../integration/python-server.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const repository = path.resolve(root, '..')

test('the live Chromium Python browser smoke stays opt-in and out of npm test and check', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.check.includes('browser'), false)
    assert.equal(manifest.scripts.check.includes('live.mjs'), false)
    assert.equal(manifest.dependencies['playwright'], undefined)
    assert.equal(manifest.devDependencies['playwright'], undefined)

    const live = fs.readFileSync(path.join(root, 'browser/live.mjs'), 'utf8')
    assert.match(live, /buildStaticWeb/)
    assert.match(live, /startSampleModel/)
    assert.match(live, /--initialize-database/)
    assert.match(live, /--worker/)
    assert.match(live, /__Host-Drover\.Session/)
    assert.match(live, /XSRF-TOKEN/)
    assert.match(live, /page\.reload/)
    assert.match(live, /waitForEvent\('download'/)
    assert.match(live, /waitForEvent\('filechooser'/)
    assert.match(live, /setFiles\(/)
    assert.match(live, /Project name/)
    assert.match(live, /Sign out/)
    assert.match(live, /cleanup/)
    assert.doesNotMatch(live, /ERR_ALPN_NEGOTIATION_FAILED/)
    assert.doesNotMatch(live, /dotnet|Drover\.Server|Drover\.Presentation\.Tests|SecurityHeaders\.cs|:8080/)
})

test('browser harness CSP and Playwright helpers have no stale .NET references', async () => {
    const policy = await contentSecurityPolicy(repository)
    assert.match(policy, /default-src 'self'/)
    assert.match(policy, /frame-ancestors 'none'/)
    assert.match(policy, /frame-src 'none'$/)

    for (const rel of ['browser/playwright.mjs', 'browser/run.mjs', 'browser/live.mjs', 'browser/README.md']) {
        const source = fs.readFileSync(path.join(root, rel), 'utf8')
        assert.doesNotMatch(source, /SecurityHeaders\.cs|Drover\.Presentation\.Tests|Drover\.Server/)
    }
})

test('servingSettings sets NativeClient__Path only when webRoot is provided and keeps one worker', () => {
    const withoutWeb = servingSettings({ pgPort: 5432, appPassword: 'app', serverPort: 4000, keys: '/k', files: '/f' })
    assert.equal('NativeClient__Path' in withoutWeb, false)
    assert.equal(withoutWeb.Runs__Workers, '1')
    assert.equal(withoutWeb.DROVER_BIND, '127.0.0.1')

    const withWeb = servingSettings({
        pgPort: 5432,
        appPassword: 'app',
        serverPort: 4000,
        keys: '/k',
        files: '/f',
        webRoot: '/w',
    })
    assert.equal(withWeb.NativeClient__Path, '/w')
    assert.equal(withWeb.Runs__Workers, '1')
})

test('the shared postgresImage matches the pinned compose.yaml digest', () => {
    const compose = fs.readFileSync(path.join(repository, 'compose.yaml'), 'utf8')
    const image = compose.match(/pgvector\/pgvector:\S+@sha256:[0-9a-f]{64}/)?.[0]
    assert.ok(image)
    assert.equal(postgresImage, image)
})
