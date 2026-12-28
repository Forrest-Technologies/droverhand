// Contract v1 tool connections: project ToolConnectionSummary and ConnectionToolSummary
// into read-only list rows or explicit editor details. Credentials stay out of both.

import type { ConnectedTool, ToolSource } from './catalog.ts'

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'

export class ToolConnectionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'ToolConnectionProblem'
    }
}

export type { ConnectedTool, ToolSource }

export function connectionIdOf(args: Record<string, unknown>): string {
    const value = typeof args.connection === 'string' && args.connection ? args.connection : args.connectionId
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new ToolConnectionProblem('Choose a tool connection of this space.')
    }
    return value
}

export function readToolConnections(value: unknown): ToolSource[] {
    if (!Array.isArray(value)) throw unreadable('tool connections')
    return value.map(readToolConnection)
}

export function readToolConnection(value: unknown): ToolSource {
    const record = objectOf(value, 'tool connection')
    const source: ToolSource = {
        id: idOf(record.id, 'id'),
        name: text(record, 'name'),
        status: text(record, 'status'),
        trust: text(record, 'trust'),
        protocolMode: text(record, 'protocolMode'),
        signInScope: typeof record.signInScope === 'string' && record.signInScope ? record.signInScope : 'space',
    }
    if (typeof record.lastListedAt === 'string' && record.lastListedAt) source.lastListedAt = record.lastListedAt
    return source
}

export function readListedConnectionTools(value: unknown): ConnectedTool[] {
    if (!Array.isArray(value)) throw unreadable('connection tools')
    return value.map(readListedConnectionTool)
}

export function readListedConnectionTool(value: unknown): ConnectedTool {
    const record = objectOf(value, 'tool')
    const tool: ConnectedTool = {
        id: idOf(record.id, 'id'),
        name: text(record, 'name'),
        state: text(record, 'state'),
        description: typeof record.description === 'string' ? record.description : '',
        sensitivity: text(record, 'sensitivity'),
        needsReview: record.needsReview === true,
    }
    if (typeof record.title === 'string' && record.title) tool.title = record.title
    return tool
}

function idOf(value: unknown, field: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) throw unreadable(field)
    return value
}

