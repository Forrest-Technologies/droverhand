import { sandboxManagementActions } from './sandboxManagementHandlers.ts'
import { accountProblem, passwordChange, passwordReset, registration } from './accountAccess.ts'
import { defaultReading, projectReading } from './appearanceSettings.ts'
import { projectAppearance } from './view.ts'
import { botRoutineActions } from './botRoutinesHandlers.ts'
import { botInitiativeActions } from './botInitiativeHandlers.ts'
import { botRuleActions } from './botRulesHandlers.ts'
import { spaceRuleActions, spaceRuleWrites } from './spaceRulesHandlers.ts'
import { botVoiceActions } from './botVoiceHandlers.ts'
import { chatAttachmentActions } from './attachmentHandlers.ts'
import { botDefinitionActions } from './botDefinitionHandlers.ts'
import { botEditorActions } from './botEditorHandlers.ts'
import { botSandboxActions } from './botSandboxHandlers.ts'
import { botModelFallbackActions } from './botModelFallbacksHandlers.ts'
import { botToolGrantActions } from './botToolGrantHandlers.ts'
import { botLifecycleActions } from './botLifecycleHandlers.ts'
import { botTransferActions } from './botTransferHandlers.ts'
import { memoryActions } from './memoryHandlers.ts'
import { projectActions } from './projectHandlers.ts'
import { projectRemovalActions } from './projectRemovalHandlers.ts'
import { toolConnectionActions, toolConnectionWrites } from './toolConnectionHandlers.ts'
import { starterTemplateActions, starterTemplateWrites } from './starterTemplateHandlers.ts'
import { gitConnectionActions, gitConnectionSpaceBound } from './gitConnectionHandlers.ts'
import { catalogRefreshActions } from './catalogRefreshHandlers.ts'
import { catalogSettingsActions } from './catalogSettingsHandlers.ts'
import { modelConnectionActions, modelConnectionWrites } from './modelConnectionHandlers.ts'
import { decisionModelActions, decisionModelWrites } from './decisionModelHandlers.ts'
import { botDefaultsActions, botDefaultsAdminActions } from './botDefaultsHandlers.ts'
import { crewUsageActions } from './crewUsageHandlers.ts'
import { exchangeActions } from './exchangeHandlers.ts'
import { libraryActions } from './libraryHandlers.ts'
import { pageActions } from './pagesHandlers.ts'
import { replyStyleActions } from './accountStyleHandlers.ts'
import { privateInputActions } from './privateInput.ts'
import { runDetailActions } from './runDetailHandlers.ts'
import { waitingResponseActions, waitingResponseWrites } from './waitingResponseHandlers.ts'
import { screenAccessActions } from './screenAccessHandlers.ts'
import { computerScreenActions } from './computerScreenHandlers.ts'
import { sandboxLiveScreenActions } from './sandboxLiveScreenHandlers.ts'
import { conversationModelActions } from './conversationModelHandlers.ts'
import { threadActions } from './threadHandlers.ts'
import { turnActions } from './turnActionHandlers.ts'
import { spaceInstructionActions } from './spaceInstructionsHandlers.ts'
import { voiceOptionActions } from './voiceOptionsHandlers.ts'
import { voiceSettingsActions } from './voiceSettingsHandlers.ts'
import { speechActions } from './speechHandlers.ts'
import { phoneConnectionActions } from './phoneConnectionHandlers.ts'
import { connectorActions } from './connectorHandlers.ts'
import { botNotifyActions } from './botNotifyHandlers.ts'
import { skillActions } from './skillHandlers.ts'
import { knowledgeActions } from './knowledgeHandlers.ts'
import { sharedMemoryActions } from './sharedMemoryHandlers.ts'
import { dreamActions } from './dreamHandlers.ts'
import { readMarks, references } from './composerReferences.ts'
import { extensionActions } from './extensionHandlers.ts'
import { chatCardActions } from './chatCardHandlers.ts'
import { chatsModelActions, chatsModelWrites } from './chatsModelHandlers.ts'
import { memoryModelActions, memoryModelWrites } from './memoryModelsHandlers.ts'
import { fileStorageActions } from './fileStorageHandlers.ts'
import { systemStatusActions, systemStatusSpaceBound } from './systemStatusHandlers.ts'
import { pictureActions } from './pictureHandlers.ts'
import { botPictureOptionsActions } from './botPictureOptionsHandlers.ts'
import { conversationActions } from './conversationHandlers.ts'
import { contextActions } from './contextHandlers.ts'
import { recentSearchActions } from './recentSearchHandlers.ts'
import { conversationExportActions } from './conversationExport.ts'
import { typingActions } from './chatTyping.ts'
import type { Activity, Params, Request, Signal } from './client.ts'
import { createDroverClient, type DroverClientOptions } from './api.ts'
import { isPushAction, pushActions } from './pushHandlers.ts'
import { callActions, isCallAction } from './callHandlers.ts'

