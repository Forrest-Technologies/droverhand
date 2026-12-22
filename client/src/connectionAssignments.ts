import { grantOf, GrantProblem, grantProblem, toolIdOf, type CrewTool, type GrantWord } from './botToolGrants.ts'
import type { CatalogTool } from './toolConnections.ts'
import { groupOptions, type ToolGroup } from './toolGroups.ts'

export type Changes = Record<string, GrantWord>
export type Assignment = { group: ToolGroup; changes: Changes }

// An empty or older listing is not evidence that a bot has no access.
export function connectionGroup(connection: string, catalog: CatalogTool[], rows: CrewTool[]): ToolGroup {
    const tools = rows.filter(t => t.source === 'connection' && t.groupId === connection)
    const expected = new Map(catalog.map(t => [t.id, t]))
    if (!tools.length || tools.length !== catalog.length || expected.size !== catalog.length) throw stale()
    for (const tool of tools) {
        const item = expected.get(tool.toolId)
        if (!item?.definitionHash || item.state !== tool.state || item.definitionHash !== tool.definitionHash) throw stale()
        expected.delete(tool.toolId)
    }
    return { id: connection, name: tools[0].connectionName ?? connection, tools }
}

function stale() {
    return new GrantProblem('Tools changed. Reopen the connection to check its saved tools.')
}

export function accessSummary(tools: CrewTool[], changes: Changes = {}) {
    const listed = tools.filter(t => t.state === 'available')
    const grants = new Set(listed.map(t => changes[t.toolId] ?? t.grant))
    if (!listed.length) return 'Unavailable'
    if (grants.size > 1) return 'Custom'
    if (grants.has('allow')) return 'Allow'
    return grants.has('ask') ? 'Ask' : 'Off'
}

export function connectionOptions({ group, changes }: Assignment) {
    const count = Object.keys(changes).length
    return groupOptions(group, true).filter(option => option.choice !== 'read').map(option => {
        const next: Changes = {}
        for (const { tool, grant } of option.changes) next[tool.toolId] = grant
        const active = !option.disabled && option.changes.length === count &&
            option.changes.every(({ tool, grant }) => changes[tool.toolId] === grant)
        return { choice: option.choice, disabled: option.disabled, active, changes: next }
    })
}

export function wholeConnection(tools: CrewTool[], grant: 'ask' | 'off'): Changes {
    const changes: Changes = {}
    for (const tool of tools) {
        if (tool.state !== 'available' || grant === tool.grant || grantProblem(tool, grant)) continue
        changes[tool.toolId] = grant
    }
    return changes
}

// Rebuild the requested subset against the fresh, exact connection snapshot before the batch PUT.
export function connectionChanges(group: ToolGroup, value: unknown) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw stale()
    const byId = new Map(group.tools.map(t => [t.toolId, t]))
    if (byId.size !== group.tools.length) throw stale()
    return Object.entries(value).map(([id, choice]) => {
        const tool = byId.get(id)
        const grant = grantOf({ grant: choice })
        if (!tool || tool.source !== 'connection' || tool.groupId !== group.id ||
            tool.state !== 'available' || grant === tool.grant || grantProblem(tool, grant)) throw stale()
        return { toolId: toolIdOf(tool), grant }
    })
}
