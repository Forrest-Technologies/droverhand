import { answerBody, validId } from './agentCards.ts'
import { deviceZone } from './routineSchedule.ts'
import { handleSandboxManagement } from './sandboxManagementHandlers.ts'
import type { Registration, PasswordReset, PasswordChange } from './accountAccess.ts'
import { handleBotRoutines } from './botRoutinesHandlers.ts'
import { handleBotInitiative } from './botInitiativeHandlers.ts'
import { handleBotRules } from './botRulesHandlers.ts'
import { handleBotVoice } from './botVoiceHandlers.ts'
import { createFileSharing, type ShareHost } from './fileSharing.ts'
import { createBoundedAttachmentFetch, type AttachmentPlatformFetch } from './attachmentFetch.ts'
import { createAttachmentGateway } from './sessionGateway.ts'
import {
    createAttachmentHandlers,
    type AttachmentFetch,
    type DownloadedAttachment,
    type HtmlPreview,
} from './attachmentHandlers.ts'
import {
    isPickProblem,
    resolveAttachmentHandle,
    type HostFileOperations,
} from './attachmentHost.ts'
import { handleBotDefinition } from './botDefinitionHandlers.ts'
import { handleBotEditor } from './botEditorHandlers.ts'
import { handleBotSandbox, SandboxGrantError } from './botSandboxHandlers.ts'
import { createSandboxTerminals, type SandboxTerminalNative } from './sandboxTerminalTransport.ts'
import { handleBotModelFallbacks } from './botModelFallbacksHandlers.ts'
import { handleBotToolGrant } from './botToolGrantHandlers.ts'
import { handleBotLifecycle } from './botLifecycleHandlers.ts'
import { createBotTransferHandlers } from './botTransferHandlers.ts'
import { handleMemory } from './memoryHandlers.ts'
import { handleSharedMemory } from './sharedMemoryHandlers.ts'
import { handleDreams } from './dreamHandlers.ts'
import {
    createProjectFileHandlers,
    handleProjects,
} from './projectHandlers.ts'
import { createProjectRemovalHandlers } from './projectRemovalHandlers.ts'
import { handleConversation } from './conversationHandlers.ts'
import { handleContext, shortenWaitMs } from './contextHandlers.ts'
import { handleRecentSearches } from './recentSearchHandlers.ts'
import { exportConversation } from './conversationExport.ts'
import { createChatTyping, handleTyping } from './chatTyping.ts'
import { handleToolConnections } from './toolConnectionHandlers.ts'
import { handleStarterTemplates } from './starterTemplateHandlers.ts'
import { handleGitConnections } from './gitConnectionHandlers.ts'
import { handleCatalogRefresh } from './catalogRefreshHandlers.ts'
import { handleCatalogSettings } from './catalogSettingsHandlers.ts'
import { handleModelConnections } from './modelConnectionHandlers.ts'
import { handleDecisionModel } from './decisionModelHandlers.ts'
import { handleChatsModel } from './chatsModelHandlers.ts'
import { handleFileStorage } from './fileStorageHandlers.ts'
import { handleMemoryModels } from './memoryModelsHandlers.ts'
import { handleBotDefaults } from './botDefaultsHandlers.ts'
import { handleCrewUsage } from './crewUsageHandlers.ts'
import { handleExchanges } from './exchangeHandlers.ts'
import { handleLibrary } from './libraryHandlers.ts'
import { handlePages } from './pagesHandlers.ts'
import { handleReplyStyle } from './accountStyleHandlers.ts'
import { handlePrivateInput } from './privateInput.ts'
import { handleRunDetail } from './runDetailHandlers.ts'
import { handleWaitingResponse } from './waitingResponseHandlers.ts'
import { createScreenAccess } from './screenAccessHandlers.ts'
import { readComputerScreen } from './computerScreenHandlers.ts'
import { createSandboxLiveScreen } from './sandboxLiveScreenHandlers.ts'
import type { LiveScreenConnect } from './sandboxLiveScreen.ts'
import type { LiveScreenSocketNative } from './liveScreenSocket.ts'
import { handleConversationModel } from './conversationModelHandlers.ts'
import { handleThread } from './threadHandlers.ts'
import { handleTurnActions } from './turnActionHandlers.ts'
import { handleSpaceInstructions } from './spaceInstructionsHandlers.ts'
import { handleSpaceRules } from './spaceRulesHandlers.ts'
import { handleVoiceOptions } from './voiceOptionsHandlers.ts'
import { handleVoiceSettings } from './voiceSettingsHandlers.ts'
import { createSpeechControls, type SpeechHost } from './speechControls.ts'
import { handleSpeech } from './speechHandlers.ts'
import { handlePhoneConnections } from './phoneConnectionHandlers.ts'
import { handleConnectors } from './connectorHandlers.ts'
import { handleBotNotify } from './botNotifyHandlers.ts'
import { downloadSkill, handleSkills } from './skillHandlers.ts'
import { createKnowledgeImport, exportKnowledge, handleKnowledge, readKnowledgeView } from './knowledgeHandlers.ts'
import { createSkillFileImport } from './skillImportFile.ts'
import { createExtensionHandlers } from './extensionHandlers.ts'
import { handleChatCards } from './chatCardHandlers.ts'
import { validateStatusTargetArgs } from './systemStatus.ts'
import { handleSystemStatus, type StatusHttp } from './systemStatusHandlers.ts'
import { createPictureHandlers } from './pictureHandlers.ts'
import { createBotPictureOptionsHandlers } from './botPictureOptionsHandlers.ts'
import {
    unavailableCallRuntime,
    type CallHostFactory,
    type CallRuntime,
    type CallStatus,
} from './callHandlers.ts'
import type { Activity, Bot, History, Message, Params, Signal, Thread } from './client.ts'
import { createConversationDraft, matchingSend, sendDigest, uncertainSend } from './conversationDraft.ts'
import { createLocalStore, type LocalScope } from './localScope.ts'
import { createRunWatch } from './runWatch.ts'
import { parseOrigin } from './origin.ts'
import {
    createExpoPush,
    createUnifiedPush,
    createWebPush,
    type ExpoPushOptions,
    type ExpoPushState,
    type UnifiedPushHost,
    type UnifiedPushOptionsResult,
    type WebPushHost,
    type WebPushState,
} from './push/index.ts'
import { isUuid } from './chatCards.ts'
import {
    notificationTapDismissed,
    notificationTapOpens,
    type NotificationOpen,
    type NotificationState,
    type UnifiedPushOptionsState,
} from './pushHandlers.ts'
import { builtinThemes } from './palette.ts'
import { ApiError, isAbort } from './http.ts'
import { createRunStatus, usableRunStatusNative, type RunStatusNative } from './runStatus.ts'
import { readRunStatusNative } from './runStatusHost.ts'
import { createSession, type ClientOptions, type WireSession } from './session.ts'
import { followRun, followSignals, type RunEnvelope } from './sse.ts'
import {
    activityOf,
    appearanceBody,
    applyRunEvent,
    messagePageLimit,
    projectAppearance,
    projectBots,
    projectHistory,
    projectMessage,
    projectPerson,
    projectSpaceThemes,
    projectThread,
    projectThreads,
    type AccountAppearance,
    type SpaceThemeFile,
} from './view.ts'

