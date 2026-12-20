// Pure validation, wire parsing, and byte/pixel checks for AI-generated bot picture options.
// Generated options stay transient until a person chooses one and saves the bot definition.

import { isUuid } from './attachmentBounds.ts'
import { pictureUri, portraitPicture, type PictureBytes } from './picture.ts'

export const maxPictureDescriptionLength = 1500
export const defaultPictureOptionTarget = 4
/** Client safety ceiling when a self-hosted server allows "No limit" (2147483647). */
export const maxGeneratedPictureOptions = 12
/** Matches the client portrait picker ceiling so generated options never exceed upload limits. */
export const maxGeneratedOptionBytes = 4 * 1024 * 1024
export const maxOfferResponseBytes = 1024 * 1024
export const maxGenerateResponseBytes = 16 * 1024 * 1024

const maxModelNameLength = 200
const maxOptionNameLength = 200
const maxOptionNoteLength = 500
const allowedPortraitTypes = new Set<PortraitMediaType>(['image/png', 'image/jpeg', 'image/webp'])
const base64Alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
const base64Lookup = buildBase64Lookup()

export type PortraitMediaType = 'image/png' | 'image/jpeg' | 'image/webp'

export type BotPictureModel = {
    connectionId: string
    model: string
    displayName: string
    connectionName: string
    keepsPicture: boolean
}

export type BotPictureProvider = {
    kind: string
    displayName: string
}

export type BotPictureOffer = {
    generationAllowed: boolean
    hasImageModel: boolean
    maxOptions: number
    maxFileBytes: number
    imageModels: BotPictureModel[]
    providers: BotPictureProvider[]
}

export type GenerateBotPictureRequest = {
    description: string
    count: number
    connectionId: string | null
    model: string | null
    transparentBackground: boolean | null
}

export type GeneratedBotPictureOption = {
    id: string
    name: string
    mediaType: PortraitMediaType
    uri: string
    width: number
    height: number
    note: string | null
}

export type GeneratedBotPictureBatch = {
    botId: string
    options: GeneratedBotPictureOption[]
}

export type DecodedGeneratedOption = {
    name: string
    mediaType: PortraitMediaType
    uri: string
    picture: PictureBytes
    note: string | null
}

export class BotPictureOptionsProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'BotPictureOptionsProblem'
    }
}

export function botIdOf(args: Record<string, unknown>): string {
    const bot = typeof args.bot === 'string' ? args.bot : ''
    if (!isUuid(bot)) throw new BotPictureOptionsProblem('Choose a bot first.')
    return bot
}

export function optionIdOf(args: Record<string, unknown>): string {
    const optionId = typeof args.optionId === 'string' ? args.optionId.trim() : ''
    if (!optionId) throw new BotPictureOptionsProblem('Choose a generated picture first.')
    return optionId
}

export function canGenerateBotPictures(offer: BotPictureOffer): boolean {
    return offer.generationAllowed && offer.hasImageModel && offer.maxOptions >= 1 && offer.imageModels.length > 0
}

export function effectivePictureOptionLimit(offer?: BotPictureOffer): number {
    if (!offer) return maxGeneratedPictureOptions
    if (offer.maxOptions < 1) return 0
    return Math.min(offer.maxOptions, maxGeneratedPictureOptions)
}

export function defaultPictureOptionCount(offer: BotPictureOffer): number {
    if (!canGenerateBotPictures(offer)) return 0
    return Math.min(defaultPictureOptionTarget, effectivePictureOptionLimit(offer))
}

export function defaultPictureModel(offer: BotPictureOffer): BotPictureModel | null {
    return offer.imageModels.find((item) => item.keepsPicture) ?? offer.imageModels[0] ?? null
}

export function perOptionByteLimit(offer?: BotPictureOffer): number {
    if (!offer) return maxGeneratedOptionBytes
    return Math.min(offer.maxFileBytes, maxGeneratedOptionBytes)
}

