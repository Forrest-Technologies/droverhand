import test from 'node:test'
import assert from 'node:assert/strict'
import { handleStarterTemplates } from '../src/starterTemplateHandlers.ts'
import { readStarterListing, readStarterPreview } from '../src/starterTemplates.ts'

const space = '99999999-9999-4999-8999-999999999999'

test('listing keeps the four starters and preview creates nothing', async () => {
    const calls = []
    const http = {
        spaceId: space,
        request: async (method, path) => {
            calls.push(`${method} ${path}`)
            if (path.endsWith('/bot-templates')) {
                return {
                    status: 200,
                    value: [
                        { id: 'morning-brief', name: 'Morning brief', purpose: 'Prepare a short morning brief.' },
                        { id: 'inbox-helper', name: 'Inbox helper', purpose: 'Watch an inbox after a person connects one.' },
                        { id: 'research', name: 'Research', purpose: 'Gather sources.' },
                        { id: 'coding', name: 'Coding', purpose: 'Help with code.' },
                    ],
                }
            }
            return {
                status: 200,
                value: {
                    id: 'inbox-helper',
                    name: 'Inbox helper',
                    purpose: 'Watch an inbox after a person connects one.',
                    instructions: 'Ask the person to connect a mailbox. Do not ask for a URL.',
                    skill: { name: 'inbox-helper', description: 'Watch an inbox.', steps: 'Ask to connect.' },
                    routine: { cron: '0 9 * * 1-5', timeZone: 'UTC', prompt: 'Check the inbox.', threadMode: 'new_thread', enabled: false },
                },
            }
        },
    }
    const listed = await handleStarterTemplates(http, 'botTemplates')
    assert.equal(listed.length, 4)
    const preview = await handleStarterTemplates(http, 'botTemplate', { template: 'inbox-helper' })
    assert.match(preview.instructions, /URL/)
    assert.equal(preview.routine.enabled, false)
    assert.deepEqual(calls, [
        `GET /api/spaces/${space}/bot-templates`,
        `GET /api/spaces/${space}/bot-templates/inbox-helper`,
    ])
})

test('creating from a template posts the chosen model and does not send a server address', async () => {
    const calls = []
    const http = {
        spaceId: space,
        request: async (method, path, body) => {
            calls.push({ method, path, body })
            return { status: 201, value: { bot: { id: 'bot' }, scheduleEnabled: false } }
        },
    }
    await handleStarterTemplates(http, 'createBotFromTemplate', {
        template: 'inbox-helper',
        name: 'Mail',
        connection: '11111111-1111-4111-8111-111111111111',
        model: 'test-model',
        timeZone: 'UTC',
        key: '22222222-2222-4222-8222-222222222222',
    })
    assert.equal(calls.length, 1)
    assert.equal(calls[0].method, 'POST')
    assert.equal(calls[0].path, `/api/spaces/${space}/bot-templates/inbox-helper`)
    assert.equal(calls[0].body.name, 'Mail')
    assert.equal(calls[0].body.modelConnectionId, '11111111-1111-4111-8111-111111111111')
    assert.equal('url' in calls[0].body, false)
})

test('readers refuse a listing that is not the four starters', () => {
    assert.throws(() => readStarterListing({}))
    assert.throws(() => readStarterPreview({ id: 'inbox-helper' }))
})
