// Commands and secret writes never return request data, provider errors or conflict bodies.
import type { ScopedHttp } from './botDefinitionHandlers.ts'
import { botIdOf, readSandboxStatus, type SandboxStatus } from './botSandbox.ts'
import { ApiError } from './http.ts'
import { canUseScreen } from './screenAccess.ts'
import { idOf } from './waitingResponses.ts'

export const sandboxManagementActions = [
    'sandboxStatus', 'sandboxPower', 'sandboxCommand', 'botSecretNames', 'sandboxSecrets', 'sandboxVaultRecords',
    'createSandboxSecret', 'rotateSandboxSecret', 'changeSandboxScope', 'changeSandboxBinding',
    'describeSandboxSecret', 'deleteSandboxSecret', 'sandboxSecretHistory',
] as const

export const powerLabels = {
    pause: 'Pause', resume: 'Resume', restart: 'Restart', rebuild: 'Rebuild', 'turn-off': 'Turn off',
}
export type Power = keyof typeof powerLabels

export function powerChoices(status: SandboxStatus): Power[] {
    if (!status.available || !status.hasSandbox) return []
    if (status.state === 'none') return ['rebuild']
    if (status.state !== 'running' && status.state !== 'paused') return []
    return [status.state === 'running' ? 'pause' : 'resume', 'restart', 'rebuild', 'turn-off']
}

export function commandProblem(command: string) {
    if (!command.trim()) return 'Enter a command.'
    if (command.length > 4000) return 'Shorten the command to 4,000 characters.'
    if (/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]|[\ud800-\udfff]/u.test(command)) {
        return 'Remove invalid characters. Tabs and line breaks are allowed.'
    }
}

type Fields = Record<string, unknown>

function check(condition: unknown): asserts condition {
    if (!condition) throw new Error('Invalid sandbox data.')
}
function record(value: unknown): Fields {
    check(value && typeof value === 'object' && !Array.isArray(value))
    return value as Fields
}
function text(value: unknown) {
    check(typeof value === 'string')
    return value
}
function optional(value: unknown) {
    return value == null ? null : text(value)
}
function flag(value: unknown) {
    check(typeof value === 'boolean')
    return value
}
function rows<T>(value: unknown, read: (row: Fields) => T) {
    check(Array.isArray(value))
    return value.map(item => read(record(item)))
}
function modeOf(value: unknown) {
    check(value === 'raw' || value === 'brokered')
    return value
}
function metadata(row: Fields) {
    check(Array.isArray(row.hosts))
    return {
        name: text(row.name), description: text(row.description), mode: modeOf(row.mode),
        hosts: row.hosts.map(text), projectName: optional(row.projectName),
    }
}
function botName(row: Fields) {
    check(row.from === 'bot' || row.from === 'space' || row.from === 'project')
    return { ...metadata(row), from: row.from }
}
function secret(row: Fields) {
    check(row.scope === 'bots' || row.scope === 'project' || row.scope === 'space')
    return {
        ...metadata(row), id: idOf(row.id, 'Choose a secret.'), scope: row.scope,
        allowInQuery: flag(row.allowInQuery), allowInBody: flag(row.allowInBody),
        bots: rows(row.bots, bot => ({ id: idOf(bot.id, 'Choose a bot.'), name: text(bot.name) })),
        projectId: optional(row.projectId), createdAt: text(row.createdAt),
        rotatedAt: optional(row.rotatedAt), lastUsedAt: optional(row.lastUsedAt),
    }
}
function history(row: Fields) {
    return { action: text(row.action), at: text(row.at), actorName: optional(row.actorName) }
}
function vaultRecord(row: Fields) {
    return {
        kind: text(row.kind), hasValue: flag(row.hasValue), isPrivate: flag(row.isPrivate),
        createdAt: text(row.createdAt), lastUsedAt: optional(row.lastUsedAt),
    }
}
export type VaultRecord = ReturnType<typeof vaultRecord>

function output(row: Fields) {
    const code = row.exitStatus
    check(code === null || (typeof code === 'number' && Number.isInteger(code)))
    return {
        exitStatus: code, stdout: text(row.stdout), stderr: text(row.stderr),
        truncated: flag(row.truncated), timedOut: flag(row.timedOut), newSandbox: flag(row.newSandbox),
    }
}
export type CommandResult = ReturnType<typeof output>
export type SecretMetadata = ReturnType<typeof secret>
export type SecretName = ReturnType<typeof botName>
export type SecretEvent = ReturnType<typeof history>