export function generateResponseByteLimit(count: number, optionBytes: number): number {
    const safeCount = Math.max(1, Math.min(count, maxGeneratedPictureOptions))
    const safeOptionBytes = Math.max(1, Math.min(optionBytes, maxGeneratedOptionBytes))
    const encodedPerOption = Math.ceil(safeOptionBytes / 3) * 4
    return Math.min(maxGenerateResponseBytes, safeCount * encodedPerOption + 64 * 1024)
}

export function readBotPictureOffer(value: unknown): BotPictureOffer {
    const record = objectOf(value, 'The server’s picture options could not be read.')
    if (typeof record.generationAllowed !== 'boolean' || typeof record.hasImageModel !== 'boolean') {
        throw new BotPictureOptionsProblem('The server’s picture options could not be read.')
    }
    const maxOptions = whole(record.maxOptions)
    const maxFileBytes = whole(record.maxFileBytes)
    if (maxOptions === null || maxOptions < 0 || maxFileBytes === null || maxFileBytes < 1) {
        throw new BotPictureOptionsProblem('The server’s picture options could not be read.')
    }
    const imageModels = readModels(record.imageModels)
    const providers = readProviders(record.providers)
    return {
        generationAllowed: record.generationAllowed,
        hasImageModel: record.hasImageModel,
        maxOptions,
        maxFileBytes,
        imageModels,
        providers,
    }
}

export function generateBotPictureBody(
    args: Record<string, unknown>,
    offer?: BotPictureOffer,
): GenerateBotPictureRequest {
    const rawDescription = args.description
    if (typeof rawDescription !== 'string') {
        throw new BotPictureOptionsProblem('Describe the picture you want to generate.')
    }
    const description = rawDescription.trim()
    if (!description) throw new BotPictureOptionsProblem('Describe the picture you want to generate.')
    if (description.length > maxPictureDescriptionLength) {
        throw new BotPictureOptionsProblem('Keep the picture description to 1,500 characters or fewer.')
    }

    if (offer) {
        if (!offer.generationAllowed) {
            throw new BotPictureOptionsProblem('Picture generation is turned off for this server.')
        }
        if (!offer.hasImageModel || offer.imageModels.length === 0) {
            throw new BotPictureOptionsProblem('No image model is available for this space.')
        }
    }

    const limit = effectivePictureOptionLimit(offer)
    if (limit < 1) {
        throw new BotPictureOptionsProblem('Picture generation is turned off for this space.')
    }
    const count = args.count
    if (typeof count !== 'number' || !Number.isSafeInteger(count) || count < 1 || count > limit) {
        throw new BotPictureOptionsProblem(
            limit === 1
                ? 'Choose 1 picture option.'
                : `Choose between 1 and ${limit} picture options.`,
        )
    }

    const connectionId = optionalUuid(args.connectionId)
    const model = optionalModel(args.model)
    const transparentBackground = optionalBool(args.transparentBackground)

    if (offer && (connectionId !== null || model !== null)) {
        const available = offer.imageModels.some(
            (item) =>
                (connectionId === null || item.connectionId === connectionId) &&
                (model === null || item.model === model),
        )
        if (!available) throw new BotPictureOptionsProblem('Choose an available image model.')
    }

    return {
        description,
        count,
        connectionId,
        model,
        transparentBackground,
    }
}

export function readGeneratedBotPictures(
    value: unknown,
    limits: { maxCount: number; maxOptionBytes: number },
): DecodedGeneratedOption[] {
    const record = objectOf(value, 'The generated pictures could not be read.')
    if (!Array.isArray(record.options)) {
        throw new BotPictureOptionsProblem('The generated pictures could not be read.')
    }
    if (record.options.length === 0 || record.options.length > limits.maxCount) {
        throw new BotPictureOptionsProblem('The generated pictures could not be read.')
    }
    return record.options.map((entry) => readOneGeneratedOption(entry, limits.maxOptionBytes))
}