export type WatchEnd = { status: string; reason?: string }

export type SendInput = {
    answer?: unknown
    text?: string
    whenBusy?: string
    fileIds?: string[]
    quoteId?: string
    references?: { kind: 'skill' | 'bot'; id: string; start: number; length: number }[]
}

export type PushHostOptions = Pick<ExpoPushOptions, 'configured' | 'readToken' | 'createInstallationId' | 'createPreviewKey'> & {
    requestPermission?: () => Promise<void>
    readNativeStatus?: () => Promise<{ available: boolean; permission: string; reason: string }>
    readPendingWake?: () => Promise<unknown>
    clearPendingWake?: () => Promise<void>
}

export type DroverClientOptions = ClientOptions & {
    sleep?: (ms: number, signal: AbortSignal) => Promise<void>
    /** Silence before a stream reconnects. Defaults to three 15-second heartbeats. */
    idleMs?: number
    push?: PushHostOptions
    /** Optional UnifiedPush host. Omit on every non-Android device. Never registers at launch. */
    unifiedPush?: UnifiedPushHost
    /** Browser Web Push host. Omit to use the page Push API. Never registers a worker. */
    webPush?: WebPushHost
    files?: HostFileOperations
    sharing?: ShareHost
    attachmentFetch?: AttachmentFetch
    speech?: SpeechHost
    call?: CallHostFactory
    /** Optional native active-run surface. Omit to read `DroverRunStatus` when the host provides it. */
    runStatus?: RunStatusNative | null
    /** For an app that keeps running and shows its own notifications, so it has no push registration. */
    ownAlerts?: OwnAlerts
    /** Device live-screen socket. Browser uses the page WebSocket and its cookies. */
    liveScreenConnect?: LiveScreenConnect
    liveScreenSocket?: LiveScreenSocketNative
    /** Authenticated device socket for a sandbox terminal. Omit to discover `DroverSocket`. */
    terminalNative?: SandboxTerminalNative | null
}

export type OwnAlerts = {
    /** Whether the person turned notifications on. */
    on(): boolean
    /** Calls back after that choice changed. */
    changes(listener: () => void): void
}

const pushUnconfigured = 'This app cannot turn notifications on yet.'
const pushPermissionNeeded = 'Allow notifications before registering this device.'
const switchOffFirst = 'Turn off notifications before choosing another delivery method.'
const unifiedUnavailable = 'UnifiedPush is not available on this host.'