function scopeBody(args: Fields) {
    const scope = args.scope
    check(scope === 'bots' || scope === 'project' || scope === 'space')
    const chosen = { scope, confirmRawMode: args.confirmRawMode === true }
    if (scope === 'project') return { ...chosen, projectId: idOf(args.projectId, 'Choose a project.') }
    if (scope === 'space') return chosen
    check(Array.isArray(args.botIds) && args.botIds.length && args.botIds.length <= 200)
    return { ...chosen, botIds: args.botIds.map(id => idOf(id, 'Choose a bot.')) }
}

function bindingBody(args: Fields) {
    const mode = modeOf(args.mode)
    if (mode === 'raw') {
        check(args.confirmRawMode === true && args.scope !== 'project')
        return { mode, confirmRawMode: true }
    }
    check(Array.isArray(args.hosts) && args.hosts.length && args.hosts.length <= 20)
    return {
        mode, hosts: args.hosts.map(text), allowInBody: args.allowInBody === true,
        allowInQuery: args.allowInQuery === true,
    }
}

function valueBody(args: Fields) {
    const value = text(args.value)
    check(value && value.length <= 16384 && !/[\u0000\ud800-\udfff]/u.test(value))
    return { value }
}

export async function handleSandboxManagement(http: ScopedHttp, role: string, action: string, args: Fields) {
    if (!http.spaceId || (action !== 'botSecretNames' && !canUseScreen(role))) {
        throw new ApiError(403, 'Only owners and admins can manage sandboxes.')
    }
    const base = '/api/spaces/' + encodeURIComponent(http.spaceId)
    const list = base + '/sandbox-secrets'
    const sandbox = () => base + '/bots/' + botIdOf(args) + '/sandbox'
    async function call(method: string, path: string, body?: unknown, expected = 200) {
        const response = await http.request(method, path, body)
        if (response.status !== expected) throw new ApiError(response.status, 'Unexpected sandbox response.')
        return response.value
    }
    try {
        if (action === 'botSecretNames') return rows(await call('GET', sandbox() + '/secrets'), botName)
        if (action === 'sandboxStatus') return readSandboxStatus(await call('GET', sandbox()))
        if (action === 'sandboxPower') {
            const power = text(args.power)
            check(Object.hasOwn(powerLabels, power))
            return readSandboxStatus(await call('POST', sandbox() + '/' + power))
        }
        if (action === 'sandboxCommand') {
            const command = text(args.command)
            check(!commandProblem(command))
            return output(record(await call('POST', sandbox() + '/commands', { command })))
        }
        if (action === 'sandboxVaultRecords') {
            return rows(await call('GET', base + '/secrets'), vaultRecord).filter(item => item.kind === 'SandboxEnvironment')
        }
        if (action === 'sandboxSecrets') return rows(await call('GET', list), secret)
        if (action === 'createSandboxSecret') {
            await call('POST', list, {
                name: text(args.name), description: text(args.description),
                ...scopeBody(args), ...bindingBody(args), ...valueBody(args),
            }, 201)
            return
        }
        const path = list + '/' + idOf(args.secret, 'Choose a secret.')
        if (action === 'sandboxSecretHistory') return rows(await call('GET', path + '/history'), history)
        if (action === 'rotateSandboxSecret') await call('PUT', path + '/value', valueBody(args))
        else if (action === 'changeSandboxScope') await call('PUT', path + '/scope', scopeBody(args))
        else if (action === 'changeSandboxBinding') await call('PUT', path + '/binding', bindingBody(args))
        else if (action === 'describeSandboxSecret') await call('PUT', path + '/description', { description: text(args.description) })
        else if (action === 'deleteSandboxSecret') await call('DELETE', path, undefined, 204)
        else throw new Error('Unknown sandbox action.')
    } catch (error) {
        const status = error instanceof ApiError ? error.status : 0
        if (status === 403) throw new ApiError(status, 'Access denied. Ask a space owner to check your role.')
        if (status === 404) throw new ApiError(status, 'This item is unavailable. Reload to check what changed.')
        if (status === 400 || status === 422) {
            throw new ApiError(status, 'The server refused the change. Check the name, access and server limits.')
        }
        throw new ApiError(status, 'Couldn’t confirm the result. Reload and check before trying again.')
    }
}
