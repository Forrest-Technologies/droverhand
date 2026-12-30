import { type BotDefinition, type BotVoice, previewDefinition } from './botDefinition.ts'
import { type ModelContext, keepWhatModelSupports, knownCapabilities, projectModel } from './botModel.ts'
import { choiceOf, nextAvatar, sameSlots, slotsOf } from './botVoice.ts'
import type { Tuning } from './ModelEditor'
import type { FaceDraft } from './VoiceEditor'

export function callEdits(saved: BotDefinition, voice: BotVoice, face?: FaceDraft) {
    const edits: { voice?: BotVoice; simliFaceId?: string; talkingAvatarId?: string } = {}
    let voiceProblem, faceProblem
    if (!sameSlots(slotsOf(saved), voice)) {
        try {
            edits.voice = { speak: choiceOf(voice.speak, 'speak'), live: choiceOf(voice.live, 'live') }
        } catch (error) {
            voiceProblem = (error as Error).message
        }
    }
    if (!face) return { edits, voiceProblem, faceProblem }
    try {
        const next = nextAvatar(
            { provider: face.provider, simliFaceId: face.id, talkingAvatarId: face.id },
            saved,
        )
        if (next.simliFaceId !== saved.simliFaceId) edits.simliFaceId = next.simliFaceId ?? ''
        if (next.talkingAvatarId !== saved.talkingAvatarId)
            edits.talkingAvatarId = next.talkingAvatarId ?? ''
    } catch (error) {
        faceProblem = (error as Error).message
    }
    return { edits, voiceProblem, faceProblem }
}

export function tuneModel(
    saved: BotDefinition,
    connection: string,
    model: string,
    tuning: Tuning,
    context: ModelContext,
    desktop = saved.sandboxSettings.desktop,
) {
    const { screenReader, ...settings } = tuning
    const draft = previewDefinition(saved, {
        modelConnectionId: connection,
        model,
        modelSettings: settings,
        sandboxSettings: screenReader === undefined ? { desktop } : { desktop, screenReader },
    })
    const switching = connection !== saved.modelConnectionId || model.trim() !== saved.model
    const before = draft.modelSettings
    if (switching)
        draft.modelSettings = keepWhatModelSupports(before, knownCapabilities(context.catalog, draft.model))
    const { reasoningEffort, webSearch, structuredOutput } = draft.modelSettings
    const edits: Tuning = {}
    if (tuning.imageReader !== undefined &&
        JSON.stringify(tuning.imageReader) !== JSON.stringify(saved.modelSettings.imageReader ?? null))
        edits.imageReader = tuning.imageReader
    if (reasoningEffort !== saved.modelSettings.reasoningEffort) edits.reasoningEffort = reasoningEffort
    if (webSearch !== saved.modelSettings.webSearch) edits.webSearch = webSearch
    if (structuredOutput !== saved.modelSettings.structuredOutput) edits.structuredOutput = structuredOutput
    if (
        screenReader !== undefined &&
        JSON.stringify(screenReader) !== JSON.stringify(saved.sandboxSettings.screenReader)
    )
        edits.screenReader = screenReader
    const reset =
        before.reasoningEffort !== reasoningEffort ||
        before.webSearch !== webSearch ||
        before.structuredOutput !== structuredOutput
    return { edits, reset, projection: projectModel(draft, context) }
}
