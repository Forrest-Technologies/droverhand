import { lists } from './initiativeDraft.ts'
import type { BotPlanList } from './botInitiative.ts'

type Field = { label: string; value: string }

function words(key: string) {
    const text = key.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ')
    return text.charAt(0).toUpperCase() + text.slice(1)
}

function yearOne(value: unknown) {
    return typeof value === 'string' && /^0001-\d{2}-\d{2}(?:T|$)/.test(value)
}

function fields(value: unknown, label = ''): Field[] {
    if (value !== null && typeof value === 'object') {
        const array = Array.isArray(value)
        const entries = Object.entries(value)
        if (!entries.length) return label ? [{ label, value: array ? 'Empty list' : 'Empty object' }] : []
        return entries.flatMap(([key, item]) => {
            if (key === 'due' && yearOne(item)) return []
            const name = array ? 'Item ' + (Number(key) + 1) : words(key) || 'Unnamed field'
            return fields(item, label ? label + ' / ' + name : name)
        })
    }
    return [{ label, value: value === null ? 'None' : value === '' ? 'Empty text' : String(value) }]
}

export function approvalFields(raw: string, tool?: string): Field[] | null {
    try {
        const data: unknown = JSON.parse(raw)
        if (tool !== 'plan.update' || !data || typeof data !== 'object' || Array.isArray(data))
            return fields(data)
        const { operation, list, text, due, entry_id, ...other } = data as Record<string, unknown>
        if (typeof list !== 'string' || !Object.hasOwn(lists, list) ||
            (operation !== 'add' && operation !== 'change' && operation !== 'remove'))
            return fields(data)
        const action = { add: 'Add to ', change: 'Update an entry in ', remove: 'Remove an entry from ' }[operation]
        const result = [{ label: '', value: action + lists[list as BotPlanList] }]
        if (text !== undefined) result.push(...fields(text, operation === 'remove' ? 'Supplied text' : 'Proposed text'))
        if (due !== undefined && !yearOne(due))
            result.push(...fields(due === '' ? 'Clear the due date' : due, 'Due date'))
        if (entry_id !== undefined && (operation === 'remove' || !text))
            result.push(...fields(entry_id, 'Entry ID'))
        return [...result, ...fields(other)]
    } catch {
        // A preview can be plain text or truncated. Keep the server's exact wording.
        return null
    }
}
