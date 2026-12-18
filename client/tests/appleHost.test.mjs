import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const root = resolve(import.meta.dirname, '..')

test('Apple development identity stays distinct from the release identifier', () => {
    const plist = readFileSync(resolve(root, 'apple/Info.plist'), 'utf8')
    assert.match(plist, /<string>ai\.droverhand\.client\.dev<\/string>/)
    assert.doesNotMatch(plist, /<string>ai\.droverhand\.client<\/string>/)
    assert.doesNotMatch(plist, /com\.forresttechnologies\.drover\.client/)
})

test('Apple build includes sibling Networking and Media modules when those files exist', () => {
    const build = readFileSync(resolve(root, 'apple/tools/build.sh'), 'utf8')
    assert.match(build, /Networking\/\*\.mm/)
    assert.match(build, /Media\/\*\.mm/)
    const bundle = readFileSync(resolve(root, 'bundle.cjs'), 'utf8')
    assert.doesNotMatch(bundle, /appleFetchAbsent/)
    const entry = readFileSync(resolve(root, 'index.apple.js'), 'utf8')
    assert.match(entry, /createApiTransport|createAppleEntryTransport/)
    assert.match(entry, /bindAppleHttp.*NativeModules.DroverHttp/)
    assert.match(entry, /attachmentFetch: appleAttachmentFetch/)
    assert.doesNotMatch(entry, /pilotRequest/)
})

test('production Apple registration stays on the pilot entry', () => {
    const index = readFileSync(resolve(root, 'index.js'), 'utf8')
    assert.match(index, /pilotRequest/)
})