export function createDroverClient(options: DroverClientOptions) {
    const session = createSession(options)
    const webPush = options.mode === 'browser' ? createWebPush({ session, host: options.webPush }) : undefined
    const expoPush = options.store && options.mode === 'device'
        ? createExpoPush({ configured: false, readToken: async () => null, ...options.push, session, store: options.store })
        : undefined
    const unifiedPush = options.store && options.mode === 'device' && options.unifiedPush
        ? createUnifiedPush({ session, store: options.store, host: options.unifiedPush })
        : undefined
    const push = webPush ?? expoPush
    const runStatus = createRunStatus({
        session,
        native: () =>
            options.runStatus === undefined ? readRunStatusNative() : usableRunStatusNative(options.runStatus),
        async consented() {
            try {
                if (options.ownAlerts) return options.ownAlerts.on()
                if (unifiedPush && (await unifiedPush.consented())) return (await unifiedPush.state()).status === 'on'
                if (!push) return false
                return (await push.state()).status === 'on'
            } catch {
                return false
            }
        },
        async botOf(runId: string) {
            if (!session.spaceId || !isUuid(runId)) return undefined
            try {
                const result = await session.request(
                    'GET',
                    `/api/spaces/${encodeURIComponent(session.spaceId)}/runs/${encodeURIComponent(runId)}`,
                )
                const record = result.value
                if (!record || typeof record !== 'object' || Array.isArray(record)) return undefined
                const botId = (record as { botId?: unknown }).botId
                return typeof botId === 'string' && isUuid(botId) ? botId : undefined
            } catch {
                return undefined
            }
        },
        async notifies(botId: string) {
            if (botId === session.spaceId) return true
            const setting = await handleBotNotify(scopedHttp(), 'botNotify', { bot: botId })
            return setting.notifies
        },
    })
    options.ownAlerts?.changes(() => void runStatus.consentChanged())
    const local = createLocalStore(options.store)
    const drafts = createConversationDraft({
        read: (scope, kind, stamp) => local.read(scope, kind, stamp),
        write: (scope, kind, text, stamp) => local.write(scope, kind, text, stamp),
    })
    const uncertain = 'Reload the conversation to check whether the message was sent.'
    const watches = createRunWatch()
    const sending = new Map<string, Promise<unknown>>()
    const typing = createChatTyping(options.store)
    const filesGateway = createAttachmentGateway(session, {
        fetch: options.attachmentFetch ?? createBoundedAttachmentFetch(platformFetch(options.fetch)),
        timeoutMs: options.timeoutMs,
    })
    const attachments = createAttachmentHandlers(filesGateway, options.files, options.mode === 'browser')
    const screen = createScreenAccess(session, filesGateway)
    const liveScreen = createSandboxLiveScreen(session, options.liveScreenConnect, options.liveScreenSocket)
    const terminals = createSandboxTerminals({
        session,
        native: options.terminalNative,
        timeoutMs: options.timeoutMs,
    })
    const pictures = createPictureHandlers(filesGateway, options.files)
    const botPictureOptions = createBotPictureOptionsHandlers(filesGateway, {
        stage: (scope, botId, picture) => pictures.stagePortrait(scope, botId, picture),
        clearBot: (botId) => pictures.clearStagedBot(botId),
    })
    const projectFiles = createProjectFileHandlers(filesGateway, options.files)
    const projectRemoval = createProjectRemovalHandlers(filesGateway, options.files)
    const botTransfer = createBotTransferHandlers(filesGateway, scopedHttp, options.files)
    const extensions = createExtensionHandlers(filesGateway, scopedHttp, options.files)
    const skillFiles = createSkillFileImport(filesGateway, options.files)
    const knowledgeImport = createKnowledgeImport(filesGateway, options.files)
    const controls = options.speech && createSpeechControls(options.speech(session))
    const calls: CallRuntime = options.call?.create(session) ?? unavailableCallRuntime()
    let speechCall: { thread: string } | undefined
    const inboxListeners = new Map<AbortSignal, (signal: Signal) => void>()
    const subscriptions = new Map<number, AbortController>()
    session.onReset(() => {
        for (const controller of subscriptions.values()) controller.abort()
        subscriptions.clear()
        watches.clear()
        speechCall = undefined
        controls?.stop()
        controls?.call(false)
        calls.close()
        terminals.closeAll()
    })

    function spacePath(rest = ''): string {
        const space = session.spaceId
        if (!space) throw new Error('Choose a space first.')
        return `/api/spaces/${encodeURIComponent(space)}${rest}`
    }

    async function saveWithPortrait(action: string, args: Record<string, unknown>) {
        const prepared = await pictures.prepareSave(args)
        try {
            const save = action === 'saveSandbox' ? handleBotSandbox : handleBotDefinition
            const saved = await save(scopedHttp(), action, prepared.args)
            pictures.keepSave(prepared)
            if (prepared.uploaded || prepared.previousFile) {
                botPictureOptions.clearBot(prepared.uploaded?.botId ?? (typeof args.bot === 'string' ? args.bot : null))
            }
            return saved
        } catch (error) {
            if (error instanceof SandboxGrantError && error.definitionSaved) {
                pictures.keepSave(prepared)
                if (prepared.uploaded || prepared.previousFile) {
                    botPictureOptions.clearBot(prepared.uploaded?.botId ?? (typeof args.bot === 'string' ? args.bot : null))
                }
            }
            else await pictures.rollbackSave(prepared)
            throw error
        }
    }

    async function enter(authenticate: () => Promise<WireSession>) {
        const previous = session.person
        const current = session.origin
        const signed = await authenticate()
        if (current && previous && previous.userId !== signed.userId) await local.forget(current, previous.userId)
        if (unifiedPush && (await unifiedPush.consented().catch(() => false))) await unifiedPush.sync().catch(() => {})
        else if (push) await push.sync().catch(() => {})
        return projectPerson(signed)
    }

    return {
        push,
        controls,
        sharing: options.sharing && createFileSharing(options.sharing, filesGateway, attachments),
        async bindForAuth(address: string, email?: string) {
            const next = parseOrigin(address)
            const prior = session.person
            if (prior && (next !== session.origin || (email && email.trim() !== prior.email))) {
                if (unifiedPush) await unifiedPush.leave()
                if (push) await push.leave()
            }
            session.bind(next)
        },
        async botDefinition(action: string, args: Record<string, unknown>) {
            if (action !== 'updateBot') return handleBotDefinition(scopedHttp(), action, args)
            return saveWithPortrait(action, args)
        },
        picture(args: Record<string, unknown>) {
            return pictures.picture(args)
        },
        choosePortrait(args: Record<string, unknown> = {}) {
            return pictures.choosePortrait(args)
        },
        botPictureOptions(action: string, args: Record<string, unknown> = {}) {
            return botPictureOptions.handle(action, args)
        },
        async botEditor(action: string, args: Record<string, unknown>) {
            return handleBotEditor(scopedHttp(), action, args)
        },
        async sandboxManagement(action: string, args: Record<string, unknown>) {
            const http = scopedHttp()
            const role = session.person?.spaces.find(space => space.id === http.spaceId)?.role ?? ''
            if (action === 'sandboxPower' || action === 'sandboxCommand') screen.revoke()
            return handleSandboxManagement(http, role, action, args)
        },
        async botSandbox(action: string, args: Record<string, unknown>) {
            if (action === 'saveSandbox') return saveWithPortrait(action, args)
            return handleBotSandbox(scopedHttp(), action, args)
        },
        async sandboxTerminal(args: Record<string, unknown>) {
            const check = holdSession()
            if (typeof args.onData !== 'function' || typeof args.onClose !== 'function') {
                throw new Error('The terminal could not be opened.')
            }
            const signal = args.signal
            if (!signal || typeof signal !== 'object' || typeof (signal as AbortSignal).aborted !== 'boolean') {
                throw new Error('The terminal could not be opened.')
            }
            const opened = await terminals.open({
                bot: typeof args.bot === 'string' ? args.bot : '',
                onData: args.onData as (text: string) => void,
                onClose: args.onClose as (problem?: string) => void,
                signal: signal as AbortSignal,
            })
            try {
                check()
            } catch (error) {
                opened.close()
                throw error
            }
            return opened
        },
        async botModelFallbacks(action: string, args: Record<string, unknown>) {
            return handleBotModelFallbacks(scopedHttp(), action, args)
        },
        async botToolGrant(action: string, args: Record<string, unknown>) {
            return handleBotToolGrant(scopedHttp(), action, args)
        },
        async botLifecycle(action: string, args: Record<string, unknown>) {
            return handleBotLifecycle(scopedHttp(), action, args)
        },
        async botTransfer(action: string, args: Record<string, unknown> = {}) {
            return botTransfer.handle(action, args)
        },
        async botVoice(action: string, args: Record<string, unknown> = {}) {
            return handleBotVoice(scopedHttp(), action, args)
        },
        async botRules(action: string, args: Record<string, unknown>) {
            return handleBotRules(scopedHttp(), action, args)
        },
        async spaceRules(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleSpaceRules(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async botInitiative(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleBotInitiative(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async botRoutines(action: string, args: Record<string, unknown>) {
            return handleBotRoutines(scopedHttp(), action, args)
        },
        async botMemory(action: string, args: Record<string, unknown>) {
            return handleMemory(scopedHttp(), action, args)
        },
        async sharedMemory(action: string, args: Record<string, unknown>) {
            const generation = session.generation
            try {
                return await handleSharedMemory(scopedHttp(), options.files, action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async dreams(action: string, args: Record<string, unknown>) {
            const generation = session.generation
            try {
                return await handleDreams(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async toolConnections(action: string, args: Record<string, unknown> = {}) {
            return handleToolConnections(scopedHttp(), action, args)
        },
        async starterTemplates(action: string, args: Record<string, unknown> = {}) {
            return handleStarterTemplates(scopedHttp(), action, args)
        },
        async gitConnections(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleGitConnections(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async catalogRefresh(action: string, args: Record<string, unknown> = {}) {
            return handleCatalogRefresh(scopedHttp(), action, args)
        },
        async catalogSettings(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleCatalogSettings(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async modelConnections(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleModelConnections(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async decisionModel(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleDecisionModel(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async memoryModels(action: string, args: Record<string, unknown> = {}) {
            return handleMemoryModels(scopedHttp(), action, args)
        },
        async fileStorage(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleFileStorage(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async chatsModel(action: string, args: Record<string, unknown> = {}) {
            return handleChatsModel(scopedHttp(), action, args)
        },
        async botDefaults(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleBotDefaults(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async crewUsage(action: string, args: Record<string, unknown> = {}) {
            return handleCrewUsage(scopedHttp(), action, args)
        },
        async exchanges(action: string, args: Record<string, unknown> = {}) {
            return handleExchanges(scopedHttp(), action, args)
        },
        async library(action: string, args: Record<string, unknown> = {}) {
            return handleLibrary(scopedHttp(), action, args)
        },
        async pages(action: string, args: Record<string, unknown> = {}) {
            return handlePages(scopedHttp(), action, args)
        },
        async spaceInstructions(action: string, args: Record<string, unknown> = {}) {
            return handleSpaceInstructions(scopedHttp(), action, args)
        },
        async replyStyle(action: string, args: Record<string, unknown> = {}) {
            return handleReplyStyle(scopedHttp(), action, args)
        },
        async voiceOptions(action: string) {
            return handleVoiceOptions(scopedHttp(), action)
        },
        async voiceSettings(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleVoiceSettings(scopedHttp(), filesGateway, action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async speech(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleSpeech(filesGateway, action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async phoneConnections(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handlePhoneConnections(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async connectors(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleConnectors(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async skills(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                if (action === 'downloadSkill') return await downloadSkill(filesGateway, options.files, args)
                if (skillFiles.takes(action, args)) return await skillFiles.handle(action, args)
                return await handleSkills(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async knowledge(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                if (action === 'exportKnowledge') return await exportKnowledge(filesGateway, options.files, args)
                if (action === 'reviewKnowledgeImport') return await knowledgeImport.review(args)
                if (action === 'importKnowledge') return await knowledgeImport.keep(args)
                if (action === 'knowledgeView') {
                    if (args.keep === undefined) return readKnowledgeView(await this.readLocal('knowledge', 'view'))
                    return await this.writeLocal('knowledge', 'view', JSON.stringify(args.keep))
                }
                return await handleKnowledge(scopedHttp(), session.person?.userId ?? '', action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async botNotify(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                const setting = await handleBotNotify(scopedHttp(), action, args)
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                if (action === 'setBotNotify' && typeof args.bot === 'string') {
                    await runStatus.botNotifyChanged(args.bot, setting.notifies)
                }
                return setting
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async extensions(action: string, args: Record<string, unknown> = {}) {
            return extensions.handle(action, args)
        },
        async chatCards(action: string, args: Record<string, unknown> = {}) {
            const generation = session.generation
            try {
                return await handleChatCards(scopedHttp(), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        async systemStatus(action: string, args: Record<string, unknown> = {}) {
            if (action !== 'policyStatus' && action !== 'spaceStatus') {
                throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
            }
            const initialOrigin = session.origin
            const person = session.person
            if (!person || !initialOrigin) throw new Error('Sign in before continuing.')
            validateStatusTargetArgs(args, initialOrigin)
            const { account, space } = args
            if (action === 'policyStatus' && space === undefined) {
                if (typeof account !== 'string' || !account.trim()) {
                    throw new Error('Choose an account first.')
                }
                if (account !== person.email && account !== person.userId) {
                    throw new Error('This request belongs to another account.')
                }
            } else {
                if (typeof account !== 'string' || !account.trim() || typeof space !== 'string' || !space.trim()) {
                    throw new Error('Choose an account and a space first.')
                }
                if (session.spaceId && session.spaceId !== space) {
                    throw new Error('This request belongs to another space.')
                }
                session.useSpace(account, space)
            }
            const check = holdSession()
            const http: StatusHttp = { spaceId: session.spaceId, request: session.request }
            try {
                return await handleSystemStatus(http, action)
            } finally {
                check()
            }
        },
        async privateInput(action: string, args: Record<string, unknown>) {
            if (!session.origin?.startsWith('https://')) throw new Error('Private input requires HTTPS.')
            return handlePrivateInput(scopedHttp(), action, args)
        },
        async runDetail(action: string, args: Record<string, unknown>) {
            return handleRunDetail(scopedHttp(), action, args)
        },
        async waitingResponse(action: string, args: Record<string, unknown>) {
            // A screen handed back is the bot's again: input aimed at an earlier picture stops here.
            if (action === 'handBack') screen.revoke()
            return handleWaitingResponse(scopedHttp(), action, args)
        },
        async screenAccess(action: string, args: Record<string, unknown>) {
            if (action === 'screenStatus') return screen.status(args)
            if (action === 'screenFrame') return screen.frame(args)
            return screen.input(args)
        },
        computerScreen(args: Record<string, unknown>) {
            return readComputerScreen(filesGateway, args)
        },
        sandboxLiveScreen(args: Record<string, unknown>) {
            return liveScreen.open(args)
        },
        async threadAction(action: string, args: Record<string, unknown>) {
            return handleThread(scopedHttp(), action, args)
        },
        async conversationModel(action: string, args: Record<string, unknown>) {
            return handleConversationModel(scopedHttp(), action, args)
        },
        async turnAction(action: string, args: Record<string, unknown>) {
            return handleTurnActions(scopedHttp(), action, args, session.person?.userId ?? '')
        },
        async projects(action: string, args: Record<string, unknown> = {}) {
            if (action === 'uploadProjectFile') return projectFiles.upload(args)
            return handleProjects(scopedHttp(), action, args)
        },
        async projectRemoval(action: string, args: Record<string, unknown> = {}) {
            return projectRemoval.handle(action, args)
        },
        async conversation(action: string, args: Record<string, unknown>) {
            return handleConversation(scopedHttp(), action, args)
        },
        async recentSearches(action: string, args: Record<string, unknown>) {
            return handleRecentSearches(scopedHttp(), action, args)
        },
        async context(action: string, args: Record<string, unknown>) {
            const generation = session.generation
            try {
                return await handleContext(scopedHttp(action === 'shortenContext' ? shortenWaitMs : undefined), action, args)
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                throw error
            }
        },
        exportConversation(args: Record<string, unknown>) {
            return exportConversation(filesGateway, options.files, args)
        },
        typing(args: Record<string, unknown> = {}) {
            return handleTyping(typing, session.person?.userId ?? null, args)
        },
        bind: (address: string) => session.bind(address),
        useSpace: (account: string, space: string) => session.useSpace(account, space),
        callStatus(thread: string): CallStatus {
            return calls.status(thread)
        },
        async startCall(thread: string, video: boolean): Promise<CallStatus> {
            const current = { thread }
            speechCall = current
            controls?.call(true)
            let active = false
            try {
                const result = await calls.start(thread, video)
                active = !!result.view && result.view.phase !== 'idle'
                return result
            } finally {
                if (speechCall === current && !active) {
                    speechCall = undefined
                    controls?.call(false)
                }
            }
        },
        muteCall(thread: string, muted: boolean): CallStatus {
            return calls.mute(thread, muted)
        },
        videoCall(thread: string, on: boolean): CallStatus {
            return calls.video(thread, on)
        },
        endCall(thread: string): CallStatus {
            const result = calls.end(thread)
            if (speechCall?.thread === thread) {
                speechCall = undefined
                controls?.call(false)
            }
            return result
        },
        origin: () => session.address(),
        registrationStatus: (address: string) => session.registrationStatus(address),
        startRegistration: (address: string, email: string) => session.startRegistration(address, email),
        register: (address: string, body: Registration) => enter(() => session.register(address, body)),
        requestPasswordReset: (address: string, email: string) => session.requestPasswordReset(address, email),
        async resetPassword(address: string, body: PasswordReset) {
            const signed = await session.resetPassword(address, body)
            if (signed) await syncActivePush()
            return signed ? projectPerson(signed) : null
        },
        changePassword: (body: PasswordChange) => session.changePassword(body),
        checkServer: (address: string) => session.checkServer(address),
        setupStatus: (address: string) => session.setupStatus(address),
        signIn: (email: string, password: string) => enter(() => session.signIn(email, password)),
        createFirstAccount: (email: string, displayName: string, password: string, setupCode: string | null) =>
            enter(() => session.createFirstAccount(email, displayName, password, setupCode)),
        restore: async () => {
            const signed = await session.restore()
            if (signed) await syncActivePush()
            return signed ? projectPerson(signed) : null
        },
        chosenSpace: () => session.spaceId,
        async notificationState(): Promise<NotificationState> {
            if (await unifiedActive()) return unifiedNotificationState()
            if (!push) return { status: 'unconfigured', problem: pushUnconfigured }
            return withNative(push.state())
        },
        async enableNotifications(): Promise<NotificationState> {
            if (await unifiedActive()) {
                const current = await unifiedNotificationState()
                return { ...current, problem: switchOffFirst }
            }
            if (!push) return { status: 'unconfigured', problem: pushUnconfigured }
            const generation = session.generation
            const current = await push.state()
            if (session.generation !== generation) throw new Error('The session changed. Try again.')
            if (current.status === 'unconfigured' || current.status === 'signed-out') return withNative(current)
            if (webPush) {
                const enabled = await withNative(webPush.enable())
                await runStatus.consentChanged()
                return enabled
            }
            if (!options.push?.requestPermission) {
                return withNative({ status: current.status === 'on' ? 'on' : 'off', problem: pushPermissionNeeded })
            }
            try {
                await options.push.requestPermission()
            } catch (error) {
                if (session.generation !== generation) throw new Error('The session changed. Try again.')
                const problem = error instanceof Error ? error.message : pushPermissionNeeded
                return withNative({ ...current, problem })
            }
            if (session.generation !== generation) throw new Error('The session changed. Try again.')
            const enabled = await withNative(push.enable())
            await runStatus.consentChanged()
            return enabled
        },
        async disableNotifications(): Promise<NotificationState> {
            if (await unifiedActive()) {
                const disabled = await unifiedPush!.disable()
                await runStatus.consentChanged()
                return disabled
            }
            if (!push) return { status: 'unconfigured', problem: pushUnconfigured }
            const disabled = await withNative(push.disable())
            await runStatus.consentChanged()
            return disabled
        },
        async unifiedPushOptions(): Promise<UnifiedPushOptionsState> {
            if (!unifiedPush) return { distributors: [], problem: unifiedUnavailable }
            const result = await unifiedPush.options()
            return projectUnifiedOptions(result)
        },
        async enableUnifiedPush(distributor: string): Promise<NotificationState> {
            if (!unifiedPush) return { status: 'unconfigured', problem: unifiedUnavailable, available: false, permission: 'unavailable' }
            if (push && (await push.state()).status === 'on') {
                const current = await withNative(push.state())
                return { ...current, problem: switchOffFirst }
            }
            const enabled = await unifiedPush.enable(distributor)
            await runStatus.consentChanged()
            return enabled
        },
        async syncNotifications(): Promise<NotificationState> {
            if (await unifiedActive()) return unifiedPush!.sync()
            if (!push) return { status: 'unconfigured', problem: pushUnconfigured }
            return withNative(await push.sync())
        },
        async rotateNotifications(): Promise<NotificationState> {
            if (await unifiedActive()) return unifiedPush!.sync()
            if (!push) return { status: 'unconfigured', problem: pushUnconfigured }
            // Read the device token inside the same owner-bound queue as registration.
            return withNative(await push.sync())
        },
        async openNotification(data?: unknown, action?: unknown): Promise<NotificationOpen> {
            if (notificationTapDismissed(action) || !notificationTapOpens(action)) {
                if (options.push?.clearPendingWake) await options.push.clearPendingWake().catch(() => {})
                return { refreshInbox: false }
            }
            const unifiedPending = data === undefined && unifiedPush ? await options.unifiedPush?.readPendingWake().catch(() => undefined) : undefined
            const payload = data === undefined
                ? unifiedPending && typeof unifiedPending === 'object' && Object.keys(unifiedPending as object).length > 0
                    ? unifiedPending
                    : options.push?.readPendingWake
                      ? await options.push.readPendingWake()
                      : data
                : data
            if (unifiedPush && (await unifiedActive()) && payload && typeof payload === 'object' && 'thread' in (payload as object)) {
                const signedIn = Boolean(session.person)
                if (!signedIn) return { refreshInbox: false }
                const allowed = await unifiedPush.authorize(payload)
                if (!allowed) {
                    await options.unifiedPush?.clearPendingWake().catch(() => {})
                    return { refreshInbox: false }
                }
                await runStatus.pushArrived()
                if (!session.spaceId) return { refreshInbox: true }
                if (inboxListeners.size) {
                    for (const listener of inboxListeners.values()) listener({ kind: 'thread.changed' })
                    await options.unifiedPush?.clearPendingWake().catch(() => {})
                    return { refreshInbox: true }
                }
                const origin = session.origin
                const userId = session.person?.userId
                const threads = await thisListThreads()
                if (session.origin !== origin || session.person?.userId !== userId) {
                    throw new Error('The session changed. Try again.')
                }
                await options.unifiedPush?.clearPendingWake().catch(() => {})
                return { refreshInbox: true, threads }
            }
            if (!push) return { refreshInbox: false }
            const signedIn = Boolean(session.person)
            if (webPush) {
                const opened = await openWebNotification(payload, signedIn)
                if (opened.refreshInbox) await runStatus.pushArrived()
                return opened
            }
            const decision = push.readWake(payload)
            if (!signedIn) return { refreshInbox: false }
            if (!decision.refreshInbox) {
                if (options.push?.clearPendingWake) await options.push.clearPendingWake().catch(() => {})
                return { refreshInbox: false }
            }
            await runStatus.pushArrived()
            if (!session.spaceId) return { refreshInbox: true }
            if (!inboxListeners.size && options.push?.createPreviewKey && options.push.readPendingWake)
                return { refreshInbox: true }
            // The active inbox owns the refresh. Keep the native wake until its read succeeds.
            if (inboxListeners.size) {
                for (const listener of inboxListeners.values()) listener({ kind: 'thread.changed' })
                return { refreshInbox: true }
            }
            const origin = session.origin
            const userId = session.person?.userId
            const threads = await thisListThreads()
            if (session.origin !== origin || session.person?.userId !== userId) {
                throw new Error('The session changed. Try again.')
            }
            if (options.push?.clearPendingWake) await options.push.clearPendingWake().catch(() => {})
            return { refreshInbox: true, threads }
        },
        signOut: async () => {
            controls?.stop()
            const current = session.origin
            const userId = session.person?.userId
            if (unifiedPush && userId) await unifiedPush.leave()
            if (push && userId) await push.leave()
            await session.signOut()
            if (current && userId) await local.forget(current, userId)
        },
        subscribe(id: number): AbortSignal {
            const previous = subscriptions.get(id)
            if (previous) previous.abort()
            const controller = new AbortController()
            subscriptions.set(id, controller)
            return controller.signal
        },
        cancel(id: number) {
            const controller = subscriptions.get(id)
            if (!controller) return
            subscriptions.delete(id)
            controller.abort()
        },
        themes: () => builtinThemes(),
        async appearance(): Promise<AccountAppearance | null> {
            try {
                const result = await session.request('GET', '/api/account/appearance')
                return projectAppearance(result.value)
            } catch (error) {
                if (error instanceof ApiError && error.status === 404) return null
                throw error
            }
        },
        async setAppearance(value: AccountAppearance): Promise<AccountAppearance> {
            const body = appearanceBody(value)
            await session.request('PUT', '/api/account/appearance', body)
            return body
        },
        async listSpaceThemes(): Promise<SpaceThemeFile[]> {
            const check = holdSession()
            const path = spacePath('/themes')
            try {
                const result = await session.request('GET', path)
                return projectSpaceThemes(result.value)
            } finally {
                check()
            }
        },
        async setBotPin(botId: string, pinned: boolean): Promise<string | undefined> {
            const path = spacePath(`/bots/${encodeURIComponent(botId)}/pin`)
            const { value } = await session.request('PUT', path, { pinned })
            if (value && typeof value === 'object' && 'pinnedAt' in value) {
                if (!pinned && value.pinnedAt === null) return undefined
                if (pinned && typeof value.pinnedAt === 'string' && Number.isFinite(Date.parse(value.pinnedAt)))
                    return value.pinnedAt
            }
            throw new Error('Couldn’t read the saved pin.')
        },
        async listBots(): Promise<Bot[]> {
            const result = await session.request('GET', spacePath('/bots'))
            return projectBots(result.value)
        },
        async listThreads(): Promise<Thread[]> {
            const generation = session.generation
            const unifiedWake = unifiedPush ? await options.unifiedPush?.readPendingWake().catch(() => undefined) : undefined
            const wake = await options.push?.readPendingWake?.().catch(() => undefined)
            if (generation !== session.generation) throw new Error('The session changed. Try again.')
            const threads = await thisListThreads()
            if (unifiedPush && unifiedWake && (await unifiedPush.authorize(unifiedWake))) {
                await options.unifiedPush?.clearPendingWake().catch(() => {})
            }
            if (push?.readWake(wake).refreshInbox) {
                const target = await expoPush?.previewTarget(wake, session.spaceId).catch(() => undefined)
                if (generation !== session.generation) throw new Error('The session changed. Try again.')
                const match = target && threads.find(thread => thread.id === target)
                if (match) match.notificationTarget = true
                await options.push?.clearPendingWake?.().catch(() => {})
            }
            if (generation !== session.generation) throw new Error('The session changed. Try again.')
            return threads
        },
        async openMainThread(botId: string) {
            const result = await session.request('PUT', spacePath(`/bots/${encodeURIComponent(botId)}/main-thread`))
            return projectThread(result.value)
        },
        async history(threadId: string, cursor: { before?: string; around?: string; from?: string; exchanges?: boolean } = {}): Promise<History> {
            const check = holdSession()
            const chosen = [cursor.before, cursor.around, cursor.from].filter((item) => item)
            if (chosen.length > 1) throw new Error('Ask for a page by one of before, around, and from.')
            const root = spacePath(`/threads/${encodeURIComponent(threadId)}`)
            const query = cursor.around
                ? `?around=${encodeURIComponent(cursor.around)}`
                : cursor.from
                  ? `?from=${encodeURIComponent(cursor.from)}`
                  : cursor.before
                    ? `?before=${encodeURIComponent(cursor.before)}&limit=${messagePageLimit}`
                    : `?limit=${messagePageLimit}`
            const [thread, page] = await Promise.all([
                session.request('GET', root),
                session.request('GET', `${root}/messages/page${query}${cursor.exchanges ? '&exchanges=true' : ''}`),
            ])
            check()
            const summary = projectThread(thread.value)
            if (summary.id !== threadId) throw new Error('The conversation changed. Reload it.')
            return projectHistory(summary, page.value, session.person?.userId ?? '')
        },
        async sendMessage(threadId: string, input: SendInput): Promise<{ message: Message; run: string }> {
            const bound = bindSend(threadId)
            const key = sendKey(bound.scope)
            const previous = sending.get(key) ?? Promise.resolve()
            const current = previous.catch(() => {}).then(() => postMessage(threadId, input, bound))
            sending.set(key, current)
            try {
                return await current
            } finally {
                if (sending.get(key) === current) sending.delete(key)
            }
        },
        async chatAttachment(action: string, args: Params = {}, onEvent?: (event: Signal) => void): Promise<unknown> {
            let bound = bindAttachment(args)
            const check = typeof args.start === 'function' ? holdSession() : undefined
            if (action === 'attach') {
                const picked = await resolveAttachmentHandle(options.files, args, bound?.check ?? check)
                if (picked == null) return null
                if (isPickProblem(picked)) return picked
                const next: Params = { ...args, handle: picked }
                delete next.onThumbnail
                try {
                    bound?.check()
                    if (typeof args.start === 'function') {
                        check?.()
                        next.thread = await args.start()
                        check?.()
                        bound = bindAttachment(next)
                    }
                } catch (error) {
                    await picked.release()
                    throw error
                }
                delete next.ticket
                const uploaded = await attachments.handle('attach', next, onEvent)
                bound?.check()
                await rememberUpload(bound, uploaded)
                bound?.check()
                return uploaded
            }
            const result = await attachments.handle(action, args, onEvent)
            bound?.check()
            if (action === 'detach') await forgetUpload(bound, args)
            bound?.check()
            return result
        },
        async downloadAttachment(file: string): Promise<DownloadedAttachment> {
            const saved = await attachments.download({ file })
            await options.files?.save?.(saved)
            return saved
        },
        mintHtmlPreview(file: string): Promise<HtmlPreview> {
            return attachments.mintHtmlPreview({ file })
        },
        revokeHtmlPreview(file: string, grant: string): Promise<void> {
            return attachments.revokeHtmlPreview({ file, grant })
        },
        cancelAttachment(localId?: string) {
            attachments.cancel(localId)
        },
        async markSeen(threadId: string): Promise<void> {
            await session.request('PUT', spacePath(`/threads/${encodeURIComponent(threadId)}/seen`))
        },
        readLocal(threadId: string, kind: string) {
            const scope = localScope(threadId)
            const stamp = local.stamp()
            if (kind === 'draft') return drafts.readDraft(scope, stamp)
            if (kind === 'parts') return drafts.readParts(scope, stamp)
            return local.read(scope, kind, stamp)
        },
        writeLocal(threadId: string, kind: string, text: string) {
            const scope = localScope(threadId)
            const stamp = local.stamp()
            if (kind === 'draft') return drafts.writeDraft(scope, text, stamp)
            if (kind === 'parts') return drafts.writeParts(scope, text, stamp)
            return local.write(scope, kind, text, stamp)
        },
        async cancelRun(runId: string): Promise<{ status: string }> {
            const result = await session.request('POST', spacePath(`/runs/${encodeURIComponent(runId)}/cancel`))
            const record = result.value
            if (!record || typeof record !== 'object' || typeof (record as { status?: unknown }).status !== 'string') {
                throw new Error('The server’s run could not be read.')
            }
            return { status: (record as { status: string }).status }
        },
        async watchRun(runId: string, signal: AbortSignal, onActivity: (activity: Activity) => void): Promise<WatchEnd> {
            const generation = session.generation
            const held = watches.take(runId, generation)
            const live = held.live
            const path = spacePath(`/runs/${encodeURIComponent(runId)}`)
            let release = () => {}
            let reported = live.status
            void runStatus.attach(runId)
            // A resumed watch only reports the next change. Mobile keeps its notice, but here another chat may have taken its place.
            if (options.ownAlerts) void runStatus.observe(runId, live.status)
            const emit = () => onActivity(activityOf(live))
            const report = () => {
                if (session.generation !== generation || live.status === reported) return
                reported = live.status
                void runStatus.observe(runId, live.status)
            }
            if (live.lastSeq > 0) emit()
            try {
                const end = await followRun({
                    rootRunId: runId,
                    afterSeq: live.lastSeq,
                    signal,
                    sleep: options.sleep,
                    idleMs: options.idleMs,
                    onConnection(reconnecting) {
                        live.reconnecting = reconnecting
                        emit()
                    },
                    onEvent(event: RunEnvelope) {
                        if (applyRunEvent(live, event, runId) === 'view') {
                            emit()
                            report()
                        }
                    },
                    async open(lastSeq, streamSignal) {
                        release()
                        const opened = await session.openStream(`${path}/events`, lastSeq, streamSignal)
                        release = opened.release
                        return opened.response
                    },
                    async readRun() {
                        const result = await session.request('GET', path)
                        const record = result.value
                        if (!record || typeof record !== 'object') return null
                        const run = record as { status?: unknown; lastEventSeq?: unknown; statusReason?: unknown }
                        if (typeof run.status !== 'string' || typeof run.lastEventSeq !== 'number') return null
                        return {
                            status: run.status,
                            lastEventSeq: run.lastEventSeq,
                            reason: typeof run.statusReason === 'string' ? run.statusReason : undefined,
                        }
                    },
                })
                if (session.generation === generation) {
                    watches.drop(runId)
                    await runStatus.finish(runId, end.status)
                }
                return end
            } catch (error) {
                if (session.generation === generation) {
                    if (signal.aborted || isAbort(error)) await runStatus.abort(runId)
                    else await runStatus.fail(runId)
                }
                throw error
            } finally {
                release()
                await runStatus.idle()
            }
        },
        async watchSignals(signal: AbortSignal, onSignal: (signal: Signal) => void): Promise<void> {
            let release = () => {}
            if (signal.aborted) return
            const remove = () => { inboxListeners.delete(signal) }
            inboxListeners.set(signal, onSignal)
            signal.addEventListener('abort', remove, { once: true })
            try {
                await followSignals({
                    signal,
                    sleep: options.sleep,
                    idleMs: options.idleMs,
                    onSignal(next) {
                        // Without push, nothing else says what became of a run after its chat was left.
                        if (options.ownAlerts && next.runId) void runStatus.signalled(next.runId, next.kind)
                        onSignal(next)
                    },
                    async open(streamSignal) {
                        release()
                        const opened = await session.openStream(spacePath('/stream'), null, streamSignal)
                        release = opened.release
                        return opened.response
                    },
                })
            } finally {
                remove()
                signal.removeEventListener('abort', remove)
                release()
            }
        },
    }

    async function withNative(
        result: ExpoPushState | WebPushState | Promise<ExpoPushState | WebPushState>,
    ): Promise<NotificationState> {
        const generation = session.generation
        const state = await result
        if (session.generation !== generation) throw new Error('The session changed. Try again.')
        const native = await options.push?.readNativeStatus?.().catch(() => undefined)
        if (session.generation !== generation) throw new Error('The session changed. Try again.')
        return native ? { ...state, available: native.available, permission: native.permission } : state
    }

    async function unifiedActive(): Promise<boolean> {
        if (!unifiedPush) return false
        try {
            return await unifiedPush.consented()
        } catch {
            return false
        }
    }

    async function unifiedNotificationState(): Promise<NotificationState> {
        const generation = session.generation
        const state = await unifiedPush!.state()
        if (session.generation !== generation) throw new Error('The session changed. Try again.')
        return state
    }

    async function syncActivePush(): Promise<void> {
        if (unifiedPush && (await unifiedPush.consented().catch(() => false))) {
            await unifiedPush.sync().catch(() => {})
            return
        }
        if (push) await push.sync().catch(() => {})
    }

    function projectUnifiedOptions(result: UnifiedPushOptionsResult): UnifiedPushOptionsState {
        const projected: UnifiedPushOptionsState = { distributors: result.distributors }
        if (result.selected) projected.selected = result.selected
        if (result.problem) projected.problem = result.problem
        return projected
    }

    async function openWebNotification(payload: unknown, signedIn: boolean): Promise<NotificationOpen> {
        if (!webPush || !signedIn) return { refreshInbox: false }
        const opened = await webPush.open(payload)
        if (!opened.refreshInbox) return { refreshInbox: false }
        if (!session.spaceId) return opened.path ? { refreshInbox: true, path: opened.path } : { refreshInbox: true }
        if (inboxListeners.size) {
            for (const listener of inboxListeners.values()) listener({ kind: 'thread.changed' })
            return opened.path ? { refreshInbox: true, path: opened.path } : { refreshInbox: true }
        }
        const origin = session.origin
        const userId = session.person?.userId
        const threads = await thisListThreads()
        if (session.origin !== origin || session.person?.userId !== userId) {
            throw new Error('The session changed. Try again.')
        }
        return opened.path ? { refreshInbox: true, threads, path: opened.path } : { refreshInbox: true, threads }
    }

    async function thisListThreads() {
        const result = await session.request('GET', spacePath('/threads'))
        return projectThreads(result.value)
    }

    function holdSession() {
        const initialOrigin = session.origin
        const person = session.person
        if (!person || !initialOrigin) throw new Error('Sign in before continuing.')
        const generation = session.generation
        const userId = person.userId
        const activeSpace = session.spaceId
        return () => {
            if (session.origin !== initialOrigin) {
                throw new Error('The server changed before the request was sent.')
            }
            if (
                session.generation !== generation ||
                session.person?.userId !== userId ||
                session.spaceId !== activeSpace
            ) {
                throw new Error('The session changed. Try again.')
            }
        }
    }

    function scopedHttp(wait?: number) {
        const spaceId = session.spaceId
        if (!spaceId) throw new Error('Choose a space first.')
        const generation = session.generation
        function checkScope() {
            if (session.generation !== generation) throw new Error('The session changed. Reopen the bot.')
        }
        return {
            spaceId,
            async request(method: string, path: string, body?: unknown) {
                checkScope()
                const result = await session.request(method, path, body, undefined, wait)
                checkScope()
                return result
            },
        }
    }

    function localScope(threadId: string): LocalScope {
        const current = session.origin
        const person = session.person
        const space = session.spaceId
        if (!current || !person || !space) throw new Error('Choose an account and a space first.')
        return { origin: current, userId: person.userId, spaceId: space, threadId }
    }

    function sendKey(scope: LocalScope): string {
        return `${scope.origin}\0${scope.userId}\0${scope.spaceId}\0${scope.threadId}`
    }

    function bindSend(threadId: string): SendBound {
        const check = holdSession()
        const scope = localScope(threadId)
        const stamp = local.stamp()
        return {
            scope,
            stamp,
            check() {
                check()
                if (local.stamp() !== stamp) throw new Error('The session changed. Try again.')
            },
        }
    }

    function bindAttachment(args: Params): SendBound | undefined {
        if (typeof args.thread !== 'string' || !args.thread) return undefined
        try {
            return bindSend(args.thread)
        } catch {
            return undefined
        }
    }

    async function postMessage(
        threadId: string,
        input: SendInput,
        bound: SendBound,
    ): Promise<{ message: Message; run: string }> {
        bound.check()
        const body: Record<string, unknown> = {}
        const answer = 'answer' in input ? answerBody(input.answer) : undefined
        if (answer) {
            if (!validId(threadId) || Object.keys(input).length !== 1) throw new Error('Send a card answer by itself.')
            body.answer = answer
        }
        if (typeof input.text === 'string' && input.text) body.text = input.text
        if (input.whenBusy === 'steer' || input.whenBusy === 'queue') body.whenBusy = input.whenBusy
        if (input.fileIds && input.fileIds.length > 0) body.fileIds = input.fileIds
        if (input.references?.length) body.references = input.references
        if (input.quoteId) body.quote = { threadId, messageId: input.quoteId }
        const text = typeof input.text === 'string' ? input.text : ''
        const fileIds = input.fileIds ?? []
        if (!answer) {
            const recovered = await recoverSend(bound, text, fileIds, input.quoteId, input.references)
            bound.check()
            if (recovered) {
                await drafts.clearAccepted(bound.scope, text, fileIds, input.quoteId, bound.stamp, input.references).catch(() => {})
                bound.check()
                return recovered
            }
            bound.check()
            await drafts
                .writeSend(
                    bound.scope,
                    {
                        digest: sendDigest(text, fileIds, input.quoteId, input.references),
                        startedAt: Date.now(),
                        fileIds,
                        quoteId: input.quoteId,
                    },
                    bound.stamp,
                )
                .catch(() => {})
            bound.check()
        }
        const path = `/api/spaces/${encodeURIComponent(bound.scope.spaceId)}/threads/${encodeURIComponent(threadId)}/messages`
        const result = await session.request('POST', path, body, { 'Time-Zone': deviceZone() })
        bound.check()
        const record = result.value
        if (!record || typeof record !== 'object') throw new Error('The server’s message could not be read.')
        const sent = record as { message?: { threadId?: unknown }; run?: { id?: unknown; threadId?: unknown } }
        if (!sent.run || typeof sent.run.id !== 'string') throw new Error('The server’s message could not be read.')
        const message = projectMessage(sent.message, bound.scope.userId)
        if (answer && (!message.owned || message.answerTo !== answer.toolCallId ||
            sent.message?.threadId !== threadId || !validId(sent.run.id) ||
            (sent.run.threadId != null && sent.run.threadId !== threadId)))
            throw new Error('Reload the conversation to check the answer.')
        if (!answer) {
            await drafts.clearAccepted(bound.scope, text, fileIds, input.quoteId, bound.stamp, input.references).catch(() => {})
            bound.check()
        }
        bound.check()
        return { message, run: sent.run.id }
    }

    async function recoverSend(
        bound: SendBound,
        text: string,
        fileIds: string[],
        quoteId?: string,
        refs?: SendInput['references'],
    ): Promise<{ message: Message; run: string } | undefined> {
        bound.check()
        let mark
        try {
            mark = await drafts.readSend(bound.scope, bound.stamp)
        } catch {
            bound.check()
            throw new Error(uncertain)
        }
        bound.check()
        if (!mark || mark.digest !== sendDigest(text, fileIds, quoteId, refs)) return undefined
        let page: History
        try {
            page = await readLatest(bound)
        } catch {
            bound.check()
            throw new Error(uncertain)
        }
        bound.check()
        const match = matchingSend(page.messages, mark, text, fileIds, quoteId, refs)
        if (match?.runId) return { message: match, run: match.runId }
        if (match || uncertainSend(page.messages, mark, text, fileIds, quoteId, refs)) throw new Error(uncertain)
        return undefined
    }

    async function readLatest(bound: SendBound): Promise<History> {
        bound.check()
        const root = `/api/spaces/${encodeURIComponent(bound.scope.spaceId)}/threads/${encodeURIComponent(bound.scope.threadId)}`
        const [thread, page] = await Promise.all([
            session.request('GET', root),
            session.request('GET', `${root}/messages/page?limit=${messagePageLimit}`),
        ])
        bound.check()
        const summary = projectThread(thread.value)
        if (summary.id !== bound.scope.threadId) throw new Error('The conversation changed. Reload it.')
        return projectHistory(summary, page.value, bound.scope.userId)
    }

    async function rememberUpload(bound: SendBound | undefined, uploaded: unknown) {
        if (!bound) return
        if (!uploaded || typeof uploaded !== 'object' || 'problem' in uploaded) return
        const file = uploaded as { id?: unknown; name?: unknown; size?: unknown }
        if (typeof file.id !== 'string' || typeof file.name !== 'string') return
        if (typeof file.size !== 'number') return
        bound.check()
        await drafts.addFile(bound.scope, uploaded as { id: string; name: string; size: number }, bound.stamp).catch(() => {})
    }

    async function forgetUpload(bound: SendBound | undefined, args: Params) {
        if (!bound || typeof args.file !== 'string') return
        bound.check()
        await drafts.removeFile(bound.scope, args.file, bound.stamp).catch(() => {})
    }
}

type SendBound = {
    scope: LocalScope
    stamp: number
    check(): void
}

function platformFetch(fetchImpl: ClientOptions['fetch']): AttachmentPlatformFetch | undefined {
    if (!fetchImpl) return undefined
    return fetchImpl as unknown as AttachmentPlatformFetch
}
