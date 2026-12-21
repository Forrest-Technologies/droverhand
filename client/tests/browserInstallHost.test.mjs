import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { brandedFiles, html, shellFiles, webManifest } from '../browser/build.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const boot = fs.readFileSync(path.join(root, 'browser/boot.js'), 'utf8')
const worker = fs.readFileSync(path.join(root, 'browser/service-worker.js'), 'utf8')
const build = fs.readFileSync(path.join(root, 'browser/build.mjs'), 'utf8')
const brand = path.join(root, '../assets/brandkit/03-platforms/web')

test('the browser page registers a root worker and uses the branded install files', () => {
    const page = html()
    assert.match(page, /<base href="\/">/)
    const scripts = page.split('\n').filter(line => line.toLowerCase().includes('script'))
    assert.deepEqual(scripts, [
        '<script src="/boot.js"></script>',
        '<script src="/app.js"></script>',
    ])
    assert.match(page, /rel="manifest" href="\/manifest.webmanifest"/)
    assert.match(page, /apple-touch-icon/)
    assert.match(boot, /register\('\/service-worker.js', \{ scope: '\/', updateViaCache: 'none' \}\)/)
    assert.doesNotMatch(boot, /postMessage|location\.reload|controllerchange/)
    const manifest = JSON.parse(webManifest())
    assert.equal(manifest.id, '/')
    assert.equal(manifest.start_url, '/')
    assert.equal(manifest.scope, '/')
    assert.equal(manifest.display, 'standalone')
    for (const name of brandedFiles) {
        assert.equal(fs.existsSync(path.join(brand, name)), true, name)
        assert.equal(shellFiles.includes(name), true, name)
    }
})

test('the service worker waits for consent and never caches personal or preview data', () => {
    assert.match(worker, /SKIP_WAITING/)
    assert.match(worker, /event\.data\.type === 'SKIP_WAITING'/)
    assert.match(
        worker,
        /addEventListener\('install', \(event\) => \{\n    event\.waitUntil\(cacheShell\(\)\)\n\}\)/,
    )
    assert.equal(worker.includes("addEventListener('install'") && /install[\s\S]{0,80}skipWaiting/.test(worker), false)
    assert.match(worker, /\/api\//)
    assert.match(worker, /\/health\//)
    assert.match(worker, /\/preview\//)
    assert.match(worker, /drover-shell-/)
    assert.doesNotMatch(worker, /notificationclick|showNotification|PushManager/)
    assert.match(build, /pushWorker\.js/)
    assert.match(build, /assets\/brandkit\/03-platforms\/web/)
})
