import { ApiError } from './http.ts'
import {
    type BotDefinition,
    type DefinitionEdits,
    type DefinitionLocks,
    type Draft,
    DefinitionProblem,
    StaleDefinition,
    draftFrom,
    editsFromAction,
    previewDefinition,
    readBotDetail,
    readLocks,
    toCrewDefinition,
    validateDefinition,
} from './botDefinition.ts'
import { loadBotDefinition, saveBotDefinition, modelContextFrom, type ScopedHttp } from './botDefinitionHandlers.ts'
import { loadSpaceLocks } from './botEditorHandlers.ts'
import { readBotTool, readBotTools, type CrewTool, type GrantWord } from './botToolGrants.ts'
import {
    SandboxProblem,
    SandboxGrantError,
    botIdOf,
    gitLine,
    grantTargets,
    offeredNetworks,
    readGitAccess,
    readSandboxOptions,
    readSandboxStatus,
    readStagedGrants,
    remainingAfter,
    retiresSandbox,
    sandboxDirty,
    sandboxEditsFromAction,
    screenTools,
    sandboxTools,
    stageTools,
    standingOf,
    validateSandbox,
    type SandboxOptions,
    type StagedGrants,
} from './botSandbox.ts'

export const botSandboxActions = ['sandbox', 'saveSandbox', 'retrySandboxGrants'] as const

export { SandboxGrantError } from './botSandbox.ts'

export async function loadSandboxEditor(http: ScopedHttp, botId: string, locks?: DefinitionLocks) {
    const draft = await loadBotDefinition(http, botId, locks)
    const options = readSandboxOptions(await call(http, 'GET', botPath(http, botId, '/sandbox/options')))
    const tools = await readTools(http, botId)
    const status = await failOpen(async () => readSandboxStatus(await call(http, 'GET', botPath(http, botId, '/sandbox'))))
    const git = await failOpen(async () => readGitAccess(await call(http, 'GET', botPath(http, botId, '/git'))))
    return projectSandbox(draft, options, tools, {}, status, git)
}

export async function saveSandboxEditor(
    http: ScopedHttp,
    input: {
        botId: string
        saved?: BotDefinition
        edits: DefinitionEdits
        staged: StagedGrants
        locks?: DefinitionLocks
        options?: SandboxOptions
        tools?: CrewTool[]
        context?: import('./botModel.ts').ModelContext
    },
) {
    const locks = input.locks
    const current = input.saved
        ? draftFrom(input.saved, locks)
        : await loadBotDefinition(http, input.botId, locks)
    if (current.saved.id !== input.botId) throw new SandboxProblem('The draft belongs to another bot.')
    const options = input.options ?? readSandboxOptions(await call(http, 'GET', botPath(http, input.botId, '/sandbox/options')))
    const problem = validateDefinition(current.saved, input.edits, locks) ?? validateSandbox(current.saved, input.edits, locks, options)
    if (problem) throw new SandboxProblem(problem)
    const tools = input.tools ?? (await readTools(http, input.botId))
    const staged = pruneStaged(tools, input.staged)
    if (Object.keys(staged).length > 0) grantTargets(tools, staged)
    const draft = await saveBotDefinition(http, { saved: current.saved, baseline: current.baseline, edits: input.edits, locks }, input.context)
    const definition = toCrewDefinition(draft)
    if (Object.keys(staged).length === 0) {
        return { definition, applied: [], remaining: {}, dirty: false, retiresSandbox: retiresSandbox(current.saved, input.edits) }
    }
    const applied = await applyStaged(http, input.botId, staged, definition)
    return { definition, applied, remaining: {}, dirty: false, retiresSandbox: retiresSandbox(current.saved, input.edits) }
}

export async function retrySandboxGrants(http: ScopedHttp, botId: string, staged: StagedGrants) {
    if (Object.keys(staged).length === 0) throw new SandboxProblem('There are no remaining grants to retry.')
    const tools = await readTools(http, botId)
    grantTargets(tools, staged)
    const applied = await applyStaged(http, botId, staged, null)
    return { applied, remaining: {}, definitionSaved: true }
}

