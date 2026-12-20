// Scoped transport handlers for bot picture generation options, transient option generation,
// and choosing one generated option into the existing staged portrait save flow.

import { AttachmentScopeChanged, sameScope, type AttachmentScope } from './attachmentBounds.ts'
import type { AttachmentFetchResponse, AttachmentGateway } from './attachmentHandlers.ts'
import { ApiError, isAbort } from './http.ts'
import {
    ensurePictureScope,
    openPictureScope,
    refusePicture,
    sendPicture,
    spacePicturePath,
    type PictureBytes,
} from './picture.ts'
import {
    BotPictureOptionsProblem,
    botIdOf,
    generateBotPictureBody,
    generateResponseByteLimit,
    maxOfferResponseBytes,
    optionIdOf,
    perOptionByteLimit,
    readBotPictureOffer,
    readGeneratedBotPictures,
    type BotPictureOffer,
    type DecodedGeneratedOption,
    type GeneratedBotPictureBatch,
} from './botPictureOptions.ts'

// The migration register reads these names from the literal list, so none of them is spread in.
export const botPictureOptionsActions = [
    'botPictureOptions',
    'generateBotPictures',
    'chooseGeneratedPortrait',
] as const

export type PortraitStager = {
    stage(scope: AttachmentScope, botId: string, picture: PictureBytes): { uri: string }
    clearBot(botId: string): void
}

type HeldOffer = {
    scope: AttachmentScope
    offer: BotPictureOffer
}

type HeldBatch = {
    scope: AttachmentScope
    botId: string
    options: Map<string, DecodedGeneratedOption>
}

const maxHeldOffers = 8
const maxHeldBatches = 4
const sessionChanged = 'The session changed. Try again.'
const timedOutMessage = 'The request ran out of time.'
const oversizeMessage = 'The generated pictures are larger than this client accepts.'
const adminOnlyMessage = 'Only owners and admins of this space can generate bot pictures.'
const missingBotMessage = 'That bot is not available.'