/** Pilot actions this transport speaks. Every other inventory name stays on the pilot gateway. */
export const implementedActions = [
    ...botDefinitionActions,
    ...botEditorActions,
    ...botSandboxActions,
    ...sandboxManagementActions,
    'sandboxTerminal',
    ...botModelFallbackActions,
    ...botToolGrantActions,
    ...botLifecycleActions,
    ...botTransferActions,
    ...botVoiceActions,
    ...botRuleActions,
    ...spaceRuleActions,
    ...botRoutineActions,
    ...botInitiativeActions,
    ...memoryActions,
    ...projectActions,
    ...projectRemovalActions,
    ...toolConnectionActions,
    ...starterTemplateActions,
    ...gitConnectionActions,
    ...catalogRefreshActions,
    ...catalogSettingsActions,
    ...modelConnectionActions,
    ...decisionModelActions,
    ...memoryModelActions,
    ...chatsModelActions,
    ...fileStorageActions,
    ...botDefaultsActions,
    ...crewUsageActions,
    ...exchangeActions,
    ...libraryActions,
    ...pageActions,
    ...runDetailActions,
    ...privateInputActions,
    ...waitingResponseActions,
    ...screenAccessActions,
    ...computerScreenActions,
    ...sandboxLiveScreenActions,
    ...conversationModelActions,
    ...threadActions,
    ...turnActions,
    ...spaceInstructionActions,
    ...replyStyleActions,
    ...voiceOptionActions,
    ...voiceSettingsActions,
    ...speechActions,
    ...phoneConnectionActions,
    ...connectorActions,
    ...botNotifyActions,
    ...skillActions,
    ...knowledgeActions,
    ...sharedMemoryActions,
    ...dreamActions,
    ...extensionActions,
    ...chatCardActions,
    ...systemStatusActions,
    ...pictureActions,
    ...botPictureOptionsActions,
    ...conversationActions,
    ...recentSearchActions,
    ...contextActions,
    ...conversationExportActions,
    ...typingActions,
    'address',
    'appearance',
    ...chatAttachmentActions,
    'bots',
    'setBotPin',
    'createFirstAccount',
    'registrationStatus',
    'startRegistration',
    'register',
    'requestPasswordReset',
    'resetPassword',
    'changePassword',
    'draft',
    'history',
    'inbox',
    'login',
    'logout',
    'open',
    'openNotification',
    'parts',
    'disableNotifications',
    'enableNotifications',
    'enableUnifiedPush',
    'notifications',
    'unifiedPushOptions',
    ...callActions,
    'resume',
    'rotateNotifications',
    'syncNotifications',
    'saveDraft',
    'saveParts',
    'seen',
    'send',
    'setAppearance',
    'checkServer',
    'setupStatus',
    'signals',
    'spaceThemes',
    'deviceTheme',
    'stop',
    'themes',
    'unwatch',
    'watch',
] as const

export function createApiTransport(options: DroverClientOptions): Request {
    const client = createDroverClient(options)
    const implemented = new Set<string>(implementedActions)
    async function transport<T>(
        action: string,
        args: Params = {},
        onEvent?: (event: Activity | Signal) => void,
    ): Promise<T> {
        if (!implemented.has(action)) {
            return Promise.reject(new Error(`The shared client has no HTTP mapping for '${action}' yet.`))
        }
        return dispatch(client, action, args, onEvent) as Promise<T>
    }
    return Object.assign(transport, { speech: client.controls, sharing: client.sharing })
}