function objectOf(value: unknown, name: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(name)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function unreadable(field: string): ToolConnectionProblem {
    return new ToolConnectionProblem(`The server’s ${field} could not be read.`)
}

// The editor opts in to the public address and sign-in state. Never project a header,
// OAuth client secret, raw server error or a credential embedded in an address.
export type ToolServer = ToolSource & {
    url: string
    authKind: 'none' | 'header' | 'oauth'
    signIn?: 'signed_in' | 'needs_sign_in' | 'needs_reconnect'
    kind?: 'mcp' | 'openapi'
}
export function serverHint(value: unknown) {
    if (value === 'read_only' || value === 'destructive' || value === 'unspecified') return value
    if (value !== undefined) throw unreadable('tool safety hint')
    return undefined
}

export type Definition = {
    title?: string | null
    description?: string
    inputSchema: string | null
    serverHint?: ReturnType<typeof serverHint>
}

export type CatalogTool = ConnectedTool & {
    definitionHash?: string
    change?: {
        definitionHash: string
        inputSchema: string
        serverHint?: Definition['serverHint']
        reviewed: Definition
    }
}
export type Discovery = { connection: ToolServer; tools: CatalogTool[]; failed: boolean }
export type SignInStart = { step: 'connected' } | { step: 'redirect' | 'paste'; url: string; host: string }
export const toolScheme = 'com.forresttechnologies.drover.client'

export function toolTicket(url: string) {
    const prefix = toolScheme + '://tool-sign-in?ticket='
    const ticket = url.startsWith(prefix) ? url.slice(prefix.length) : ''
    return /^[A-Za-z0-9_-]{1,4096}$/.test(ticket) ? ticket : undefined
}

export const pasteProblem = 'Paste the full address of the final page. It starts with http://127.0.0.1.'

export function pastedReturn(value: string) {
    // Some browsers copy an address without its scheme.
    const text = value.trim().replace(/^127\.0\.0\.1:/, 'http://127.0.0.1:')
    return text.length <= 16384 && /^http:\/\/127\.0\.0\.1:41765\/oauth\/mcp\/callback\?(?:\S*&)?state=\S+$/.test(text)
        ? text : undefined
}

function address(value: unknown, label: string) {
    if (typeof value === 'string' && /^https?:\/\/[^/?#@\\\s]+(?:\/[^?#\\\s]*)?$/i.test(value) && value.length <= 2048) {
        try {
            const url = new URL(value)
            if (url.hostname && !url.username && !url.password) return value
        } catch {
            // An invalid URL can carry a credential. Do not repeat it in the error.
        }
    }
    throw new ToolConnectionProblem(`Enter an HTTP or HTTPS ${label} without credentials, a query or a fragment.`)
}

export function readToolServer(value: unknown, expected?: string): ToolServer {
    const item = objectOf(value, 'connection')
    const server = readToolConnection(item)
    const { authKind, signIn, signInScope } = item
    if (expected && server.id !== expected) throw unreadable('connection')
    if (authKind !== 'none' && authKind !== 'header' && authKind !== 'oauth') throw unreadable('authentication')
    const result: ToolServer = { ...server, url: address(item.url, 'server address'), authKind }
    if (item.kind === 'openapi' || item.kind === 'mcp') result.kind = item.kind
    if (authKind === 'oauth' || authKind === 'header') {
        if (signInScope !== 'per_user' && signInScope !== 'space') throw unreadable('sign-in scope')
        if (signIn !== 'signed_in' && signIn !== 'needs_sign_in' && signIn !== 'needs_reconnect') {
            throw unreadable('sign-in status')
        }
        result.signIn = signIn
    }
    return result
}

export function readCatalogTools(value: unknown, connection: string): CatalogTool[] {
    if (!Array.isArray(value)) throw unreadable('tools')
    return value.map((entry) => {
        const item = objectOf(entry, 'tool')
        if (item.connectionId !== connection) throw unreadable('tool connection')
        const tool: CatalogTool = readListedConnectionTool(item)
        if (typeof item.definitionHash === 'string') tool.definitionHash = item.definitionHash
        if (tool.needsReview && item.reviewed && item.definitionHash && item.inputSchema) {
            const before = objectOf(item.reviewed, 'last accepted definition')
            tool.change = {
                definitionHash: text(item, 'definitionHash'),
                inputSchema: text(item, 'inputSchema'),
                serverHint: serverHint(item.serverHint),
                reviewed: {
                    title: typeof before.title === 'string' ? before.title : undefined,
                    description: typeof before.description === 'string' ? before.description : '',
                    inputSchema: text(before, 'inputSchema'),
                    serverHint: serverHint(before.serverHint),
                },
            }
        }
        return tool
    })
}

export function readDiscovery(value: unknown, expected?: string): Discovery {
    const record = objectOf(value, 'discovery')
    const connection = readToolServer(record.connection, expected)
    return { connection, tools: readCatalogTools(record.tools, connection.id), failed: !!record.problem }
}

export function readSignInStart(value: unknown): SignInStart {
    const result = objectOf(value, 'sign-in')
    if (result.step === 'connected') return { step: 'connected' }
    const url = result.authorizationUrl
    const { step } = result
    if ((step === 'redirect' || step === 'paste') && typeof url === 'string' && /^https:\/\//.test(url) && !/[\\\s#]/.test(url)) {
        try {
            const target = new URL(url)
            if (target.host && !target.username && !target.password) return { step, url, host: target.host }
        } catch {
            // Do not include a sign-in URL in an exception.
        }
    }
    if (result.step === 'failed' && typeof result.problem === 'string') {
        const problem = result.problem.trim()
        if (problem && problem.length <= 300 && !/https?:/i.test(problem) && !/[\r\n]/.test(problem)) {
            throw new ToolConnectionProblem(problem)
        }
    }
    throw new ToolConnectionProblem('Couldn’t start sign-in. Check the sign-in service and try again.')
}

export class SignInRefused extends ToolConnectionProblem {}

export function readSignInFinish(value: unknown, space: string, connection: string) {
    const result = objectOf(value, 'sign-in')
    if (result.connected !== true || result.spaceId !== space || result.connectionId !== connection) {
        throw new SignInRefused('Sign-in didn’t finish for this connection. Start again.')
    }
}

type Fields = Record<string, unknown>

export function settingsBody({ trust, protocolMode }: Fields) {
    if (trust !== undefined && trust !== 'trusted' && trust !== 'untrusted') {
        throw new ToolConnectionProblem('Choose how to treat this server’s tools.')
    }
    if (protocolMode !== undefined && protocolMode !== 'automatic' &&
        protocolMode !== 'stateless_only' && protocolMode !== 'session_only') {
        throw new ToolConnectionProblem('Choose a protocol.')
    }
    return { ...(trust && { trust }), ...(protocolMode && { protocolMode }) }
}

function singleLine(value: unknown, max: number): value is string {
    return typeof value === 'string' && !!value.trim() && value.length <= max && !/\p{Cc}/u.test(value)
}

export function headerBody({ headerName, headerValue }: Fields) {
    if (!singleLine(headerName, 100) || !/^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(headerName)) {
        throw new ToolConnectionProblem('Enter a header name without spaces, up to 100 characters.')
    }
    if (!singleLine(headerValue, 4096)) {
        throw new ToolConnectionProblem('Enter a header value on one line, up to 4,096 characters.')
    }
    return { headerName, headerValue }
}

export function createServerBody(fields: Fields) {
    const { name, authKind, signInScope, clientId, clientSecret } = fields
    if (!singleLine(name, 200)) throw new ToolConnectionProblem('Enter a connection name up to 200 characters.')
    const url = address(typeof fields.url === 'string' ? fields.url.trim() : '', 'server address')
    const common = { name: name.trim(), url, authKind, ...settingsBody(fields) }
    if (authKind === 'none') return common
    if (authKind === 'header' || authKind === 'oauth') {
        if (signInScope !== 'space' && signInScope !== 'per_user') {
            throw new ToolConnectionProblem(authKind === 'header' ? 'Choose whose key this is.' : 'Choose who signs in.')
        }
    }
    if (authKind === 'header') return { ...common, ...headerBody(fields), signInScope }
    if (authKind !== 'oauth') throw new ToolConnectionProblem('Choose an authentication method.')
    if (!fields.registered) return { ...common, signInScope }
    if (!singleLine(clientId, 2048)) throw new ToolConnectionProblem('Enter the registered client ID.')
    const issuer = address(fields.issuer, 'issuer address')
    if (clientSecret && !singleLine(clientSecret, 4096)) {
        throw new ToolConnectionProblem('Enter the client secret on one line, up to 4,096 characters.')
    }
    return { ...common, signInScope, issuer, clientId, ...(clientSecret ? { clientSecret } : {}) }
}
