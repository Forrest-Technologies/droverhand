// Contract v1 Git connections: types, request builders, and field-by-field response projection.
// Every answer is projected field by field so no credential, device code, or unexpected field
// ever reaches a screen. Nothing here persists credentials or launches a browser.

const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const emptyId = '00000000-0000-0000-0000-000000000000'
const repositoryPattern = /^[a-z0-9._-]{1,100}$/
const controlPattern = /\p{Cc}/u
const tokenWhitespaceOrControl = /\s|\p{Cc}/u
const positiveIntegerPattern = /^[1-9]\d*$/

const maxHostLength = 64
const maxAccountIdLength = 64
const maxLabelLength = 60
const maxTokenLength = 255
const maxBotsPerAccount = 200
const maxRepositoriesPerBot = 100

export class GitConnectionProblem extends Error {
    constructor(message: string) {
        super(message)
        this.name = 'GitConnectionProblem'
    }
}

export type GitAccountKind = 'user' | 'organization'
export type GitAccessLevel = 'read' | 'write'
export type GitSignInState = 'waiting' | 'done' | 'refused' | 'expired'

export type GitHostSummary = {
    kind: string
    displayName: string
    gitHost: string
    setupProblem: string | null
    installAddress: string | null
    acceptsPersonalAccess: boolean
}

export type GitBotAccess = {
    botId: string
    botName: string
    access: GitAccessLevel
    repositories: string[]
}

export type GitAccount = {
    id: string
    host: string
    hostName: string
    login: string
    kind: GitAccountKind
    usesPersonalAccess: boolean
    label: string | null
    isPersonal: boolean
    connectedBy: string | null
    connectedAt: string
    bots: GitBotAccess[]
}

export type GitOverview = {
    hosts: GitHostSummary[]
    accounts: GitAccount[]
    personalAccessIsPrivate: boolean
}

export type GitSignInAccount = {
    id: string
    login: string
    kind: GitAccountKind
    connected: boolean
}

export type GitSignInStarted = {
    attemptId: string
    verificationAddress: string
    userCode: string
    expiresAt: string
    intervalSeconds: number
}

export type GitSignInProgress = {
    state: GitSignInState
    accounts: GitSignInAccount[]
    problem: string | null
}

export type GitTokenChecked = {
    attemptId: string
    accounts: GitSignInAccount[]
}

export type GitRepository = {
    name: string
    isPrivate: boolean
}

export type BotGitAccess = {
    host: string
    hostName: string
    login: string
    access: GitAccessLevel
    repositories: string[]
}

export type GitBotAccessInput = {
    botId: string
    access: GitAccessLevel
    repositories: string[]
}

export type GitScopeArgs = {
    account: string
    space: string
}

export type StartGitSignInArgs = GitScopeArgs & {
    host: string
}

export type CheckGitSignInArgs = GitScopeArgs & {
    attemptId: string
}

export type CheckGitTokenArgs = GitScopeArgs & {
    host: string
    token: string
}

export type ConnectGitAccountArgs = GitScopeArgs & {
    attemptId: string
    accountId: string
    label?: string | null
}

export type GitAccountArgs = GitScopeArgs & {
    accountId: string
}

export type SetGitAccessArgs = GitScopeArgs & {
    accountId: string
    bots: GitBotAccessInput[]
}

export type BotGitAccessArgs = GitScopeArgs & {
    bot: string
}

export function gitHostOf(args: Record<string, unknown>): string {
    const value = args.host
    if (typeof value !== 'string') throw new GitConnectionProblem('Choose a Git host.')
    const host = value.trim()
    if (!host) throw new GitConnectionProblem('Choose a Git host.')
    if (host.length > maxHostLength || tokenWhitespaceOrControl.test(host)) {
        throw new GitConnectionProblem('That Git host is not valid.')
    }
    return host
}

export function gitAttemptIdOf(args: Record<string, unknown>): string {
    return uuidOf(args.attemptId, 'Start a Git sign-in or token check first.')
}

