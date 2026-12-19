export type ModelInfo = {
    model: string
    displayName: string
    state: string
    lastSeenAt: string
    privacyMode?: string
    operatorSet?: string[]
    capabilities: { contextSize?: number; maxOutputSize?: number; reasoningEfforts: string[] } & Partial<
        Record<Capability, boolean>
    >
}
export type ToolSource = {
    id: string
    name: string
    status: string
    trust: string
    protocolMode: string
    signInScope: string
    lastListedAt?: string
}
export type ConnectedTool = {
    id: string
    name: string
    title?: string
    state: string
    description: string
    sensitivity: string
    needsReview: boolean
}
const features = {
    streaming: 'Streaming',
    toolCalling: 'Tool calls',
    structuredOutput: 'Structured output',
    reasoning: 'Reasoning',
    vision: 'Images',
    pdfInput: 'PDF files',
    webSearch: 'Web search',
    imageGeneration: 'Image generation',
    speechToText: 'Transcription',
    textToSpeech: 'Speech',
    realtimeVoice: 'Live voice',
}
type Capability = keyof typeof features
export function supported(model: ModelInfo) {
    return (Object.keys(features) as Capability[])
        .filter((k) => model.capabilities[k] === true)
        .map((k) => features[k])
}
export function filterCatalog(items: ModelInfo[], query: string) {
    const term = query.trim().toLowerCase()
    return !term
        ? items
        : items.filter((m) =>
              [m.model, m.displayName, ...supported(m)].some((v) => v?.toLowerCase().includes(term)),
          )
}