export function createBotPictureOptionsHandlers(gateway: AttachmentGateway, stager: PortraitStager) {
    const active = new Set<AbortController>()
    const offers = new Map<string, HeldOffer>()
    const batches = new Map<string, HeldBatch>()
    const latestGenerate = new Map<string, number>()
    const timeoutMs = gateway.timeoutMs ?? 100_000
    let batchCounter = 0

    const stop = gateway.onReset(() => {
        for (const controller of active) controller.abort(scopeChangedError())
        active.clear()
        offers.clear()
        batches.clear()
        latestGenerate.clear()
    })

    function clearBot(botId: string | null | undefined) {
        if (!botId) return
        batches.delete(botId)
    }

    function revokeBot(botId: string) {
        offers.delete(botId)
        batches.delete(botId)
        stager.clearBot(botId)
    }

    function cachedOffer(scope: AttachmentScope, botId: string): BotPictureOffer | undefined {
        const held = offers.get(botId)
        if (!held) return undefined
        if (!sameScope(held.scope, scope)) {
            offers.delete(botId)
            return undefined
        }
        return held.offer
    }

    function rememberOffer(scope: AttachmentScope, botId: string, offer: BotPictureOffer) {
        if (!offers.has(botId) && offers.size >= maxHeldOffers) {
            const oldest = offers.keys().next().value
            if (oldest) offers.delete(oldest)
        }
        offers.set(botId, { scope, offer })
    }

    function rememberBatch(scope: AttachmentScope, botId: string, decoded: DecodedGeneratedOption[]): GeneratedBotPictureBatch {
        if (!batches.has(botId) && batches.size >= maxHeldBatches) {
            const oldest = batches.keys().next().value
            if (oldest) batches.delete(oldest)
        }
        batchCounter += 1
        const entries = new Map<string, DecodedGeneratedOption>()
        const options = decoded.map((item, index) => {
            const id = `generated-${batchCounter}-${index + 1}`
            entries.set(id, item)
            return {
                id,
                name: item.name,
                mediaType: item.mediaType,
                uri: item.uri,
                width: item.picture.width,
                height: item.picture.height,
                note: item.note,
            }
        })
        batches.set(botId, { scope, botId, options: entries })
        return { botId, options }
    }

    async function loadOptions(args: Record<string, unknown>): Promise<BotPictureOffer> {
        const scope = openPictureScope(gateway, args)
        const botId = botIdOf(args)
        const raw = await requestJson(
            scope,
            botId,
            'GET',
            `/bots/${encodeURIComponent(botId)}/look/options`,
            undefined,
            maxOfferResponseBytes,
            'The server’s picture options could not be read.',
            args.signal,
        )
        const offer = readBotPictureOffer(raw)
        rememberOffer(scope, botId, offer)
        return offer
    }

    async function generateOptions(args: Record<string, unknown>): Promise<GeneratedBotPictureBatch> {
        const scope = openPictureScope(gateway, args)
        const botId = botIdOf(args)
        const offer = cachedOffer(scope, botId)
        const body = generateBotPictureBody(args, offer)
        const optionBytes = perOptionByteLimit(offer)
        const responseBytes = generateResponseByteLimit(body.count, optionBytes)
        const sequence = (latestGenerate.get(botId) ?? 0) + 1
        latestGenerate.set(botId, sequence)
        const raw = await requestJson(
            scope,
            botId,
            'POST',
            `/bots/${encodeURIComponent(botId)}/look/generate`,
            JSON.stringify(body),
            responseBytes,
            oversizeMessage,
            args.signal,
        )
        if (latestGenerate.get(botId) !== sequence) {
            throw new BotPictureOptionsProblem('A newer picture request replaced this one.')
        }
        const decoded = readGeneratedBotPictures(raw, { maxCount: body.count, maxOptionBytes: optionBytes })
        return rememberBatch(scope, botId, decoded)
    }

    function chooseOption(args: Record<string, unknown>): { uri: string } {
        const scope = openPictureScope(gateway, args)
        const botId = botIdOf(args)
        const optionId = optionIdOf(args)
        const batch = batches.get(botId)
        if (!batch || batch.botId !== botId || !sameScope(batch.scope, scope)) {
            throw new BotPictureOptionsProblem('Generate picture options again before choosing one.')
        }
        const selected = batch.options.get(optionId)
        if (!selected) {
            throw new BotPictureOptionsProblem('Generate picture options again before choosing one.')
        }
        return stager.stage(scope, botId, selected.picture)
    }

    async function requestJson(
        scope: AttachmentScope,
        botId: string,
        method: 'GET' | 'POST',
        rest: string,
        body: string | undefined,
        maxBytes: number,
        oversizeText: string,
        signal: unknown,
    ): Promise<unknown> {
        if (signal !== undefined && !(signal instanceof AbortSignal)) {
            throw new BotPictureOptionsProblem('The cancel signal could not be read.')
        }
        if (signal?.aborted) throw cancelled()
        const controller = new AbortController()
        const cancel = () => controller.abort(cancelled())
        signal?.addEventListener('abort', cancel)
        let timedOut = false
        const timer = setTimeout(() => {
            timedOut = true
            controller.abort(timeoutError())
        }, timeoutMs)
        active.add(controller)
        try {
            const response = await sendPicture(
                gateway,
                scope,
                method,
                spacePicturePath(scope, rest),
                body,
                controller.signal,
                'application/json',
            )
            if (signal?.aborted) throw cancelled()
            if (!response.ok) throw await mapRefusal(response, botId)
            const declared = contentLength(response.headers.get('content-length'))
            if (declared !== null && declared > maxBytes) {
                throw new BotPictureOptionsProblem(oversizeText)
            }
            const bytes = await readBoundedBytes(response, maxBytes, controller.signal, oversizeText)
            ensurePictureScope(gateway, scope)
            if (signal?.aborted) throw cancelled()
            return parseJson(bytes)
        } catch (error) {
            if (!stillInScope(gateway, scope) || error instanceof AttachmentScopeChanged) {
                throw new Error(sessionChanged)
            }
            if (timedOut || (isAbort(error) && timedOut)) {
                throw new ApiError(0, timedOutMessage)
            }
            throw error
        } finally {
            signal?.removeEventListener('abort', cancel)
            clearTimeout(timer)
            // Lets go of an unread or oversized answer body without buffering it.
            controller.abort()
            active.delete(controller)
        }
    }

    async function mapRefusal(response: AttachmentFetchResponse, botId: string): Promise<ApiError> {
        const refused = await refusePicture(response)
        if (refused.status === 401 || refused.status === 403 || refused.status === 404) {
            revokeBot(botId)
        }
        if (refused.status === 403) return new ApiError(403, adminOnlyMessage, refused.refusal)
        if (refused.status === 404) return new ApiError(404, missingBotMessage, refused.refusal)
        return refused
    }

    return {
        actions: botPictureOptionsActions,
        clearBot,
        dispose() {
            stop()
            for (const controller of active) controller.abort(scopeChangedError())
            active.clear()
            offers.clear()
            batches.clear()
            latestGenerate.clear()
        },
        handle(action: string, args: Record<string, unknown> = {}): Promise<unknown> {
            if (action === 'botPictureOptions') return loadOptions(args)
            if (action === 'generateBotPictures') return generateOptions(args)
            if (action === 'chooseGeneratedPortrait') return Promise.resolve(chooseOption(args))
            return Promise.reject(new Error(`The shared client has no HTTP mapping for '${action}' yet.`))
        },
    }
}

async function readBoundedBytes(
    response: AttachmentFetchResponse,
    maxBytes: number,
    signal: AbortSignal,
    oversizeText: string,
): Promise<Uint8Array> {
    try {
        return await response.bytes(maxBytes, signal)
    } catch (error) {
        if (error instanceof Error && /larger than the limit/.test(error.message)) {
            throw new BotPictureOptionsProblem(oversizeText)
        }
        throw error
    }
}

function parseJson(bytes: Uint8Array): unknown {
    const codec = (globalThis as { TextDecoder?: new () => { decode(input?: Uint8Array): string } }).TextDecoder
    if (!codec) throw new BotPictureOptionsProblem('This host cannot read the server’s answer.')
    const text = new codec().decode(bytes)
    if (!text) throw new BotPictureOptionsProblem('The server’s answer could not be read.')
    try {
        return JSON.parse(text) as unknown
    } catch {
        throw new BotPictureOptionsProblem('The server’s answer could not be read.')
    }
}

function contentLength(value: string | null): number | null {
    if (!value || !/^[0-9]+$/.test(value)) return null
    const size = Number(value)
    return Number.isSafeInteger(size) ? size : null
}

function stillInScope(gateway: AttachmentGateway, scope: AttachmentScope): boolean {
    const current = gateway.scope()
    return current !== null && sameScope(current, scope)
}

function cancelled(): Error {
    const error = new Error('Picture request cancelled.')
    error.name = 'AbortError'
    return error
}

function scopeChangedError(): Error {
    const error = new Error(sessionChanged)
    error.name = 'AbortError'
    return error
}

function timeoutError(): Error {
    const error = new Error(timedOutMessage)
    error.name = 'AbortError'
    return error
}