async function dispatch(
    client: ReturnType<typeof createDroverClient>,
    action: string,
    args: Params,
    onEvent: Parameters<Request>[2],
): Promise<unknown> {
    if (action === 'address') return client.origin()
    if (action === 'themes') return client.themes()
    if (typingActions.some((name) => name === action)) return client.typing(args)
    if (action === 'login') {
        const address = text(args, 'address', 'Choose a server first.')
        const email = text(args, 'email', 'Enter an email and a password.')
        const password = text(args, 'password', 'Enter an email and a password.')
        await client.bindForAuth(address, email)
        return client.signIn(email, password)
    }
    if (action === 'requestPasswordReset' || action === 'startRegistration') {
        const server = text(args, 'server', 'Choose a server first.')
        const email = text(args, 'email', 'Enter your email address.').trim()
        return client[action](server, email).catch(error => { throw accountProblem(action, error) })
    }
    if (action === 'registrationStatus' || action === 'register' || action === 'resetPassword') {
        const server = text(args, 'server', 'Choose a server first.')
        const result = action === 'registrationStatus' ? client.registrationStatus(server)
            : action === 'register' ? client.register(server, registration(args))
            : client.resetPassword(server, passwordReset(args))
        return result.catch(error => { throw accountProblem(action, error) })
    }
    if (action === 'checkServer') {
        const address = typeof args.address === 'string' ? args.address : ''
        return client.checkServer(address)
    }
    if (action === 'setupStatus') return client.setupStatus(text(args, 'server', 'Choose a server first.'))
    if (action === 'createFirstAccount') {
        const server = text(args, 'server', 'Choose a server first.')
        const email = text(args, 'email', 'Enter an email and a password.')
        const displayName = text(args, 'displayName', 'Enter your name.')
        const password = text(args, 'password', 'Enter an email and a password.')
        const setupCode = args.setupCode
        if (setupCode !== null && typeof setupCode !== 'string') throw new Error('Enter the setup code.')
        await client.bindForAuth(server, email)
        return client.createFirstAccount(email, displayName, password, setupCode)
    }
    if (action === 'resume') {
        await client.bindForAuth(text(args, 'address', 'Choose a server first.'))
        return client.restore()
    }
    if (action === 'logout') return client.signOut()
    if (action === 'policyStatus') return client.systemStatus(action, args)
    if (isPushAction(action)) return dispatchPush(client, action, args)
    if (isCallAction(action)) {
        scope(client, args)
        return dispatchCall(client, action, args)
    }
    if (action === 'unwatch') {
        const subscription = args.subscription
        if (typeof subscription === 'number') client.cancel(subscription)
        return undefined
    }
    const spaceBound = [
        'setBotPin',
        ...chatAttachmentActions,
        ...toolConnectionWrites,
        ...starterTemplateWrites,
        ...modelConnectionWrites,
        ...decisionModelWrites,
        ...memoryModelWrites,
        ...chatsModelWrites,
        ...fileStorageActions,
        ...gitConnectionSpaceBound,
        ...botDefaultsAdminActions,
        ...botTransferActions,
        ...spaceRuleWrites,
        ...privateInputActions,
        ...waitingResponseWrites,
        ...screenAccessActions,
        ...computerScreenActions,
        ...sandboxLiveScreenActions,
        ...sandboxManagementActions,
        'sandboxTerminal',
        ...botPictureOptionsActions,
        ...voiceSettingsActions,
        ...speechActions,
        ...phoneConnectionActions,
        ...connectorActions,
        ...botNotifyActions,
        ...skillActions,
        ...knowledgeActions,
        ...sharedMemoryActions,
        ...dreamActions,
        ...contextActions,
        ...recentSearchActions,
        ...botInitiativeActions,
        'myRoutines',
        'spaceRoutines',
        'turnOffMyRoutine',
        'routineDeliveries',
        'setRoutineAcceptingCalls',
        'setRoutineCallLimit',
        ...extensionActions,
        ...catalogSettingsActions,
        ...projectRemovalActions,
        ...chatCardActions,
        ...systemStatusSpaceBound,
        'spaceThemes',
        'deviceTheme',
        'spaceFallbacks',
        'saveSpaceFallbacks',
        'changePassword',
    ]
    const richChat = (action === 'send' && 'answer' in args) ||
        ((action === 'history' || action === 'activity') && args.delegated === true)
    if (richChat || spaceBound.some((name) => name === action)) {
        // A form or screen view left open in another space must not switch the workspace back,
        // send its key, secret or input there, or read that space's screen.
        const current = client.chosenSpace()
        if (current && current !== args.space) throw new Error('This request belongs to another space.')
    }
    if (action === 'spaceStatus') return client.systemStatus(action, args)
    scope(client, args)
    if (action === 'changePassword') {
        return client.changePassword(passwordChange(args)).catch(error => { throw accountProblem(action, error) })
    }
    if (chatAttachmentActions.some((name) => name === action)) return client.chatAttachment(action, args, onEvent)
    if (botDefinitionActions.some(name => name === action)) return client.botDefinition(action, args)
    if (botEditorActions.some(name => name === action)) return client.botEditor(action, args)
    if (sandboxManagementActions.some(name => name === action)) return client.sandboxManagement(action, args)
    if (botSandboxActions.some(name => name === action)) return client.botSandbox(action, args)
    if (action === 'sandboxTerminal') return client.sandboxTerminal(args)
    if (botModelFallbackActions.some((name) => name === action)) return client.botModelFallbacks(action, args)
    if (botToolGrantActions.some(name => name === action)) return client.botToolGrant(action, args)
    if (botLifecycleActions.some((name) => name === action)) return client.botLifecycle(action, args)
    if (botTransferActions.some((name) => name === action)) return client.botTransfer(action, args)
    if (botVoiceActions.some((name) => name === action)) return client.botVoice(action, args)
    if (botRuleActions.some((name) => name === action)) return client.botRules(action, args)
    if (spaceRuleActions.some((name) => name === action)) return client.spaceRules(action, args)
    if (botRoutineActions.some((name) => name === action)) return client.botRoutines(action, args)
    if (botInitiativeActions.some((name) => name === action)) return client.botInitiative(action, args)
    if (memoryActions.some((name) => name === action)) return client.botMemory(action, args)
    if (projectActions.some((name) => name === action)) return client.projects(action, args)
    if (projectRemovalActions.some((name) => name === action)) return client.projectRemoval(action, args)
    if (toolConnectionActions.some((name) => name === action)) return client.toolConnections(action, args)
    if (starterTemplateActions.some((name) => name === action)) return client.starterTemplates(action, args)
    if (gitConnectionActions.some((name) => name === action)) return client.gitConnections(action, args)
    if (catalogRefreshActions.some((name) => name === action)) return client.catalogRefresh(action, args)
    if (catalogSettingsActions.some((name) => name === action)) return client.catalogSettings(action, args)
    if (modelConnectionActions.some((name) => name === action)) return client.modelConnections(action, args)
    if (decisionModelActions.some((name) => name === action)) return client.decisionModel(action, args)
    if (memoryModelActions.some((name) => name === action)) return client.memoryModels(action, args)
    if (fileStorageActions.some((name) => name === action)) return client.fileStorage(action, args)
    if (chatsModelActions.some((name) => name === action)) return client.chatsModel(action, args)
    if (botDefaultsActions.some((name) => name === action)) return client.botDefaults(action, args)
    if (crewUsageActions.some((name) => name === action)) return client.crewUsage(action, args)
    if (exchangeActions.some((name) => name === action)) return client.exchanges(action, args)
    if (libraryActions.some((name) => name === action)) return client.library(action, args)
    if (pageActions.some((name) => name === action)) return client.pages(action, args)
    if (spaceInstructionActions.some((name) => name === action)) return client.spaceInstructions(action, args)
    if (replyStyleActions.some((name) => name === action)) return client.replyStyle(action, args)
    if (voiceOptionActions.some((name) => name === action)) return client.voiceOptions(action)
    if (voiceSettingsActions.some((name) => name === action)) return client.voiceSettings(action, args)
    if (speechActions.some((name) => name === action)) return client.speech(action, args)
    if (phoneConnectionActions.some((name) => name === action)) return client.phoneConnections(action, args)
    if (connectorActions.some((name) => name === action)) return client.connectors(action, args)
    if (botNotifyActions.some((name) => name === action)) return client.botNotify(action, args)
    if (skillActions.some((name) => name === action)) return client.skills(action, args)
    if (knowledgeActions.some((name) => name === action)) return client.knowledge(action, args)
    if (sharedMemoryActions.some((name) => name === action)) return client.sharedMemory(action, args)
    if (dreamActions.some((name) => name === action)) return client.dreams(action, args)
    if (extensionActions.some((name) => name === action)) return client.extensions(action, args)
    if (chatCardActions.some((name) => name === action)) return client.chatCards(action, args)
    if (privateInputActions.some(name => name === action)) return client.privateInput(action, args)
    if (runDetailActions.some((name) => name === action)) return client.runDetail(action, args)
    if (waitingResponseActions.some((name) => name === action)) return client.waitingResponse(action, args)
    if (screenAccessActions.some((name) => name === action)) return client.screenAccess(action, args)
    if (action === 'computerScreen') return client.computerScreen(args)
    if (action === 'sandboxLiveScreen') return client.sandboxLiveScreen(args)
    if (threadActions.some((name) => name === action)) return client.threadAction(action, args)
    if (conversationModelActions.some((name) => name === action)) return client.conversationModel(action, args)
    if (turnActions.some((name) => name === action)) return client.turnAction(action, args)
    if (conversationActions.some((name) => name === action)) return client.conversation(action, args)
    if (recentSearchActions.some((name) => name === action)) return client.recentSearches(action, args)
    if (contextActions.some((name) => name === action)) return client.context(action, args)
    if (conversationExportActions.some((name) => name === action)) return client.exportConversation(args)
    if (action === 'picture') return client.picture(args)
    if (action === 'choosePortrait') return client.choosePortrait(args)
    if (botPictureOptionsActions.some((name) => name === action)) return client.botPictureOptions(action, args)
    if (action === 'appearance') return client.appearance()
    if (action === 'spaceThemes') return client.listSpaceThemes()
    if (action === 'deviceTheme') {
        if (args.part === 'reading') {
            if (args.choice === undefined) {
                const raw = await client.readLocal('appearance', 'reading')
                return raw ? projectReading(JSON.parse(raw)) : defaultReading
            }
            return client.writeLocal('appearance', 'reading', JSON.stringify(projectReading(args.choice)))
        }
        if (args.choice === undefined) {
            const raw = await client.readLocal('appearance', 'theme')
            return raw ? projectAppearance(JSON.parse(raw)) : null
        }
        const value = args.choice === null ? '' : JSON.stringify(projectAppearance(args.choice))
        return client.writeLocal('appearance', 'theme', value)
    }
    if (action === 'setAppearance') {
        return client.setAppearance({
            themeId: text(args, 'themeId', 'Choose a theme, mode, accent, and liveness.'),
            mode: modeOf(text(args, 'mode', 'Choose a supported mode.')),
            accent: text(args, 'accent', 'Choose a supported accent.'),
            liveness: text(args, 'liveness', 'Choose a supported liveness.'),
        })
    }
    if (action === 'bots') return client.listBots()
    if (action === 'setBotPin') {
        if (typeof args.pinned !== 'boolean') throw new Error('Choose whether to pin the bot.')
        return client.setBotPin(text(args, 'bot', 'Choose a bot first.'), args.pinned)
    }
    if (action === 'inbox') return client.listThreads()
    if (action === 'open') return client.openMainThread(text(args, 'bot', 'Choose a bot first.'))
    if (action === 'seen') return client.markSeen(text(args, 'thread', 'Choose a conversation first.'))
    if (action === 'draft') return client.readLocal(text(args, 'thread', 'Choose a conversation first.'), 'draft')
    if (action === 'parts') return client.readLocal(text(args, 'thread', 'Choose a conversation first.'), 'parts')
    if (action === 'saveDraft') return client.writeLocal(text(args, 'thread', 'Choose a conversation first.'), 'draft', savedText(args))
    if (action === 'saveParts') return client.writeLocal(text(args, 'thread', 'Choose a conversation first.'), 'parts', savedText(args))
    if (action === 'history') {
        return client.history(text(args, 'thread', 'Choose a conversation first.'), {
            before: optional(args, 'before'),
            around: optional(args, 'around'),
            from: optional(args, 'from'),
            exchanges: args.exchanges === true && args.delegated !== true,
        })
    }
    if (action === 'send' && 'answer' in args) {
        if (Object.keys(args).some(key => !['thread', 'account', 'space', 'answer'].includes(key)))
            throw new Error('Send a card answer by itself.')
        return client.sendMessage(text(args, 'thread', 'Choose a conversation first.'), { answer: args.answer })
    }
    if (action === 'send') {
        const files = Array.isArray(args.files) ? args.files.filter((item): item is string => typeof item === 'string') : []
        return client.sendMessage(text(args, 'thread', 'Choose a conversation first.'), {
            text: typeof args.text === 'string' ? args.text : undefined,
            whenBusy: typeof args.busy === 'string' ? args.busy : undefined,
            fileIds: files,
            quoteId: typeof args.quote === 'string' ? args.quote : undefined,
            references: references(readMarks(args.skills)),
        })
    }
    if (action === 'stop') return client.cancelRun(text(args, 'run', 'There is no run to stop.'))
    if (action === 'watch') {
        const subscription = args.subscription
        if (typeof subscription !== 'number') throw new Error('Choose a subscription first.')
        const signal = client.subscribe(subscription)
        return client.watchRun(text(args, 'run', 'There is no run to watch.'), signal, (activity) => onEvent?.(activity))
    }
    if (action === 'signals') {
        const subscription = args.subscription
        if (typeof subscription !== 'number') throw new Error('Choose a subscription first.')
        const signal = client.subscribe(subscription)
        await client.watchSignals(signal, (event) => onEvent?.(event))
        return undefined
    }
    throw new Error(`The shared client has no HTTP mapping for '${action}' yet.`)
}

