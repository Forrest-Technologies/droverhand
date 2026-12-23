import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { createWindowsFileOperations } from '../src/windowsFiles.ts'
import { windowsMedia } from '../src/windowsMedia.ts'

test('a dropped file is read by its ticket and a closed save dialog reports a cancelled save', async () => {
    const calls = []
    const files = createWindowsFileOperations({
        async pick(ticket) {
            calls.push(['pick', ticket])
            return ticket === 7 ? { localId: 'w1', name: 'a.txt', size: 3, contentType: 'text/plain' } : null
        },
        read: async () => 'YWJj',
        release: async (id) => void calls.push(['release', id]),
        async save(name, bytes) {
            calls.push(['save', name, bytes])
            return name !== 'closed.txt'
        },
    })
    assert.equal(await files.pick({ purpose: 'attachment' }), null)
    const picked = await files.pick({ purpose: 'attachment', ticket: 7 })
    assert.equal(picked.name, 'a.txt')
    assert.equal(await files.save({ name: 'closed.txt', bytes: new Uint8Array([97]) }), false)
    assert.equal(await files.save({ name: ' ', bytes: new Uint8Array([97]) }), undefined)
    assert.deepEqual(calls, [['pick', 0], ['pick', 7], ['save', 'closed.txt', 'YQ=='], ['save', 'download', 'YQ==']])
})

test('a live face that is not a JPEG is refused and leaves the picture alone', () => {
    const shown = []
    const media = windowsMedia({ snapshot: () => 'sound' }, (jpeg) => shown.push(jpeg))
    assert.equal(media.snapshot(), 'sound')
    assert.equal(media.showLive(Buffer.from('not a picture').toString('base64')), false)
    media.showStill()
    media.showStalled()
    assert.deepEqual(shown, [null, null])
})

test('each native module the entry point asks for exists in the Windows host', () => {
    const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
    const wanted = new Set(
        ['../index.windows.js', '../src/bridge.windows.ts', '../src/deviceSettings.windows.ts', '../src/toolReturn.windows.ts']
            .flatMap((path) => [...read(path).matchAll(/windowsModule(?:<[\s\S]*?>)?\('(\w+)'\)/g)].map((match) => match[1])),
    )
    const project = read('../windows/app/DroverHand/DroverHand.vcxproj')
    const sources = ['AppModule', 'DesktopModule', 'FileModules', 'MediaModule', 'NetworkModules']
    for (const name of sources) assert.ok(project.includes(`Include="${name}.cpp"`), name)
    const native = sources.map((name) => read(`../windows/app/DroverHand/${name}.cpp`)).join('\n')
    assert.ok(wanted.size >= 7, [...wanted].join())
    for (const name of wanted) assert.match(native, new RegExp(`REACT_MODULE\\(\\w+, L"${name}"\\)`))
})

test('each Windows source replaces a shared file with the same extension', () => {
    // Metro tries name.ts before name.windows.tsx, so a different extension silently loses.
    const folder = new URL('../src/', import.meta.url)
    for (const name of readdirSync(folder).filter((file) => /\.windows\.tsx?$/.test(file))) {
        const [stem, extension] = name.split('.windows')
        const other = extension === '.ts' ? '.tsx' : '.ts'
        assert.ok(!existsSync(new URL(stem + other, folder)), name)
    }
})
