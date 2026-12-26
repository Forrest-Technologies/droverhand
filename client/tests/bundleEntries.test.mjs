import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { spawnSync } from 'node:child_process'

const root = resolve(import.meta.dirname, '..')

test('extensionless imports resolve to one TypeScript file on case-insensitive filesystems', () => {
    const modules = new Map()
    for (const file of readdirSync(resolve(root, 'src'), { recursive: true })) {
        if (!/\.tsx?$/.test(file)) continue
        const name = file.replace(/\.tsx?$/, '').toLowerCase()
        assert.ok(!modules.has(name), `${file} conflicts with ${modules.get(name)}`)
        modules.set(name, file)
    }
})

test('native bundler defaults to the Apple and Android live entries', () => {
    const bundle = readFileSync(resolve(root, 'bundle.cjs'), 'utf8')
    assert.match(bundle, /ios: \{ entry: 'index.apple.js', appleHost: true \}/)
    assert.match(bundle, /android: \{ entry: 'index.android.js', appleHost: false \}/)
    const apple = readFileSync(resolve(root, 'index.apple.js'), 'utf8')
    const android = readFileSync(resolve(root, 'index.android.js'), 'utf8')
    const rollback = readFileSync(resolve(root, 'index.js'), 'utf8')
    assert.doesNotMatch(apple, /pilotRequest/)
    assert.doesNotMatch(android, /pilotRequest/)
    assert.match(rollback, /pilotRequest/)
})

test('default native bundles omit the managed gateway and keep an explicit rollback entry', () => {
    const ios = bundle(['ios', '--out', resolve(root, 'dist/test-ios.jsbundle')])
    const android = bundle(['android', '--out', resolve(root, 'dist/test-android.jsbundle')])
    const rollback = bundle(['ios', '--entry', 'index.js', '--out', resolve(root, 'dist/test-rollback.jsbundle')])
    assert.match(ios.log, /ios index\.apple\.js/)
    assert.match(android.log, /android index\.android\.js/)
    assert.match(rollback.log, /ios index\.js/)
    assert.equal(ios.code.includes('pilotRequest'), false)
    assert.equal(android.code.includes('pilotRequest'), false)
    assert.equal(rollback.code.includes('pilotRequest'), true)
    assert.equal(ios.code.includes('Apple streaming HTTP is unavailable'), true)
    assert.equal(android.code.includes('Live Android networking is unavailable'), true)
    assert.equal(ios.code.includes('DroverAvatarView'), true)
    assert.equal(android.code.includes('DroverAvatarView'), false)
    assert.equal(rollback.code.includes('DroverHttp'), false)
})

function bundle(args) {
    const result = spawnSync(process.execPath, ['bundle.cjs', ...args], {
        cwd: root,
        encoding: 'utf8',
        timeout: 120_000,
    })
    assert.equal(result.status, 0, result.stderr || result.stdout)
    const out = args[args.indexOf('--out') + 1]
    return {
        log: `${result.stdout}\n${result.stderr}`,
        code: readFileSync(out, 'utf8'),
    }
}
