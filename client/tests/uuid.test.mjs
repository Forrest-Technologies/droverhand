import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'
import ts from 'typescript'
import { newUuid } from '../src/uuid.ts'

const client = new URL('../', import.meta.url)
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

const guarded = new Set(['crypto', 'randomUUID', 'getRandomValues'])

/** Names used by the code itself, so comments do not count and `globalThis['crypto']` does. */
function usesCrypto(text, name) {
    let found = false
    const visit = (node) => {
        found ||= (ts.isIdentifier(node) || ts.isStringLiteralLike(node)) && guarded.has(node.text)
        if (!found) ts.forEachChild(node, visit)
    }
    visit(ts.createSourceFile(name, text, ts.ScriptTarget.Latest))
    return found
}

test('the crypto guard reads code, not comments', () => {
    for (const code of ["globalThis['crypto'].subtle", 'crypto?.randomUUID()', 'const { crypto: c } = globalThis']) {
        assert.equal(usesCrypto(code, 'a.ts'), true, code)
    }
    assert.equal(usesCrypto('// crypto.randomUUID is missing here\nconst id = newUuid()', 'a.ts'), false)
})

test('only uuid.ts uses crypto, which Android does not have', () => {
    const entries = readdirSync(client).filter((name) => /^index.*\.[jt]sx?$/.test(name))
    assert.ok(entries.includes('index.android.js'))
    const sources = readdirSync(new URL('src/', client), { recursive: true })
        .filter((name) => /\.[jt]sx?$/.test(name))
        .map((name) => `src/${name}`)
    const users = [...entries, ...sources].filter((name) => usesCrypto(readFileSync(new URL(name, client), 'utf8'), name))
    assert.deepEqual(users, ['src/uuid.ts'])
})