// `args.account` is reserved for the signed-in person's transport scope, so Git account IDs use `accountId`.
export function gitAccountIdOf(args: Record<string, unknown>): string {
    return uuidOf(args.accountId, 'Choose a connected Git account of this space.')
}

export function gitBotIdOf(args: Record<string, unknown>): string {
    return uuidOf(args.bot, 'Choose a bot first.')
}

export function gitTokenCheckOf(args: Record<string, unknown>): {
    body: { host: string; token: string }
    secrets: readonly string[]
} {
    const host = gitHostOf(args)
    const raw = args.token
    if (typeof raw !== 'string') throw new GitConnectionProblem('Paste a personal access token.')
    const token = raw.trim()
    if (!token) throw new GitConnectionProblem('Paste a personal access token.')
    if (token.length > maxTokenLength) {
        throw new GitConnectionProblem('That is too long to be a personal access token.')
    }
    if (tokenWhitespaceOrControl.test(token)) {
        throw new GitConnectionProblem(
            'A personal access token has no spaces or line breaks. Paste only the token.',
        )
    }
    const secrets = raw === token ? [token] : [raw, token]
    return { body: { host, token }, secrets }
}

export function connectGitAccountBodyOf(args: Record<string, unknown>): {
    attemptId: string
    accountId: string
    label: string | null
} {
    const attemptId = gitAttemptIdOf(args)
    const rawAccountId = args.accountId
    if (typeof rawAccountId !== 'string') {
        throw new GitConnectionProblem('Choose a Git account to connect.')
    }
    const accountId = rawAccountId.trim()
    if (!accountId || accountId.length > maxAccountIdLength || controlPattern.test(accountId)) {
        throw new GitConnectionProblem('Choose a Git account to connect.')
    }
    const rawLabel = args.label
    let label: string | null = null
    if (rawLabel !== undefined && rawLabel !== null) {
        if (typeof rawLabel !== 'string') {
            throw new GitConnectionProblem(
                "A token's name has at most 60 characters and is one line of plain text.",
            )
        }
        const trimmed = rawLabel.trim()
        if (trimmed) {
            if (trimmed.length > maxLabelLength || controlPattern.test(trimmed)) {
                throw new GitConnectionProblem(
                    "A token's name has at most 60 characters and is one line of plain text.",
                )
            }
            label = trimmed
        }
    }
    return { attemptId, accountId, label }
}

export function setGitAccessBodyOf(args: Record<string, unknown>): { bots: GitBotAccessInput[] } {
    if (!Array.isArray(args.bots)) {
        throw new GitConnectionProblem('Provide the bots that may use this Git account.')
    }
    if (args.bots.length > maxBotsPerAccount) {
        throw new GitConnectionProblem('You can give an account to up to 200 bots.')
    }
    const seen = new Set<string>()
    const bots: GitBotAccessInput[] = []
    for (const item of args.bots) {
        if (!item || typeof item !== 'object' || Array.isArray(item)) {
            throw new GitConnectionProblem('Each bot access entry must name a bot and access level.')
        }
        const record = item as Record<string, unknown>
        const botId = uuidOf(record.botId, 'Choose a bot of this space.')
        const key = botId.toLowerCase()
        if (seen.has(key)) throw new GitConnectionProblem('List each bot only once.')
        seen.add(key)
        const access = record.access
        if (access !== 'read' && access !== 'write') {
            throw new GitConnectionProblem('Choose read or write access.')
        }
        const repositories = normalizeRepositories(record.repositories)
        bots.push({ botId, access, repositories })
    }
    return { bots }
}

export function readGitOverview(value: unknown): GitOverview {
    const record = objectOf(value, 'Git overview')
    if (!Array.isArray(record.hosts)) throw unreadable('Git hosts')
    if (!Array.isArray(record.accounts)) throw unreadable('Git accounts')
    return {
        hosts: record.hosts.map(readGitHostSummary),
        accounts: record.accounts.map(readGitAccount),
        personalAccessIsPrivate: optionalBool(record, 'personalAccessIsPrivate', false),
    }
}