export function decodeBase64Strict(value: string, maxBytes: number): Uint8Array {
    if (!value || value.length % 4 !== 0) {
        throw new BotPictureOptionsProblem('The generated picture could not be read.')
    }
    const maxEncodedLength = Math.ceil(maxBytes / 3) * 4
    if (value.length > maxEncodedLength) {
        throw new BotPictureOptionsProblem('A generated picture is larger than the most this server takes.')
    }
    let padding = 0
    if (value.endsWith('==')) padding = 2
    else if (value.endsWith('=')) padding = 1
    const bodyLength = value.length - padding
    const byteLength = (value.length / 4) * 3 - padding
    if (byteLength <= 0) throw new BotPictureOptionsProblem('The generated picture could not be read.')
    if (byteLength > maxBytes) {
        throw new BotPictureOptionsProblem('A generated picture is larger than the most this server takes.')
    }

    const out = new Uint8Array(byteLength)
    let outIndex = 0
    for (let index = 0; index < value.length; index += 4) {
        const c0 = codeValue(value, index, bodyLength)
        const c1 = codeValue(value, index + 1, bodyLength)
        const c2 = index + 2 < bodyLength ? codeValue(value, index + 2, bodyLength) : 0
        const c3 = index + 3 < bodyLength ? codeValue(value, index + 3, bodyLength) : 0
        if (c0 < 0 || c1 < 0 || c2 < 0 || c3 < 0) {
            throw new BotPictureOptionsProblem('The generated picture could not be read.')
        }
        if (index + 2 >= bodyLength && (c1 & 0x0f) !== 0) {
            throw new BotPictureOptionsProblem('The generated picture could not be read.')
        }
        if (index + 2 < bodyLength && index + 3 >= bodyLength && (c2 & 0x03) !== 0) {
            throw new BotPictureOptionsProblem('The generated picture could not be read.')
        }
        const triple = (c0 << 18) | (c1 << 12) | (c2 << 6) | c3
        out[outIndex++] = (triple >> 16) & 0xff
        if (outIndex < byteLength) out[outIndex++] = (triple >> 8) & 0xff
        if (outIndex < byteLength) out[outIndex++] = triple & 0xff
    }
    return out
}

function readOneGeneratedOption(value: unknown, maxOptionBytes: number): DecodedGeneratedOption {
    const record = objectOf(value, 'The generated pictures could not be read.')
    const name = requiredText(record, 'name', 'The generated pictures could not be read.', maxOptionNameLength)
    const rawMedia = requiredText(record, 'mediaType', 'The generated pictures could not be read.', 64).toLowerCase()
    if (!allowedPortraitTypes.has(rawMedia as PortraitMediaType)) {
        throw new BotPictureOptionsProblem('Choose a PNG, JPEG, or WebP picture that can be read.')
    }
    const mediaType = rawMedia as PortraitMediaType
    if (typeof record.data !== 'string' || !record.data) {
        throw new BotPictureOptionsProblem('The generated pictures could not be read.')
    }
    const note = optionalNote(record.note)
    const bytes = decodeBase64Strict(record.data, maxOptionBytes)
    const picture = portraitPicture(bytes)
    if ('problem' in picture) throw new BotPictureOptionsProblem(picture.problem)
    if (picture.type !== mediaType) {
        throw new BotPictureOptionsProblem('The generated picture could not be read.')
    }
    return {
        name,
        mediaType,
        uri: pictureUri(picture),
        picture,
        note,
    }
}

