import test from 'node:test'
import assert from 'node:assert/strict'
import { readCatalog, readConnectOffer } from '../src/toolCatalog.ts'

test('the catalog reader keeps public fields and drops a credential', () => {
    const [entry] = readCatalog([{
        id: 'learn-docs',
        name: 'Product documentation',
        purpose: 'Look up product documentation and how-to pages.',
        publisher: 'Microsoft',
        homepage: 'https://learn.microsoft.com',
        auth: 'none',
        credentialScope: 'space',
        knownTools: [{ name: 'docs', purpose: 'Search pages.' }],
        source: 'drover',
        connected: false,
        host: 'learn.microsoft.com',
        headerValue: 'secret',
        url: 'https://learn.microsoft.com/api/mcp',
    }])
    assert.equal(entry.id, 'learn-docs')
    assert.equal(entry.connected, false)
    assert.equal('headerValue' in entry, false)
    assert.equal('url' in entry, false)
})

test('a suggestion result becomes a connect card offer', () => {
    const offer = readConnectOffer('11111111-1111-4111-8111-111111111111', {
        entryId: 'learn-docs',
        name: 'Product documentation',
        purpose: 'Look up documentation.',
        publisher: 'Microsoft',
        host: 'learn.microsoft.com',
        auth: 'none',
        reason: 'Need the docs.',
    })
    assert.equal(offer?.entryId, 'learn-docs')
    assert.equal(offer?.host, 'learn.microsoft.com')
})

test('a repeat or a refused suggestion draws no card', () => {
    assert.equal(readConnectOffer('11111111-1111-4111-8111-111111111111', {
        message: 'A card was shown. The person decides.',
        entryId: 'learn-docs',
        repeat: true,
    }), undefined)
    assert.equal(readConnectOffer('11111111-1111-4111-8111-111111111111', {
        error: 'There is no such entry.',
    }), undefined)
})