export function readGitHostSummary(value: unknown): GitHostSummary {
    const record = objectOf(value, 'Git host')
    return {
        kind: text(record, 'kind'),
        displayName: text(record, 'displayName'),
        gitHost: text(record, 'gitHost'),
        setupProblem: nullableText(record, 'setupProblem'),
        installAddress: nullableHttpsUrl(record, 'installAddress'),
        acceptsPersonalAccess: bool(record, 'acceptsPersonalAccess'),
    }
}

export function readGitAccount(value: unknown): GitAccount {
    const record = objectOf(value, 'Git account')
    if (!Array.isArray(record.bots)) throw unreadable('bots')
    return {
        id: responseUuid(record, 'id'),
        host: text(record, 'host'),
        hostName: text(record, 'hostName'),
        login: text(record, 'login'),
        kind: accountKind(record, 'kind'),
        usesPersonalAccess: bool(record, 'usesPersonalAccess'),
        label: nullableText(record, 'label'),
        isPersonal: bool(record, 'isPersonal'),
        connectedBy: nullableText(record, 'connectedBy'),
        connectedAt: text(record, 'connectedAt'),
        bots: record.bots.map(readGitBotAccess),
    }
}

export function readGitBotAccess(value: unknown): GitBotAccess {
    const record = objectOf(value, 'Git bot access')
    return {
        botId: responseUuid(record, 'botId'),
        botName: text(record, 'botName'),
        access: accessLevel(record, 'access'),
        repositories: stringArray(record, 'repositories'),
    }
}

export function readGitSignInStarted(value: unknown): GitSignInStarted {
    const record = objectOf(value, 'Git sign-in')
    return {
        attemptId: responseUuid(record, 'attemptId'),
        verificationAddress: requiredHttpsUrl(record, 'verificationAddress'),
        userCode: text(record, 'userCode'),
        expiresAt: text(record, 'expiresAt'),
        intervalSeconds: positiveInteger(record, 'intervalSeconds'),
    }
}

export function readGitSignInProgress(value: unknown): GitSignInProgress {
    const record = objectOf(value, 'Git sign-in progress')
    if (!Array.isArray(record.accounts)) throw unreadable('accounts')
    return {
        state: signInState(record, 'state'),
        accounts: record.accounts.map(readGitSignInAccount),
        problem: nullableText(record, 'problem'),
    }
}

export function readGitSignInAccount(value: unknown): GitSignInAccount {
    const record = objectOf(value, 'Git sign-in account')
    return {
        id: text(record, 'id'),
        login: text(record, 'login'),
        kind: accountKind(record, 'kind'),
        connected: bool(record, 'connected'),
    }
}

export function readGitTokenChecked(value: unknown): GitTokenChecked {
    const record = objectOf(value, 'Git token check')
    if (!Array.isArray(record.accounts)) throw unreadable('accounts')
    return {
        attemptId: responseUuid(record, 'attemptId'),
        accounts: record.accounts.map(readGitSignInAccount),
    }
}

export function readGitRepositories(value: unknown): GitRepository[] {
    if (!Array.isArray(value)) throw unreadable('Git repositories')
    return value.map((item) => {
        const record = objectOf(item, 'Git repository')
        return {
            name: text(record, 'name'),
            isPrivate: bool(record, 'isPrivate'),
        }
    })
}

export function readBotGitAccessList(value: unknown): BotGitAccess[] {
    if (!Array.isArray(value)) throw unreadable('bot Git access')
    return value.map((item) => {
        const record = objectOf(item, 'bot Git access')
        return {
            host: text(record, 'host'),
            hostName: text(record, 'hostName'),
            login: text(record, 'login'),
            access: accessLevel(record, 'access'),
            repositories: stringArray(record, 'repositories'),
        }
    })
}