export async function handleBotSandbox(http: ScopedHttp, action: string, args: Record<string, unknown> = {}) {
    const botId = botIdOf(args)
    const locks = readLocks(args.locks) ?? (await loadSpaceLocks(http))
    if (action === 'sandbox') return loadSandboxEditor(http, botId, locks)
    if (action === 'saveSandbox') {
        if (!args.saved) throw new SandboxProblem('Reload this bot before saving.')
        const saved = readBotDetail(args.saved)
        const edits = mergeEdits(saved, args)
        let staged = readStagedGrants(args.stagedGrants)
        const tools = await readTools(http, botId)
        if (args.allowSandboxTools === true) staged = stageTools(tools, sandboxTools, staged)
        if (args.allowScreenTools === true) staged = stageTools(tools, screenTools, staged)
        return saveSandboxEditor(http, { botId, saved, edits, staged, locks, tools, context: modelContextFrom(args, locks) })
    }
    if (action === 'retrySandboxGrants') {
        return retrySandboxGrants(http, botId, readStagedGrants(args.stagedGrants ?? args.remaining))
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

function mergeEdits(saved: BotDefinition, args: Record<string, unknown>): DefinitionEdits {
    const sandbox = sandboxEditsFromAction(args, saved)
    const rest = editsFromAction(args)
    // The Model section can change the reader in the same draft as the sandbox settings.
    if (sandbox.sandboxSettings && rest.sandboxSettings && 'screenReader' in rest.sandboxSettings) {
        sandbox.sandboxSettings.screenReader = rest.sandboxSettings.screenReader
    }
    return { ...rest, ...sandbox }
}

function projectSandbox(
    draft: Draft,
    options: SandboxOptions,
    tools: CrewTool[],
    staged: StagedGrants,
    status: ReturnType<typeof readSandboxStatus> | null,
    git: ReturnType<typeof readGitAccess> | null,
) {
    const bot = previewDefinition(draft.saved, draft.edits)
    return {
        botId: bot.id,
        definition: toCrewDefinition(draft),
        policy: bot.sandboxPolicy,
        settings: bot.sandboxSettings,
        sharedWith: bot.sandboxSharedWith,
        options,
        locks: draft.locks,
        tools,
        stagedGrants: staged,
        sandboxTools: standingOf(tools, sandboxTools, staged),
        screenTools: standingOf(tools, screenTools, staged),
        status,
        git,
        gitLine: git ? gitLine(git) : null,
        dirty: sandboxDirty(draft.saved, draft.edits, staged),
        settingsShown: bot.sandboxPolicy !== 'none',
        sharingShown: bot.sandboxPolicy === 'named',
        hostsShown: bot.sandboxSettings.network === 'allowlist',
        networks: offeredNetworks(options, bot.sandboxSettings.network),
        desktopShown: options.desktop || bot.sandboxSettings.desktop,
        openNetworkKept: bot.sandboxSettings.network === 'open' && !options.openNetwork,
        desktopKept: bot.sandboxSettings.desktop && !options.desktop,
        size: bot.sandboxSettings.size,
        cpu: bot.sandboxSettings.cpu,
        memoryMb: bot.sandboxSettings.memoryMb,
    }
}

async function applyStaged(
    http: ScopedHttp,
    botId: string,
    staged: StagedGrants,
    definition: ReturnType<typeof toCrewDefinition> | null,
) {
    const applied: { toolId: string; grant: GrantWord }[] = []
    let tools: CrewTool[]
    let targets: ReturnType<typeof grantTargets>
    try {
        tools = await readTools(http, botId)
        targets = grantTargets(tools, staged)
    } catch (error) {
        if (!definition) throw error
        throw new SandboxGrantError(
            'Bot saved. Could not verify pending grants. ' + (error instanceof Error ? error.message : ''),
            error instanceof ApiError ? error.status : 0, [], staged, definition,
        )
    }
    for (const target of targets) {
        const current = tools.find((tool) => tool.toolId === target.toolId)
        if (current && current.grant === target.grant) {
            applied.push(target)
            continue
        }
        try {
            const changed = readBotTool(
                await call(http, 'PUT', botPath(http, botId, `/tools/${encodeURIComponent(target.toolId)}`), { grant: target.grant }),
            )
            applied.push({ toolId: changed.toolId, grant: changed.grant as GrantWord })
        } catch (error) {
            const remaining = remainingAfter(staged, applied)
            const status = error instanceof ApiError ? error.status : 0
            const detail = error instanceof Error ? error.message : 'Couldn’t connect. Try again.'
            const saved = definition !== null
            throw new SandboxGrantError(
                saved
                    ? `The bot's sandbox settings were saved. Some tool grants did not apply. ${detail} Retry to finish the remaining grants.`
                    : `Some tool grants did not apply. ${detail} Retry to finish the remaining grants.`,
                status,
                applied,
                remaining,
                definition,
            )
        }
    }
    return applied
}

function pruneStaged(tools: CrewTool[], staged: StagedGrants): StagedGrants {
    const next: StagedGrants = {}
    const byId = new Map(tools.map((tool) => [tool.toolId, tool]))
    for (const [toolId, grant] of Object.entries(staged)) {
        const tool = byId.get(toolId)
        if (!tool) throw new SandboxProblem('That tool is gone.')
        if (tool.grant === grant) continue
        next[toolId] = grant
    }
    return next
}

async function readTools(http: ScopedHttp, botId: string): Promise<CrewTool[]> {
    return readBotTools(await call(http, 'GET', botPath(http, botId, '/tools')))
}

async function failOpen<T>(read: () => Promise<T>): Promise<T | null> {
    try {
        return await read()
    } catch (error) {
        if (error instanceof ApiError || error instanceof TypeError || error instanceof SandboxProblem) return null
        if (error instanceof Error && error.message === 'Couldn’t connect. Try again.') return null
        throw error
    }
}

async function call(http: ScopedHttp, method: string, path: string, body?: unknown): Promise<unknown> {
    if (!http.spaceId) throw new Error('Choose a space first.')
    try {
        const result = await http.request(method, path, body)
        if (result.status === 0 || result.status >= 400) {
            throw new ApiError(result.status, `The server refused the request (${result.status}).`)
        }
        return result.value
    } catch (error) {
        if (error instanceof TypeError) throw new ApiError(0, error.message)
        throw error
    }
}

function botPath(http: ScopedHttp, botId: string, rest: string): string {
    return `/api/spaces/${encodeURIComponent(http.spaceId)}/bots/${encodeURIComponent(botId)}${rest}`
}

export { SandboxProblem, StaleDefinition, DefinitionProblem }
