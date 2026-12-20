// Contract v1 connectors: a person's own paired computers in one space. Only the contract's fields
// are projected. A read failure names the field, never its value, so a pairing code cannot ride out
// in an error.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export type ConnectorComputer = {
    id: string
    name: string
    platform: string
    version: string | null
    folders: { name: string; path: string }[]
    agents: string[]
    allowRoutines: boolean
    allowShared: boolean
    connected: boolean
    lastSeenAt: string | null
    pairedAt: string
    screen: { width: number; height: number; platform: string } | null
    onlyChosenBots: boolean
    chosenBots: { id: string; name: string }[]
}

/** The code is a one-time secret: show it, and drop it when the screen closes. */
export type ConnectorPairing = { connectorId: string; code: string; expiresAt: string }

export type ConnectorBotsBody = { onlyChosenBots: boolean; botIds: string[] }

export class ConnectorProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ConnectorProblem'
    }
}

export function connectorIdOf(args: Record<string, unknown>): string {
    const value = args.connectorId
    if (!isId(value)) throw new ConnectorProblem('Choose one of your computers.')
    return value
}

/** Removing a computer and changing which bots may use it both cancel work, so both are confirmed. */
export function requireConfirmed(args: Record<string, unknown>, missing: string): void {
    if (args.confirmed !== true) throw new ConnectorProblem(missing)
}

/** The server replaces the whole choice, so the list is sent even while the switch is off. */
export function connectorBotsBodyOf(args: Record<string, unknown>): ConnectorBotsBody {
    const { onlyChosenBots, botIds } = args
    if (typeof onlyChosenBots !== 'boolean') {
        throw new ConnectorProblem('Choose whether only chosen bots can use this computer.')
    }
    if (!Array.isArray(botIds) || !botIds.every(isId)) {
        throw new ConnectorProblem('Choose bots of this space.')
    }
    return { onlyChosenBots, botIds: [...botIds] }
}

export function readConnectorComputers(value: unknown): ConnectorComputer[] {
    return listOf(value, 'computers').map(readConnectorComputer)
}

export function readConnectorComputer(value: unknown): ConnectorComputer {
    const record = objectOf(value, 'computer')
    return {
        id: idOf(record.id, 'computer id'),
        name: textOf(record.name, 'computer name'),
        platform: textOf(record.platform, 'computer platform'),
        version: optionalText(record.version, 'computer version'),
        folders: listOf(record.folders, 'computer folders').map((item) => {
            const folder = objectOf(item, 'computer folder')
            return { name: stringOf(folder.name, 'folder name'), path: textOf(folder.path, 'folder path') }
        }),
        agents: listOf(record.agents, 'computer agents').map((item) => textOf(item, 'agent name')),
        allowRoutines: flagOf(record.allowRoutines, 'routine switch'),
        allowShared: flagOf(record.allowShared, 'shared conversation switch'),
        connected: flagOf(record.connected, 'connection state'),
        lastSeenAt: optionalText(record.lastSeenAt, 'last seen time'),
        pairedAt: textOf(record.pairedAt, 'pairing time'),
        screen: record.screen === undefined || record.screen === null ? null : readScreen(record.screen),
        onlyChosenBots:
            record.onlyChosenBots === undefined ? false : flagOf(record.onlyChosenBots, 'bot choice'),
        chosenBots: listOf(record.chosenBots ?? [], 'chosen bots').map((item) => {
            const bot = objectOf(item, 'chosen bot')
            return { id: idOf(bot.id, 'bot id'), name: textOf(bot.name, 'bot name') }
        }),
    }
}

export function readConnectorPairing(value: unknown): ConnectorPairing {
    const record = objectOf(value, 'pairing code')
    return {
        connectorId: idOf(record.connectorId, 'pairing code'),
        code: textOf(record.code, 'pairing code'),
        expiresAt: textOf(record.expiresAt, 'pairing code'),
    }
}

function readScreen(value: unknown): { width: number; height: number; platform: string } {
    const record = objectOf(value, 'computer screen')
    return {
        width: sizeOf(record.width),
        height: sizeOf(record.height),
        platform: textOf(record.platform, 'screen platform'),
    }
}

// The contract allows a 32-bit integer as a number or as its digits.
function sizeOf(value: unknown): number {
    const size = typeof value === 'string' && /^[1-9]\d*$/.test(value) ? Number(value) : value
    if (typeof size !== 'number' || !Number.isSafeInteger(size) || size < 0) throw unreadable('screen size')
    return size
}

function isId(value: unknown): value is string {
    return typeof value === 'string' && uuidPattern.test(value) && value !== emptyId
}

function idOf(value: unknown, field: string): string {
    if (!isId(value)) throw unreadable(field)
    return value
}

function objectOf(value: unknown, field: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(field)
    return value as Record<string, unknown>
}

function listOf(value: unknown, field: string): unknown[] {
    if (!Array.isArray(value)) throw unreadable(field)
    return value
}

function stringOf(value: unknown, field: string): string {
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function textOf(value: unknown, field: string): string {
    if (!stringOf(value, field)) throw unreadable(field)
    return value as string
}

function optionalText(value: unknown, field: string): string | null {
    return value === null || value === undefined ? null : stringOf(value, field)
}

function flagOf(value: unknown, field: string): boolean {
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function unreadable(field: string): ConnectorProblem {
    return new ConnectorProblem(`The server’s ${field} could not be read.`)
}
