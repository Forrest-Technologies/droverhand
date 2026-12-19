// The short summaries come from the draft. Keep field names searchable even when a
// summary contains a model id or a person's own words instead of the field label.
export const sections = {
    profile: ['Profile', 'bot identity name handle purpose description'],
    instructions: ['Instructions', 'reply style writing ignore shared space'],
    look: ['Look', 'picture character symbol portrait expressions'],
    voice: ['Voice', 'speak read aloud calls live speech dictation space defaults'],
    avatar: ['Live avatar', 'face video calls simli talking still'],
    model: ['Model', 'connection identifier provider reasoning effort built-in web search structured output screen reader vision space default'],
    limits: ['Response limits', 'temperature maximum output tokens length model defaults'],
    behavior: ['Memory and initiative', 'personal notes requests other bots suggest rules behavior'],
    approvals: ['Approvals', 'ask writes risky actions follow space policy'],
    tools: ['Tool permissions', 'grants access'],
    rules: ['Rules', 'inherited checks enable disable locked trial try sentence conditions block redact'],
    routines: ['Routines', 'schedule automation trigger pause daily review weekdays cron time zone run once'],
    sandbox: ['Sandbox', 'policy private team sharing chosen bots network allowed hosts allowlist internet idle timeout minutes desktop screen access'],
    team: ['Team and availability', 'reports to parent pause resume duplicate copy remove delete'],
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
