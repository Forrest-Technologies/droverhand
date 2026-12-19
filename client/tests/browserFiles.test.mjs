import test from 'node:test'
import assert from 'node:assert/strict'
import { createBrowserFileOperations } from '../src/browserFiles.ts'

function fileOf(name, bytes, type = 'text/plain') {
    return {
        name,
        size: bytes.byteLength,
        type,
        slice(start, end) {
            return { arrayBuffer: async () => bytes.slice(start, end).buffer }
        },
    }
}

function withPage(document, run) {
    const previous = globalThis.document
    globalThis.document = document
    return Promise.resolve()
        .then(run)
        .finally(() => {
            if (previous === undefined) delete globalThis.document
            else globalThis.document = previous
        })
}

function pageWithPicker(choose) {
    const input = {
        type: '',
        accept: '',
        hidden: false,
        files: undefined,
        onchange: null,
        oncancel: null,
        click() {
            choose(input)
        },
        remove() {
            input.removed = true
        },
        removed: false,
    }
    return {
        input,
        document: {
            createElement(tag) {
                assert.equal(tag, 'input')
                return input
            },
            body: {
                appendChild(node) {
                    assert.equal(node, input)
                },
            },
        },
    }
}

test('the page file picker returns a chosen file and treats cancel as no file', async () => {
    const bytes = new Uint8Array([1, 2, 3, 4])
    const chosen = pageWithPicker((input) => {
        input.files = [fileOf('notes.txt', bytes)]
        input.onchange()
    })
    await withPage(chosen.document, async () => {
        const files = createBrowserFileOperations()
        const picked = await files.pick({ purpose: 'attachment' })
        assert.equal(picked.name, 'notes.txt')
        assert.equal(chosen.input.accept, '*/*')
        assert.equal(chosen.input.removed, true)
        const chunks = []
        for await (const chunk of picked.read(new AbortController().signal)) chunks.push(...chunk)
        assert.deepEqual(chunks, [1, 2, 3, 4])
        picked.release()
    })

    const cancelled = pageWithPicker((input) => {
        input.oncancel()
    })
    await withPage(cancelled.document, async () => {
        const files = createBrowserFileOperations()
        assert.equal(await files.pick({ purpose: 'attachment' }), null)
        assert.equal(cancelled.input.removed, true)
    })
})

test('the page file picker asks for a picture and fails closed without a document', async () => {
    const portrait = pageWithPicker((input) => {
        input.files = [fileOf('face.png', new Uint8Array([9]), 'image/png')]
        input.onchange()
    })
    await withPage(portrait.document, async () => {
        const picked = await createBrowserFileOperations().pick({ purpose: 'portrait' })
        assert.equal(picked.name, 'face.png')
        assert.equal(portrait.input.accept, 'image/png,image/jpeg,image/webp')
    })

    await withPage(undefined, async () => {
        await assert.rejects(() => createBrowserFileOperations().pick({ purpose: 'attachment' }), /unavailable/)
        await assert.rejects(
            () => createBrowserFileOperations().save({ name: 'notes.txt', contentType: 'text/plain', bytes: new Uint8Array([1]) }),
            /cannot keep/,
        )
    })
})

test('the page save uses a download link and a safe file name', async () => {
    const clicks = []
    const revoked = []
    const link = {
        href: '',
        download: '',
        rel: '',
        hidden: false,
        click() {
            clicks.push({ href: link.href, download: link.download, rel: link.rel })
        },
        remove() {
            link.removed = true
        },
        removed: false,
    }
    const document = {
        createElement(tag) {
            assert.equal(tag, 'a')
            return link
        },
        body: {
            appendChild(node) {
                assert.equal(node, link)
            },
        },
    }
    const previousUrl = globalThis.URL
    const previousTimeout = globalThis.setTimeout
    globalThis.URL = {
        createObjectURL() {
            return 'blob:sample-1844'
        },
        revokeObjectURL(url) {
            revoked.push(url)
        },
    }
    globalThis.setTimeout = (fn) => {
        fn()
        return { unref() {} }
    }
    try {
        await withPage(document, async () => {
            await createBrowserFileOperations().save({
                name: '../secret.txt',
                contentType: 'text/plain',
                bytes: new Uint8Array([7, 8]),
            })
        })
        assert.deepEqual(clicks, [{ href: 'blob:sample-1844', download: 'download', rel: 'noopener' }])
        assert.equal(link.removed, true)
        assert.deepEqual(revoked, ['blob:sample-1844'])
    } finally {
        globalThis.URL = previousUrl
        globalThis.setTimeout = previousTimeout
    }
})