function readModels(value: unknown): BotPictureModel[] {
    if (value === undefined || value === null) return []
    if (!Array.isArray(value)) throw new BotPictureOptionsProblem('The server’s picture options could not be read.')
    return value.map((entry) => {
        const record = objectOf(entry, 'The server’s picture options could not be read.')
        const connectionId = requiredText(record, 'connectionId', 'The server’s picture options could not be read.')
        if (!isUuid(connectionId)) {
            throw new BotPictureOptionsProblem('The server’s picture options could not be read.')
        }
        const keepsPicture = record.keepsPicture === undefined ? false : record.keepsPicture
        if (typeof keepsPicture !== 'boolean') {
            throw new BotPictureOptionsProblem('The server’s picture options could not be read.')
        }
        return {
            connectionId,
            model: requiredText(record, 'model', 'The server’s picture options could not be read.'),
            displayName: requiredText(record, 'displayName', 'The server’s picture options could not be read.'),
            connectionName: requiredText(record, 'connectionName', 'The server’s picture options could not be read.'),
            keepsPicture,
        }
    })
}

function readProviders(value: unknown): BotPictureProvider[] {
    if (value === undefined || value === null) return []
    if (!Array.isArray(value)) throw new BotPictureOptionsProblem('The server’s picture options could not be read.')
    return value.map((entry) => {
        const record = objectOf(entry, 'The server’s picture options could not be read.')
        return {
            kind: requiredText(record, 'kind', 'The server’s picture options could not be read.'),
            displayName: requiredText(record, 'displayName', 'The server’s picture options could not be read.'),
        }
    })
}

function optionalUuid(value: unknown): string | null {
    if (value === undefined || value === null || value === '') return null
    if (typeof value !== 'string' || !isUuid(value)) {
        throw new BotPictureOptionsProblem('Choose an available image model.')
    }
    return value
}

function optionalModel(value: unknown): string | null {
    if (value === undefined || value === null) return null
    if (typeof value !== 'string') throw new BotPictureOptionsProblem('Choose an available image model.')
    const trimmed = value.trim()
    if (!trimmed) return null
    if (trimmed.length > maxModelNameLength || /[\0\r\n]/.test(trimmed)) {
        throw new BotPictureOptionsProblem('Choose an available image model.')
    }
    return trimmed
}

function optionalBool(value: unknown): boolean | null {
    if (value === undefined || value === null) return null
    if (typeof value !== 'boolean') {
        throw new BotPictureOptionsProblem('Choose whether the background should be transparent.')
    }
    return value
}

function optionalNote(value: unknown): string | null {
    if (value === undefined || value === null) return null
    if (typeof value !== 'string') throw new BotPictureOptionsProblem('The generated pictures could not be read.')
    const trimmed = value.trim()
    if (!trimmed) return null
    return trimmed.length > maxOptionNoteLength ? trimmed.slice(0, maxOptionNoteLength) : trimmed
}

function objectOf(value: unknown, message: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new BotPictureOptionsProblem(message)
    return value as Record<string, unknown>
}

function requiredText(record: Record<string, unknown>, key: string, message: string, maxLength?: number): string {
    const value = record[key]
    if (typeof value !== 'string') throw new BotPictureOptionsProblem(message)
    const trimmed = value.trim()
    if (!trimmed) throw new BotPictureOptionsProblem(message)
    if (maxLength !== undefined && trimmed.length > maxLength) throw new BotPictureOptionsProblem(message)
    return trimmed
}

function whole(value: unknown): number | null {
    if (typeof value === 'number' && Number.isSafeInteger(value)) return value
    if (typeof value === 'string' && /^(0|[1-9]\d*)$/.test(value)) {
        const parsed = Number(value)
        return Number.isSafeInteger(parsed) ? parsed : null
    }
    return null
}

function buildBase64Lookup(): Int8Array {
    const table = new Int8Array(128).fill(-1)
    for (let index = 0; index < base64Alphabet.length; index += 1) {
        table[base64Alphabet.charCodeAt(index)] = index
    }
    return table
}

function codeValue(value: string, index: number, bodyLength: number): number {
    if (index >= bodyLength) return -1
    const code = value.charCodeAt(index)
    if (code >= 128) return -1
    return base64Lookup[code] ?? -1
}
