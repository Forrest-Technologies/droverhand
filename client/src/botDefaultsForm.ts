import type { BotDefaults, BotDefaultsEdits, BotDefaultsVoice } from './botDefaults.ts'
import { delegationsLabel, stepsLabel, tokensLabel } from './botLimits.ts'

export const limits = [
    ['maxSteps', stepsLabel],
    ['maxTokens', tokensLabel],
    ['maxDelegations', delegationsLabel],
] as const

export const voiceSlots = [
    ['speak', 'Read aloud'],
    ['live', 'Live calls'],
] as const

export function defaultsForm(saved: BotDefaults) {
    return {
        ...saved,
        voice: saved.voice ?? { speak: null, live: null },
        maxSteps: String(saved.maxSteps ?? ''),
        maxTokens: String(saved.maxTokens ?? ''),
        maxDelegations: String(saved.maxDelegations ?? ''),
    }
}

export type DefaultsForm = ReturnType<typeof defaultsForm>

// Keep the controls' previous choices while switching policies, but show the actual effect
// of saving without a sandbox. The server always turns both capabilities off in that case.
export function effectiveForm(form: DefaultsForm): DefaultsForm {
    return form.sandboxPolicy === 'none'
        ? { ...form, sandboxNetwork: 'off', sandboxDesktop: false }
        : form
}

export function changedDefaults(saved: BotDefaults, form: DefaultsForm): BotDefaultsEdits {
    const edits: BotDefaultsEdits = {}
    const sandbox = saved.sandboxPolicy === 'none' && form.sandboxPolicy === 'none' ? saved : effectiveForm(form)
    if (form.modelConnectionId !== saved.modelConnectionId) edits.modelConnectionId = form.modelConnectionId
    if ((form.model?.trim() || null) !== (saved.model?.trim() || null)) edits.model = form.model
    if (form.sandboxPolicy !== saved.sandboxPolicy) edits.sandboxPolicy = form.sandboxPolicy
    if (sandbox.sandboxNetwork !== saved.sandboxNetwork) edits.sandboxNetwork = sandbox.sandboxNetwork
    if (sandbox.sandboxDesktop !== saved.sandboxDesktop) edits.sandboxDesktop = sandbox.sandboxDesktop
    for (const key of [
        'memoryEnabled', 'memoryChangeable', 'sandboxChangeable', 'limitsChangeable',
    ] as const) {
        if (form[key] !== saved[key]) edits[key] = form[key]
    }
    for (const [key] of limits) {
        const text = form[key].trim()
        const normalized = /^\d+$/.test(text) ? String(Number(text)) : text
        if (normalized !== String(saved[key] ?? '')) edits[key] = text
    }
    const voice: Partial<BotDefaultsVoice> = {}
    for (const [key] of voiceSlots) {
        const before = saved.voice?.[key]
        const after = form.voice[key]
        if (before?.connectionId !== after?.connectionId || before?.model !== after?.model ||
            (before?.voice?.trim() || null) !== (after?.voice?.trim() || null)) {
            voice[key] = after
        }
    }
    if (Object.keys(voice).length) edits.voice = voice
    return edits
}

export function editedFields(edits: BotDefaultsEdits) {
    return Object.keys(edits).flatMap(name => name === 'voice'
        ? Object.keys(edits.voice ?? {}).map(slot => 'voice.' + slot)
        : [name])
}
