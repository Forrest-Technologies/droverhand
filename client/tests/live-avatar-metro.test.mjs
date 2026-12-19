import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { getDefaultConfig } from '@react-native/metro-config'
import { runBuild } from 'metro'

const root = resolve(import.meta.dirname, '..')
const entry = resolve(root, 'tests/fixtures/liveAvatarEntry.ts')
const liveAvatar = resolve(root, 'src/LiveAvatar.apple.tsx')

function applyAppleHost(config) {
    const previous = config.resolver.resolveRequest
    config.resolver.resolveRequest = (context, moduleName, platform) => {
        if (moduleName === './LiveAvatar' || moduleName.endsWith('/LiveAvatar')) {
            return { type: 'sourceFile', filePath: liveAvatar }
        }
        if (previous) return previous(context, moduleName, platform)
        return context.resolveRequest(context, moduleName, platform)
    }
}

async function bundle(platform, appleHost) {
    const config = getDefaultConfig(root)
    config.watchFolders = [root]
    config.maxWorkers = 2
    if (appleHost) applyAppleHost(config)
    return runBuild(config, {
        entry,
        sourceMap: true,
        sourceMapUrl: 'internal.map',
        dev: false,
        minify: false,
        platform,
    })
}

test('the Apple host Metro resolver maps LiveAvatar to LiveAvatar.apple.tsx', () => {
    const bundleSource = readFileSync(resolve(root, 'bundle.cjs'), 'utf8')
    assert.match(bundleSource, /LiveAvatar\.apple\.tsx/)
    assert.match(bundleSource, /moduleName === '\.\/LiveAvatar'/)
})

test('default Metro iOS resolution does not pick LiveAvatar.apple.tsx', async () => {
    await assert.rejects(() => bundle('ios', false), /LiveAvatar/)
})

test('Apple host Metro resolves LiveAvatar.apple.tsx on iOS', async () => {
    const { code, map } = await bundle('ios', true)
    const sources = JSON.parse(map).sections.flatMap((section) => section.map.sources)
    assert.equal(
        sources.some((source) => source.endsWith('LiveAvatar.apple.tsx')),
        true,
    )
    assert.match(code, /DroverAvatarView/)
})

test('Metro does not resolve LiveAvatar.apple.tsx on Android', async () => {
    await assert.rejects(() => bundle('android', false), /LiveAvatar/)
})
