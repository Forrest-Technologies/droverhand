import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'
import { newUuid } from '../src/uuid.ts'

const source = new URL('../src/', import.meta.url)
const version4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

function withCrypto(value, work) {
    const saved = Object.getOwnPropertyDescriptor(globalThis, 'crypto')
    Object.defineProperty(globalThis, 'crypto', { value, configurable: true })
    try {
        return work()
    } finally {
        if (saved) Object.defineProperty(globalThis, 'crypto', saved)
    }
}

test('ids are distinct version-4 ids on hosts without crypto or without randomUUID', () => {
    for (const host of [undefined, {}]) {
        const made = withCrypto(host, () => Array.from({ length: 500 }, newUuid))
        for (const id of made) assert.match(id, version4)
        assert.equal(new Set(made).size, made.length)
    }
})

test('the host generator is used when there is one', () => {
    const id = '11111111-1111-4111-8111-111111111111'
    assert.equal(withCrypto({ randomUUID: () => id }, newUuid), id)
})

test('only uuid.ts reads crypto, which Android does not have', () => {
    const readers = readdirSync(source, { recursive: true })
        .filter((name) => /\.tsx?$/.test(name) && name !== 'uuid.ts')
        .filter((name) => /\bcrypto\??\.|\bcrypto\?:|\brandomUUID\b|\bgetRandomValues\b/.test(readFileSync(new URL(name, source), 'utf8')))
    assert.deepEqual(readers, [])
})
