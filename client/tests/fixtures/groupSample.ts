import { handleBotToolGrant } from '../../src/botToolGrantHandlers'
import type { Params } from '../../src/client'

export type GroupSample = 'normal' | 'empty' | 'loading' | 'failure'

export function groupSample(mode: GroupSample) {
    const id = (index: number) => '33333333-3333-4333-8333-' + String(index).padStart(12, '0')
    const connection = {
        source: 'connection',
        connectionName: 'Observatory archive',
        connectionId: id(10),
    }
    const tool = (index: number, name: string, title: string, changes = {}) => ({
        toolId: id(index),
        name,
        title,
        grant: 'off',
        source: 'builtin',
        sensitivity: 'read',
        state: 'available',
        ceiling: 'allow',
        ...changes,
    })
    const rows = [
        tool(1, 'memory.list', 'Read notes'),
        tool(2, 'memory.write', 'Save notes', {
            sensitivity: 'write',
            ceiling: 'ask',
            ceilingBotName: 'Scout',
        }),
        tool(3, 'crew.add', 'Add a bot', { sensitivity: 'write', alwaysAsks: true }),
        tool(4, 'plan.read', 'Read the plan', { ceiling: 'off', ceilingBotName: 'Scout' }),
        tool(5, 'local.run', 'Run a command', { sensitivity: 'critical', alwaysAsks: true }),
        tool(6, 'local.write_file', 'Write a file', { sensitivity: 'write', ceiling: 'ask' }),
        tool(7, 'archive.search', 'Search the observatory archive for recent viewing conditions', {
            ...connection,
            description: 'Finds clear skies and cloud cover in archived sessions.',
        }),
        tool(8, 'archive.note', 'Add an observation', {
            ...connection,
            sensitivity: 'write',
            needsReview: true,
        }),
        tool(9, 'archive.old', 'Read retired logs', { ...connection, grant: 'ask', state: 'missing' }),
    ]
    let refuse = mode === 'failure'
    return (action: string, args: Params) =>
        handleBotToolGrant(
            {
                spaceId: id(11),
                async request(method, path, body) {
                    if (path !== '/api/spaces/' + id(11) + '/bots/' + args.bot + '/tools')
                        throw new Error('Wrong sample scope.')
                    if (method === 'GET') {
                        if (mode === 'loading') return new Promise(() => {})
                        return { status: 200, value: mode === 'empty' ? [] : rows }
                    }
                    if (method !== 'PUT') throw new Error('Expected a group change.')
                    if (refuse) {
                        refuse = false
                        return { status: 409, value: null }
                    }
                    const { grants } = body as { grants: { toolId: string; grant: string }[] }
                    const saved = grants.map(({ toolId, grant }) => {
                        const row = rows.find((tool) => tool.toolId === toolId)
                        if (!row || row.state === 'missing' || row.grant === grant)
                            throw new Error('Unexpected tool.')
                        row.grant = grant
                        return row
                    })
                    return { status: 200, value: saved }
                },
            },
            action,
            args,
        )
}
