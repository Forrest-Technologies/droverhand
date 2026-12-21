import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const build = fs.readFileSync(path.join(root, 'browser/build.mjs'), 'utf8')
const proof = fs.readFileSync(path.join(root, 'browser/run.mjs'), 'utf8')
const readme = fs.readFileSync(path.join(root, 'browser/README.md'), 'utf8')
const scratchManifest = JSON.parse(fs.readFileSync(path.join(root, 'browser/scratch/package.json'), 'utf8'))
const scratchLock = JSON.parse(fs.readFileSync(path.join(root, 'browser/scratch/package-lock.json'), 'utf8'))

test('the static web build stays opt-in and out of npm test', () => {
    const manifest = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))
    assert.equal(manifest.scripts.test, 'node --test tests/*.mjs')
    assert.equal(manifest.scripts.browser, 'node browser/build.mjs')
    assert.equal(manifest.scripts.check.includes('browser'), false)
    assert.equal(manifest.scripts.check.includes('react-native-web'), false)
    assert.equal(manifest.dependencies['react-native-web'], undefined)
    assert.equal(manifest.dependencies['react-dom'], undefined)
    assert.equal(manifest.devDependencies['react-native-web'], undefined)
    assert.equal(manifest.devDependencies['react-dom'], undefined)
    assert.match(readme, /not part of `npm test`/)
    assert.match(readme, /does not change native defaults or shipping workflows/)
})

test('the static web build pins scratch packages, caps Metro at one worker, and does not launch a browser', () => {
    assert.deepEqual(scratchManifest.dependencies, {
        react: '19.3.0',
        'react-dom': '19.3.0',
        'react-native-web': '0.21.2',
    })
    assert.equal(scratchLock.packages[''].dependencies.react, '19.3.0')
    assert.equal(scratchLock.packages['node_modules/react'].version, '19.3.0')
    assert.equal(scratchLock.packages['node_modules/react-dom'].version, '19.3.0')
    assert.equal(scratchLock.packages['node_modules/react-native-web'].version, '0.21.2')
    assert.match(build, /npm',\s*\['ci'/)
    assert.match(build, /metroWorkers = 1/)
    assert.match(build, /config.maxWorkers = metroWorkers/)
    assert.match(build, /index\.browser\.js/)
    assert.match(build, /service-worker\.js/)
    assert.match(build, /manifest\.webmanifest/)
    assert.match(build, /licenses\/allowed\.json/)
    assert.doesNotMatch(build, /playwright/i)
    assert.doesNotMatch(build, /chromium/i)
    assert.match(proof, /buildStaticWeb/)
    const bundle = fs.readFileSync(path.join(root, 'bundle.cjs'), 'utf8')
    assert.match(bundle, /ios: \{ entry: 'index.apple.js', appleHost: true \}/)
    assert.match(bundle, /android: \{ entry: 'index.android.js', appleHost: false \}/)
    assert.match(bundle, /config.maxWorkers = 4/)
})

test('Sprite uses callback-based Image.getSize for react-native-web compatibility', () => {
    const sprite = fs.readFileSync(path.join(root, 'src/Sprite.tsx'), 'utf8')
    assert.doesNotMatch(sprite, /Image\.getSize\([^)]*\)\s*\.then/)
    assert.match(sprite, /Image\.getSize\(\s*uri\s*,\s*\(\s*width\s*,\s*height\s*\)\s*=>/)
})
