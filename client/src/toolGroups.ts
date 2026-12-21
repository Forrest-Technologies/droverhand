import { allowedGrants, type CrewTool, type GrantWord } from './botToolGrants.ts'

export const groupLabels = { off: 'Off', read: 'Read only', ask: 'Ask', allow: 'Allow' }
export type GroupChoice = keyof typeof groupLabels
export type ToolGroup = { id: string; name: string; tools: CrewTool[] }

export function toolGroups(items: CrewTool[]): ToolGroup[] {
    const groups = new Map<string, ToolGroup>()
    for (const tool of items) {
        // Older hosts and tools without a stable connection id keep individual controls.
        const id = tool.groupId ?? 'single:' + tool.toolId
        const name =
            id === 'builtin' ? 'Built in' : id === 'local' ? 'Your computers' : tool.connectionName || id
        const group = groups.get(id) ?? { id, name, tools: [] }
        group.tools.push(tool)
        groups.set(id, group)
    }
    const result = [...groups.values()]
    const names = new Set<string>()
    const repeated = new Set<string>()
    for (const group of result) {
        if (names.has(group.name)) repeated.add(group.name)
        names.add(group.name)
    }
    for (const group of result) {
        if (repeated.has(group.name) && group.tools[0].source === 'connection') {
            group.name = group.id + ' — ' + group.name
        }
    }
    return result
}

function target(tool: CrewTool, choice: GroupChoice): GrantWord {
    if (choice === 'off') return 'off'
    if (choice === 'read' && (tool.source !== 'builtin' || tool.sensitivity !== 'read')) return 'off'
    const allowed = allowedGrants(tool)
    if (choice !== 'ask' && allowed.includes('allow')) return 'allow'
    return allowed.includes('ask') ? 'ask' : 'off'
}

export function groupOptions(group: ToolGroup, includeSingleConnection = false) {
    const connected = group.tools[0]?.source === 'connection' && group.tools[0].groupId === group.id
    const available = group.tools.filter(tool => connected ? tool.state === 'available' : tool.state !== 'missing')
    if (available.length < (includeSingleConnection && connected ? 1 : 2)) return []
    const levels = new Set<string>()
    return (Object.keys(groupLabels) as GroupChoice[]).map((choice) => {
        const targets = available.map((tool) => ({ tool, grant: target(tool, choice) }))
        const level = targets.map(({ grant }) => grant).join(',')
        const disabled = levels.has(level)
        levels.add(level)
        const changes = targets.filter(({ tool, grant }) => grant !== tool.grant)
        return { choice, disabled, changes, active: !disabled && changes.length === 0 }
    })
}

export function changeSummary(changes: { grant: GrantWord }[]) {
    return (['allow', 'ask', 'off'] as const).flatMap((grant) => {
        const count = changes.filter((change) => change.grant === grant).length
        return count ? [groupLabels[grant] + ' ' + count] : []
    }).join(', ')
}
