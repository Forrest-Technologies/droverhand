import {
    initiativeBodyOf,
    initiativeChangesOf,
    type BotInitiative,
    type BotPlanEntry,
    type BotPlanList,
    type InitiativeBody,
    type PlanEdit,
} from './botInitiative.ts'

export const lists: Record<BotPlanList, string> = {
    goals: 'Goals',
    upcoming: 'Upcoming',
    loops: 'Open loops',
    ideas: 'Ideas',
}

export type SettingsDraft = Omit<InitiativeBody, 'dailyBudget' | 'mutedTopics'> & {
    unit: 'cost' | 'tokens' | 'none'
    amount: string
    topics: string
}

export function settingsDraft(saved: BotInitiative): SettingsDraft {
    const {
        dailyBudget: { cost, tokens },
        mutedTopics,
        ...fields
    } = initiativeBodyOf(saved, {})
    return {
        ...fields,
        unit: cost !== null ? 'cost' : tokens !== null ? 'tokens' : 'none',
        amount: String(cost ?? tokens ?? ''),
        topics: mutedTopics.join('\n'),
    }
}

export function settingsBody(draft: SettingsDraft): InitiativeBody {
    const { unit, amount, topics, ...fields } = draft
    if (!fields.sources.length) throw new Error('Choose at least one source.')
    if (!fields.quietHours.timeZone.trim()) throw new Error('Enter a time zone.')
    const value = Number(amount)
    if (
        unit !== 'none' &&
        (!/^\d*\.?\d+$/.test(amount.trim()) ||
            !Number.isFinite(value) ||
            value <= 0 ||
            (unit === 'tokens' && !Number.isSafeInteger(value)))
    ) {
        throw new Error(
            unit === 'tokens' ? 'Enter a positive whole number of tokens.' : 'Enter a positive cost.',
        )
    }
    const body = {
        ...fields,
        quietHours: { ...fields.quietHours, timeZone: fields.quietHours.timeZone.trim() },
        mutedTopics: topics
            .split('\n')
            .map(topic => topic.trim())
            .filter(Boolean),
        dailyBudget: { cost: unit === 'cost' ? value : null, tokens: unit === 'tokens' ? value : null },
    }
    initiativeChangesOf({ changes: body })
    return body
}

export type EntryDraft = { list: BotPlanList; text: string; due: string }

function localMinute(date: Date) {
    const two = (value: number) => String(value).padStart(2, '0')
    return (
        date.getFullYear() +
        '-' +
        two(date.getMonth() + 1) +
        '-' +
        two(date.getDate()) +
        ' ' +
        two(date.getHours()) +
        ':' +
        two(date.getMinutes())
    )
}

export function entryDraft(item?: BotPlanEntry): EntryDraft {
    return {
        list: item?.list ?? 'goals',
        text: item?.text ?? '',
        due: item?.due ? localMinute(new Date(item.due)) : '',
    }
}

export function entryBody(draft: EntryDraft, saved?: BotPlanEntry): PlanEdit {
    const { list, text, due } = draft
    if (!text.trim()) throw new Error('Write the plan entry first.')
    const edit: PlanEdit = { list, text: text.trim() }
    // Leave untouched instants alone, including seconds and repeated local hours.
    if (due === entryDraft(saved).due) return edit
    if (!due.trim()) return saved ? { ...edit, due: null } : edit
    const date = new Date(due.replace(' ', 'T'))
    if (!/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(due) || localMinute(date) !== due) {
        throw new Error('Enter a valid local date and time as YYYY-MM-DD HH:MM.')
    }
    return { ...edit, due: date.toISOString() }
}
