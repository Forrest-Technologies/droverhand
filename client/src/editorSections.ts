// The short summaries come from the draft. Keep field names searchable even when a
// summary contains a model id or a person's own words instead of the field label.
export const sections = {
    profile: ['Profile', 'bot identity name handle purpose description'],
    instructions: ['Instructions', 'reply style writing ignore shared space'],
    look: ['Look', 'generate picture image character symbol portrait expressions family color colour tilt eyes beacon fox sprout orbit randomize'],
    voice: ['Voice', 'speak read aloud calls live speech dictation space defaults'],
    avatar: ['Live avatar', 'face video calls simli talking still'],
    model: ['Model', 'connection identifier provider reasoning effort built-in web search structured output screen reader chat image reader vision space default'],
    fallbacks: ['Fallback models', 'backup model chain order inherit space list'],
    limits: ['Response limits', 'temperature maximum output tokens length model defaults'],
    behavior: ['Memory and initiative', "personal notes characters in one person's limits remember learn from across conversations memory service search by meaning passages knowledge pages requests other bots suggest rules skill reviews minutes of quiet messages before a review behavior"],
    compaction: ['Compaction', 'conversation memory context summarization summarize sliding window drops oldest messages start at this many threshold percent tokens always keep the recent newest available of'],
    runs: ['Run limits', 'model calls steps tokens handoffs delegations judged rule checks space cap'],
    approvals: ['Approvals', 'ask writes risky actions follow space policy'],
    tools: ['Tool permissions', 'grants access'],
    skills: ['Skills', 'how-to steps procedure'],
    rules: ['Rules', 'inherited checks enable disable locked trial try sentence conditions block redact'],
    routines: ['Routines', 'schedule automation trigger pause daily review weekdays cron time zone run once'],
    sandbox: ['Sandbox', 'policy private team sharing chosen bots network allowed hosts allowlist internet idle timeout minutes desktop screen access'],
    team: ['Team and availability', 'build limits children bots it may levels depth beneath reports to parent pause resume duplicate copy export file remove delete'],
} as const

export type Section = keyof typeof sections
export type Summaries = Record<Section, string>

export function findSections(query: string, summaries: Summaries) {
    const words = query.trim().toLowerCase().split(/\s+/)
    return (Object.keys(sections) as Section[]).filter((key) => {
        const text = [...sections[key], summaries[key]].join(' ').toLowerCase()
        return words.every((word) => text.includes(word))
    })
}

// Each setting stays one selection away. Search ignores group boundaries.
export const groups = [
    ['Conversation', ['instructions', 'model', 'behavior']],
    ['Calls and speech', ['voice', 'avatar']],
    ['Work and access', ['tools', 'skills', 'sandbox', 'approvals', 'team']],
    ['Automation', ['rules', 'routines']],
    ['Advanced', ['fallbacks', 'limits', 'runs', 'compaction']],
] as const satisfies readonly [string, readonly Section[]][]