async function dispatchCall(
    client: ReturnType<typeof createDroverClient>,
    action: (typeof callActions)[number],
    args: Params,
): Promise<unknown> {
    const thread = text(args, 'thread', 'Choose a conversation first.')
    if (action === 'callStatus') return client.callStatus(thread)
    if (action === 'startCall') return client.startCall(thread, args.video === true)
    if (action === 'muteCall') {
        if (typeof args.muted !== 'boolean') throw new Error('Choose whether the call is muted.')
        return client.muteCall(thread, args.muted)
    }
    if (action === 'videoCall') {
        if (typeof args.on !== 'boolean') throw new Error('Choose whether the live face is on.')
        return client.videoCall(thread, args.on)
    }
    return client.endCall(thread)
}

async function dispatchPush(
    client: ReturnType<typeof createDroverClient>,
    action: (typeof pushActions)[number],
    args: Params,
): Promise<unknown> {
    if (action === 'syncNotifications') return client.syncNotifications()
    if (action === 'rotateNotifications') return client.rotateNotifications()
    if (action === 'openNotification') {
        // Host workspace only. Payload account, space, URL, thread, and reply text never switch or send.
        if (typeof args.account === 'string' && typeof args.space === 'string') {
            client.useSpace(args.account, args.space)
        }
        return client.openNotification(args.data, args.action)
    }
    // A stale Preferences request must never switch the active workspace.
    if (args.account !== undefined || args.space !== undefined) {
        const current = client.chosenSpace()
        if (current && current !== args.space) throw new Error('This request belongs to another space.')
        scope(client, args)
    }
    if (action === 'enableNotifications') return client.enableNotifications()
    if (action === 'disableNotifications') return client.disableNotifications()
    if (action === 'unifiedPushOptions') return client.unifiedPushOptions()
    if (action === 'enableUnifiedPush') {
        if (typeof args.distributor !== 'string' || !args.distributor.trim()) {
            throw new Error('Choose a notification distributor.')
        }
        return client.enableUnifiedPush(args.distributor)
    }
    return client.notificationState()
}

function scope(client: ReturnType<typeof createDroverClient>, args: Params) {
    const account = args.account
    const space = args.space
    if (typeof account !== 'string' || typeof space !== 'string') throw new Error('Choose an account and a space first.')
    client.useSpace(account, space)
}

function text(args: Params, name: string, missing: string): string {
    const value = args[name]
    if (typeof value !== 'string' || !value.trim()) throw new Error(missing)
    return value
}

function optional(args: Params, name: string): string | undefined {
    const value = args[name]
    return typeof value === 'string' && value ? value : undefined
}

function savedText(args: Params): string {
    if (typeof args.text !== 'string') throw new Error('The draft could not be saved.')
    return args.text
}

function modeOf(value: string): 'system' | 'dark' | 'light' | 'black' {
    if (value === 'system' || value === 'dark' || value === 'light' || value === 'black') return value
    throw new Error('Choose a supported mode.')
}
