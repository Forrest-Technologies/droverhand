// Sample data for the find benchmark. A long conversation as the server sends it, the same on every run.
const drawn = 2000
const words = ('water map slope stream camp morning weather signal bridge meadow report season crossing shelter ' +
    'marker valley supply forest quiet distance summit snow grade route detail note early late open closed').split(' ')

/** What each query looks for, and how many places the conversation draws it. */
export const findQueries = [
    { name: 'Rare word', text: 'saltbush', matches: 3 },
    { name: 'Common word', text: 'trail', matches: 2001 },
    { name: 'Word in closed tools only', text: 'lantern', matches: 4 },
    { name: 'Two words', text: 'north ridge', matches: 40 },
]

export const sampleId = (kind, number) =>
    '00000000-0000-4000-8' + String(kind).padStart(3, '0') + '-' + number.toString(16).padStart(12, '0')

export function findConversation() {
    const random = numbers(359)
    const thread = {
        id: sampleId(1, 1), botId: sampleId(2, 1), isMain: true, title: 'Sample data for the find benchmark',
        lastActivityAt: '2026-12-01T12:00:00Z',
    }
    const user = sampleId(3, 1)
    const rows = []
    for (let index = 0; index < drawn; index++) {
        const turn = index >> 1
        const row = {
            id: sampleId(4, index), threadId: thread.id, runId: sampleId(5, turn), position: rows.length + 1,
            createdAt: new Date(Date.UTC(2026, 10, 1) + index * 60_000).toISOString(),
        }
        if (index % 2 === 0) {
            rows.push({ ...row, role: 'user', authorUserId: user, parts: [text('How is the trail near ' + phrase(random, 12) + '?')] })
            continue
        }
        const answer = { ...row, role: 'assistant', runPrincipalUserId: user }
        const calls = turn % 10 === 4 ? tools(turn) : turn % 50 === 2 ? [delegation(turn)] : []
        const only = turn % 10 === 4
        rows.push({ ...answer, parts: [...only ? [] : [text(reply(turn, random))], ...calls.map(({ call }) => call)] })
        if (calls.length) rows.push({
            ...row, id: sampleId(6, turn), role: 'tool', position: rows.length + 1, parts: calls.map(({ result }) => result),
        })
    }
    return { thread, user, rows }
}

const text = value => ({ kind: 'text', text: value })

function reply(turn, random) {
    const goal = 400 + Math.floor(random() * 1500)
    const parts = ['## Notes for part ' + (turn + 1), sentence(turn, random)]
    parts.push(['first', 'second', 'third'].map(place => '- The **' + place + '** `' + phrase(random, 1) + '` ' + phrase(random, 5)).join('\n'))
    if (turn % 10 === 1) parts.push('```\n' + [1, 2, 3].map(line => 'step(' + line + ', "' + phrase(random, 6) + '")').join('\n') + '\n```')
    if (turn % 50 === 5) parts.push('| Place | Grade |\n| --- | --- |\n| ' + phrase(random, 2) + ' | ' + phrase(random, 1) + ' |')
    let length = parts.join('\n\n').length
    while (length < goal) {
        parts.push(phrase(random, Math.min(24, Math.ceil((goal - length) / 8))) + '.')
        length += parts.at(-1).length + 2
    }
    return parts.join('\n\n')
}

// The seeded words stand at fixed turns, so every count is known.
function sentence(turn, random) {
    const seeds = ['The trail is open.']
    if (turn % 9 === 0) seeds.push('Another trail joins it.')
    if ([7, 503, 991].includes(turn)) seeds.push('Look for saltbush there.')
    if (turn % 25 === 3) seeds.push('Follow the north\nridge.')
    return seeds.join(' ') + ' Then ' + phrase(random, 10) + '.'
}

function tools(turn) {
    const named = [104, 304, 504, 704].includes(turn)
    return [0, 1].map(place => {
        const id = sampleId(7, turn * 2 + place)
        const call = named && place
            ? { toolName: 'skill_load', arguments: JSON.stringify({ name: 'lantern-log' }) }
            : { toolName: 'map_lookup', arguments: JSON.stringify({ place: 'sample ' + turn }) }
        return {
            call: { kind: 'tool_call', toolCallId: id, ...call },
            result: { kind: 'tool_result', toolCallId: id, isError: false, result: 'Sample output ' + turn },
        }
    })
}

function delegation(turn) {
    const id = sampleId(7, turn * 2)
    return {
        call: { kind: 'tool_call', toolCallId: id, toolName: 'delegate',
            arguments: JSON.stringify({ bot_id: sampleId(2, 2), task: 'Check the sample map for part ' + turn }) },
        result: { kind: 'tool_result', toolCallId: id, isError: false,
            result: JSON.stringify('The sample map is up to date.') },
    }
}

const phrase = (random, count) => Array.from({ length: count }, () => words[Math.floor(random() * words.length)]).join(' ')

function numbers(seed) {
    return () => {
        seed = Math.imul(seed ^ seed >>> 15, seed | 1)
        seed ^= seed + Math.imul(seed ^ seed >>> 7, seed | 61)
        return ((seed ^ seed >>> 14) >>> 0) / 4294967296
    }
}