function normalizeRepositories(value: unknown): string[] {
    if (value === undefined || value === null) return []
    if (!Array.isArray(value)) throw new GitConnectionProblem('Choose valid repository names.')
    const unique = new Set<string>()
    for (const item of value) {
        if (typeof item !== 'string') {
            throw new GitConnectionProblem('Choose valid repository names.')
        }
        const trimmed = item.trim().toLowerCase()
        if (!trimmed) continue
        const normalized = trimmed.endsWith('.git') ? trimmed.slice(0, -4) : trimmed
        if (!repositoryPattern.test(normalized)) {
            const label = normalized || trimmed
            throw new GitConnectionProblem(
                `${label} is not a repository name. Use the name without the owner, such as website.`,
            )
        }
        unique.add(normalized)
    }
    const sorted = Array.from(unique).sort()
    if (sorted.length > maxRepositoriesPerBot) {
        throw new GitConnectionProblem('Choose at most 100 repositories, or give every repository.')
    }
    return sorted
}

function uuidOf(value: unknown, missing: string): string {
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw new GitConnectionProblem(missing)
    }
    return value
}

function responseUuid(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !uuidPattern.test(value) || value === emptyId) {
        throw unreadable(field)
    }
    return value
}

function objectOf(value: unknown, what: string): Record<string, unknown> {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable(what)
    return value as Record<string, unknown>
}

function text(record: Record<string, unknown>, field: string): string {
    const value = record[field]
    if (typeof value !== 'string' || !value) throw unreadable(field)
    return value
}

function nullableText(record: Record<string, unknown>, field: string): string | null {
    const value = record[field]
    if (value === null || value === undefined || value === '') return null
    if (typeof value !== 'string') throw unreadable(field)
    return value
}

function bool(record: Record<string, unknown>, field: string): boolean {
    const value = record[field]
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function optionalBool(record: Record<string, unknown>, field: string, fallback: boolean): boolean {
    const value = record[field]
    if (value === undefined) return fallback
    if (typeof value !== 'boolean') throw unreadable(field)
    return value
}

function stringArray(record: Record<string, unknown>, field: string): string[] {
    const value = record[field]
    if (!Array.isArray(value) || value.some((item) => typeof item !== 'string')) {
        throw unreadable(field)
    }
    return [...(value as string[])]
}

function accountKind(record: Record<string, unknown>, field: string): GitAccountKind {
    const value = record[field]
    if (value === 'user' || value === 'organization') return value
    throw unreadable(field)
}

function accessLevel(record: Record<string, unknown>, field: string): GitAccessLevel {
    const value = record[field]
    if (value === 'read' || value === 'write') return value
    throw unreadable(field)
}

function signInState(record: Record<string, unknown>, field: string): GitSignInState {
    const value = record[field]
    if (value === 'waiting' || value === 'done' || value === 'refused' || value === 'expired') {
        return value
    }
    throw unreadable(field)
}

function positiveInteger(record: Record<string, unknown>, field: string): number {
    const value = record[field]
    if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return value
    if (typeof value === 'string' && positiveIntegerPattern.test(value.trim())) {
        const parsed = Number(value.trim())
        if (Number.isSafeInteger(parsed) && parsed > 0) return parsed
    }
    throw unreadable(field)
}

function requiredHttpsUrl(record: Record<string, unknown>, field: string): string {
    const value = text(record, field)
    return parseHttpsUrl(value, field)
}

function nullableHttpsUrl(record: Record<string, unknown>, field: string): string | null {
    const value = nullableText(record, field)
    return value === null ? null : parseHttpsUrl(value, field)
}

function parseHttpsUrl(value: string, field: string): string {
    let parsed: URL
    try {
        parsed = new URL(value)
    } catch {
        throw unreadable(field)
    }
    if (parsed.protocol !== 'https:' || !parsed.hostname || parsed.username || parsed.password) {
        throw unreadable(field)
    }
    return value
}

function unreadable(field: string): GitConnectionProblem {
    return new GitConnectionProblem(`The server’s ${field} could not be read.`)
}
