import test from 'node:test'
import assert from 'node:assert/strict'
import { proposedConnection, readProposal } from '../src/proposal.ts'

test('a proposal keeps the host and the address the person will see', () => {
    const proposal = readProposal({
        url: 'https://tools.example.test/mcp',
        name: 'Docs',
        purpose: 'Look up pages.',
    })
    assert.equal(proposal?.host, 'tools.example.test')
    assert.equal(proposal?.url, 'https://tools.example.test/mcp')
    assert.equal(proposal?.local, false)
})

test('a completed proposal names the connection and no server tool text', () => {
    assert.equal(proposedConnection({
        message: 'Connected. A person decides which of its tools you may use.',
        connectionId: '11111111-1111-4111-8111-111111111111',
    }), '11111111-1111-4111-8111-111111111111')
    assert.equal(proposedConnection({ error: 'The person declined this call.' }), undefined)
})
