import { focusControl, Pending } from './Feedback'
import SandboxConsole from './SandboxConsole'
import Initiative, { InitiativePanel } from './Initiative'
import { BuildLimits, Compaction, NoteLimits, RunLimits, SearchLimits } from './MemoryLimits'
import SkillReviewSettings from './SkillReviewSettings'
import MemorySearch from './MemorySearch'
import MemoryServiceSwitch from './MemoryServiceSwitch'
import { memoryLimitsDraft, runKeys, type Fields } from './memoryLimitsDraft'
import BotAutomation from './BotAutomation'
import BotSkills, { BotSkillPanel } from './BotSkills'
import { skillsOn, type BotSkills as SkillsOn } from './skills'
import SandboxAccess, { type Sandbox } from './SandboxAccess'
import { policies, sandboxDraft, type SandboxFields } from './sandboxDraft'
import { type StagedGrants, SandboxGrantError } from './botSandbox'
import { useOptions } from './EditorChoices'
import ModelEditor, { type Tuning } from './ModelEditor'
import type { ModelContext } from './botModel'
import { type BotVoice, type DefinitionEdits, previewDefinition } from './botDefinition'
import FallbackEditor from './FallbackEditor'
import { applyBotFallbackEdit, fallbackSource, listProblem, projectBotFallbacks } from './botModelFallbacks'
import type { BotFallbackView } from './botModelFallbacksHandlers'
import { slotsOf } from './botVoice'
import { callEdits, tuneModel } from './editorDraft'
import { VoiceEditor, AvatarEditor, type FaceDraft } from './VoiceEditor'
import RemoveBot from './RemoveBot'
import type { BeneathChoice, CrewPlace } from './botLifecycle'
import { botLevels, type Policy } from './approvals'
import React, { useEffect, useMemo, useState } from 'react'
import { FlatList, Image, Keyboard, ScrollView, View, useWindowDimensions } from 'react-native'
import { SettingSwitch, Button, Characters, Face, Input, Row, T, Problem, s, Icon } from './ui'
import { useEditorExit, type Guard } from './useEditorExit'
import { useBackAction } from './bridge'
import { characterIndex } from './poses'
import { editor, layout, useTheme } from './theme'
import { type Bot, type Request, type Connection, failure } from './client'
import type { ModelInfo } from './catalog'
import { modelChoices } from './modelChoice'
import ModelPicker from './ModelPicker'
import {
    type LimitEdit,
    modelLimits,
    editHandle,
    type Behavior,
    botPreferences,
    botModelChange,
    crewRows,
    managers,
    patch,
    portraitEdit,
    type Definition,
} from './crewTree'
import Tools from './Tools'
import { BotNotifications, ExportBot, ImportBot } from './CrewActions'
import GeneratePortrait from './GeneratePortrait'
import BotProfile from './BotProfile'
import { Editor as PreferencesEditor } from './Preferences'
import { sections, type Section } from './editorSections'
import ReplyStyle from './ReplyStyle'
import LookEditor, { type LookDraft } from './LookEditor'
import { characterHue, characterName, officeLooks, sameCharacter } from './character'
import type { StarterListing, StarterPreview } from './starterTemplates'
import { deviceZone } from './routineSchedule'

type Props = {
    openSource: (place: { threadId: string; messageId: string }) => void
    beforeLeave: Guard
    manage: boolean
    panel?: CrewPanel
    setPanel: (panel?: CrewPanel) => void
    space: string
    role: string
    origin: string
    bots: Bot[]
    request: Request
    open: (bot: Bot) => void
    reload: () => void
    loading: boolean
    git: () => void
    connections: () => void
    skills: (id?: string) => void
    returnToChat?: () => void
    /** Opens the pages that a bot keeps. */
    knowledge: (bot: string) => void
}
export type CrewPanel = Panel | { view: 'initiative'; bot: Bot } | { view: 'skills'; bot: Bot }
type Panel =
    | { view: 'create' }
    | { view: 'console'; bot: Bot }
    | { view: 'edit' | 'move' | 'tools'; bot: Bot; sandbox?: boolean; behavior?: boolean; model?: boolean; routine?: string; copied?: boolean; imported?: boolean }
const wrap = [s.row, { gap: 6, flexWrap: 'wrap' as const }]
export default function Crew({
    openSource,
    beforeLeave,
    manage,
    panel,
    setPanel,
    space,
    role,
    origin,
    bots,
    request,
    open,
    reload,
    loading,
    git,
    connections,
    skills: openSkill,
    returnToChat,
    knowledge,
}: Props) {
    const c = useTheme(),
        { width } = useWindowDimensions()
    const characters = React.useContext(Characters)
    const [importing, showImport] = useState(false)
    const [notifyId, notify] = useState<string>()
    const recipient = bots.find(bot => bot.id === notifyId)
    const wide = width >= layout.workspace
    const data = useMemo(() => crewRows(bots, wide), [bots, wide])
    const skills = () => openSkill()
    const back = () => setPanel(undefined)
    const backTitle = returnToChat ? 'Back to chat' : 'Back to crew'
    useBackAction(manage && panel?.view === 'tools', () => {
        if (beforeLeave.current) beforeLeave.current(back)
        else back()
    })
    if (panel?.view === 'initiative') return <InitiativePanel openSource={openSource} bot={panel.bot} request={request} close={back} />
    if (panel?.view === 'skills') return (
        <BotSkillPanel key={panel.bot.id} bot={panel.bot} {...{ request, manage, openSkill, backTitle }}
            back={returnToChat ?? back} />
    )
    if (panel?.view === 'console') return (
        <SandboxConsole key={panel.bot.id + role} bot={panel.bot} {...{ bots, manage, request, backTitle, git }} back={returnToChat ?? back}
            edit={() => setPanel({ view: 'edit', bot: panel.bot, sandbox: true })} />
    )
    if (manage && panel?.view === 'tools') return <Tools key={panel.bot.id} bot={panel.bot} guard={beforeLeave} {...{ request, back }} />
    if (manage && panel && panel.view !== 'tools')
        return (
            <Profile
                key={panel.view === 'create' ? 'new' : panel.bot.id}
                {...{ beforeLeave, panel, request, bots, back, backTitle, returnToChat, connections, space, role, origin }}
                manageSkills={skills}
                knowledge={knowledge}
                saved={(copy) => {
                    if (copy) setPanel({ view: 'edit', bot: copy, copied: true })
                    else back()
                    reload()
                }}
            />
        )
    return (
        <View style={[s.fill, { width: '100%', maxWidth: layout.workspace, alignSelf: 'center' }]}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <View style={s.fill}>
                    <T kind="title">Crew</T>
                    <T kind="sub" one>
                        {space}
                    </T>
                </View>
                <Button title="Reload crew" icon="↻" press={reload} disabled={loading} />
                {manage && (
                    <Button title="Import bot" press={() => showImport(true)}>
                        <T kind="name">Import</T>
                    </Button>
                )}
                {manage && <Button title="New bot" primary press={() => setPanel({ view: 'create' })} />}
            </View>
            {manage && importing && (
                <ImportBot {...{ space, request, reload, connections }}
                    close={() => showImport(false)}
                    edit={bot => {
                        showImport(false)
                        setPanel({ view: 'edit', bot, imported: true })
                    }}
                />
            )}
            {recipient && (
                <BotNotifications key={recipient.id} bot={recipient} request={request} close={() => notify(undefined)} />
            )}
            <FlatList
                contentContainerStyle={s.inset}
                data={data}
                ListHeaderComponent={width < layout.phone ? (
                    <Row title="Skills" detail="Browse the skills in this space"
                        face={<Icon name="Pencil" color={c.sub} />} press={skills} />
                ) : undefined}
                keyExtractor={(row) => row[0].bot.id}
                renderItem={({ item: row }) => {
                    const paired = row.length === 2
                    return (
                        <View style={{ flexDirection: 'row', gap: 16 }}>
                            {row.map(({ bot: b, depth, count }) => {
                                const parent = bots.find((p) => p.id === b.parentBotId)
                                const index = characters.get(b.id) ?? characterIndex(b.id)
                                const colors = c.quiet
                                    ? c.characters?.[characterHue[(b.character ?? officeLooks[index]).color]]
                                    : b.character ? undefined : c.characters?.[index]
                                const compact = width < 390
                                const inline = wide && !paired && c.quiet
                                const inset = paired ? 0 : Math.min(depth, 3) * (compact ? 14 : 20)
                                const tone = colors?.accent ?? c.live
                                return (
                                    <View key={b.id} style={{ flex: 1, marginLeft: inset }}>
                                        {depth > 0 &&
                                            (paired ? (
                                                <View
                                                    style={{
                                                        position: 'absolute',
                                                        top: -14,
                                                        height: 14,
                                                        left: '50%',
                                                        width: 1,
                                                        backgroundColor: c.line,
                                                    }}
                                                />
                                            ) : (
                                                <View
                                                    style={{
                                                        position: 'absolute',
                                                        top: -14,
                                                        height: 57,
                                                        left: compact ? -9 : -13,
                                                        width: compact ? 9 : 13,
                                                        borderLeftWidth: 1,
                                                        borderBottomWidth: 1,
                                                        borderBottomLeftRadius: 8,
                                                        borderColor: c.line,
                                                    }}
                                                />
                                            ))}
                                        <View
                                            style={[
                                                s.panel,
                                                {
                                                    backgroundColor: c.quiet ? c.panel : colors?.surface ?? c.panel,
                                                    flex: 1,
                                                    flexDirection: inline ? 'row' : 'column',
                                                    alignItems: inline ? 'center' : 'stretch',
                                                    gap: layout.gap,
                                                    borderWidth: c.quiet ? 0 : layout.line,
                                                    borderColor: c.line,
                                                },
                                            ]}
                                        >
                                            <View
                                                style={[
                                                    s.row,
                                                    {
                                                        flex: inline ? 1 : undefined,
                                                        gap: compact ? layout.inset : layout.space,
                                                        flexDirection: paired ? 'column' : 'row',
                                                    },
                                                ]}
                                            >
                                                <Face
                                                    full
                                                    bot={b}
                                                    size={compact ? layout.narrowPortrait : layout.crewPortrait}
                                                />
                                                <View style={[!paired && s.fill, { gap: 5 }]}>
                                                    <T center={paired} kind="chatName">
                                                        {b.name}
                                                    </T>
                                                    {parent && (
                                                        <T center={paired} kind="sub" color={tone}>
                                                            Reports to {parent.name}
                                                        </T>
                                                    )}
                                                    {count > 0 && (
                                                        <T center={paired} kind="sub" color={tone}>
                                                            {count} direct{' '}
                                                            {count === 1 ? 'report' : 'reports'}
                                                        </T>
                                                    )}
                                                    {!!b.purpose && <T center={paired}>{b.purpose}</T>}
                                                    <T center={paired} kind="mono" color={c.sub} one>
                                                        {b.model}
                                                    </T>
                                                    {b.status !== 'active' && (
                                                        <T center={paired} kind="name" color={tone}>
                                                            {b.status}
                                                        </T>
                                                    )}
                                                </View>
                                            </View>
                                            <View
                                                style={[
                                                    s.row,
                                                    {
                                                        flexWrap: 'wrap',
                                                        gap: compact ? 2 : 8,
                                                        justifyContent: paired ? 'center' : 'flex-start',
                                                        flex: inline ? 1 : undefined,
                                                        marginTop: inline ? 0 : 'auto',
                                                    },
                                                ]}
                                            >
                                                <Button
                                                    title={'Chat with ' + b.name}
                                                    style={{
                                                        backgroundColor: colors?.action ?? c.card,
                                                        flexDirection: 'row',
                                                        gap: 7,
                                                    }}
                                                    press={() => open(b)}
                                                >
                                                    <Icon name="Chats" color={tone} size={18} />
                                                    <T kind="name" color={tone}>
                                                        Chat
                                                    </T>
                                                </Button>
                                                <Initiative bot={b} request={request} launch={() => setPanel({ view: 'initiative', bot: b })} />
                                                <Button title={'Sandbox for ' + b.name} press={() => setPanel({ view: 'console', bot: b })}>
                                                    <T color={c.sub}>Sandbox</T>
                                                </Button>
                                                <Button title={'Notifications for ' + b.name} press={() => notify(b.id)}>
                                                    <T color={c.sub}>Notifications</T>
                                                </Button>
                                                {manage && (
                                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                        <Button
                                                            title={'Edit ' + b.name}
                                                            style={{
                                                                flexDirection: 'row',
                                                                gap: 6,
                                                                paddingHorizontal: 9,
                                                            }}
                                                            press={() => setPanel({ view: 'edit', bot: b })}
                                                        >
                                                            <Icon name="Controls" color={c.sub} size={18} />
                                                            <T color={c.sub}>Edit</T>
                                                        </Button>
                                                        <Button
                                                            title={'Tools for ' + b.name}
                                                            style={{ paddingHorizontal: 9 }}
                                                            press={() =>
                                                                setPanel({ view: 'tools', bot: b })
                                                            }
                                                        >
                                                            <T color={c.sub}>Tools</T>
                                                        </Button>
                                                        {bots.length > 1 && (
                                                            <Button
                                                                title={'Move ' + b.name}
                                                                style={{ paddingHorizontal: 8 }}
                                                                press={() =>
                                                                    setPanel({ view: 'move', bot: b })
                                                                }
                                                            >
                                                                <T color={c.sub}>Move</T>
                                                            </Button>
                                                        )}
                                                    </View>
                                                )}
                                            </View>
                                        </View>
                                    </View>
                                )
                            })}
                        </View>
                    )
                }}
                ListEmptyComponent={
                    loading ? undefined : (
                        <T>
                            {manage
                                ? 'Add your first bot to start a chat.'
                                : 'Ask a space admin to add a bot to start a chat.'}
                        </T>
                    )
                }
            />
        </View>
    )
}

function Profile({
    space,
    role,
    origin,
    beforeLeave,
    panel,
    request,
    bots,
    back,
    backTitle,
    returnToChat,
    saved,
    connections,
    manageSkills,
    knowledge,
}: {
    beforeLeave: Guard
    space: string
    role: string
    origin: string
    panel: Panel
    request: Request
    bots: Bot[]
    back: () => void
    backTitle: string
    returnToChat?: () => void
    saved: (copy?: Bot) => void
    connections: () => void
    manageSkills: () => void
    knowledge: (bot: string) => void
}) {
    const c = useTheme()
    const characters = React.useContext(Characters)
    const bot = panel.view === 'create' ? undefined : panel.bot
    const [policy, setPolicy] = useState<Policy>()
    const [handle, setHandle] = useState(''),
        [editingHandle, chooseHandle] = useState(false)
    const [original, setOriginal] = useState<Definition>()
    const [decision, decide] = useState<'pause' | 'resume' | 'discard' | 'duplicate'>()
    const keep = React.useRef<React.ComponentRef<typeof View>>(null)
    const editorBack = React.useRef<React.ComponentRef<typeof View>>(null)
    const nameField = React.useRef<React.ComponentRef<typeof Input>>(null)
    const asked = React.useRef(false)
    useEffect(() => {
        if (decision === 'discard') focusControl(keep.current)
        else if (asked.current) focusControl(nameField.current ?? editorBack.current)
        asked.current = decision === 'discard'
    }, [decision])
    const [busy, setBusy] = useState(true),
        [error, setError] = useState(''),
        [attempt, retry] = useState(0)
    const [name, setName] = useState(bot?.name ?? ''),
        [instructions, setInstructions] = useState(''),
        [description, setDescription] = useState(''),
        [approval, setApproval] = useState('space')
    const [parent, setParent] = useState(bot?.parentBotId ?? ''),
        [connection, setConnection] = useState(''),
        [model, setModel] = useState('')
    const [fallbackEdits, setFallbackEdits] = useState<DefinitionEdits>({})
    const [providers, setProviders] = useState<Connection[]>([]),
        [key, setKey] = useState('')
    const [starter, setStarter] = useState<string>()
    const [preview, setPreview] = useState<StarterPreview>()
    const starters = useOptions<StarterListing[]>(request, 'botTemplates', !bot ? {} : null)
    const [generating, generate] = useState(false)
    const [draft, setDraft] = useState<LookDraft>({ symbol: '' })
    const { picture, symbol, character } = draft
    function changeLook(value: LookDraft) {
        setDraft(value)
        cannotRead(false)
        setError('')
    }
    const [choosing, selecting] = useState(false),
        [broken, cannotRead] = useState(false)
    async function choosePicture() {
        if (choosing || saving) return
        selecting(true)
        setError('')
        try {
            const result = await request<{ problem?: string; uri?: string } | null>('choosePortrait')
            if (result?.problem) setError(result.problem)
            if (result?.uri) {
                changeLook({ picture: result.uri, character, symbol: '' })
            }
        } catch (e) {
            setError(failure(e))
        } finally {
            selecting(false)
        }
    }
    const [editedLimits, limits] = useState<LimitEdit>({})
    const [fields, setFields] = useState<Fields>({})
    const [behavior, modify] = useState<Partial<Behavior>>({})
    const [section, select] = useState<Section | undefined>(
        panel.view === 'edit' && panel.sandbox ? 'sandbox' :
        panel.view === 'edit' && panel.model ? 'model' :
        panel.view === 'edit' && panel.routine
            ? 'routines'
            : panel.view === 'edit' && panel.behavior
              ? bot?.status === 'paused' ? 'team' : 'behavior'
              : undefined,
    )
    const [sandboxFields, editSandbox] = useState<SandboxFields>({})
    const [staged, stage] = useState<StagedGrants>({})
    const [pending, recover] = useState<StagedGrants>()
    const hasGrants = !!Object.keys(staged).length
    const [removal, reviewRemoval] = useState<CrewPlace[]>()
    const [slots, setSlots] = useState<BotVoice>({ speak: null, live: null })
    const [editedFace, editFace] = useState(false)
    const [face, setFace] = useState<FaceDraft>({ provider: 'none', id: '' })
    const [tuning, tune] = useState<Tuning>({})
    const [voice, showVoice] = useState(false)
    const [chooseParent, showParent] = useState(false),
        [pickModel, showModels] = useState(false)
    const options = managers(bots, bot?.id)
    const [saving, setSaving] = useState(false)
    function provider(item: Connection) {
        if (connection !== item.id) {
            setConnection(item.id)
            setModel(original?.modelConnectionId === item.id ? original.model : (item.defaultModel ?? ''))
        }
        showModels(false)
    }
    useEffect(() => {
        let active = true
        setBusy(true)
        setError('')
        async function load() {
            if (bot) {
                const [details, list, rules] = await Promise.all([
                    request<Definition>('definition', { bot: bot.id, includeRunCeilings: panel.view === 'edit' }),
                    panel.view === 'move' ? Promise.resolve([]) : request<Connection[]>('connections'),
                    panel.view === 'move' ? undefined : request<Policy>('approvals'),
                ])
                if (!active) return
                setPolicy(rules)
                setProviders(list)
                setConnection(details.modelConnectionId)
                setModel(details.model)
                setOriginal(details)
                setFallbackEdits({})
                if (details.saved) {
                    setSlots(slotsOf(details.saved))
                    const { simliFaceId, talkingAvatarId } = details.saved
                    setFace(
                        simliFaceId
                            ? { provider: 'simli', id: simliFaceId }
                            : talkingAvatarId
                              ? { provider: 'talking', id: talkingAvatarId }
                              : { provider: 'none', id: '' },
                    )
                }
                setHandle(details.handle)
                limits({})
                setFields({})
                changeLook({ symbol: details.emoji ?? '', character: details.character })
                modify({})
                setName(details.name)
                setDescription(details.descriptionForBots)
                setInstructions(details.instructions)
                setApproval(details.approvalLevel)
                setParent(details.parentBotId ?? '')
            } else {
                const [id, list] = await Promise.all([
                    request<string>('newBot'),
                    request<Connection[]>('connections'),
                ])
                if (!active) return
                setKey(id)
                setProviders(list)
                if (list.length === 1) provider(list[0])
            }
        }
        load()
            .catch((e) => {
                if (active) setError(failure(e))
            })
            .finally(() => {
                if (active) setBusy(false)
            })
        return () => {
            active = false
        }
    }, [attempt])
    const limitEdit = modelLimits(original ?? {}, editedLimits)
    const baseline = original?.saved
    const fallbackOptions = useOptions<BotFallbackView>(
        request,
        'botFallbacks',
        baseline && (section === 'fallbacks' || fallbackEdits.modelSettings) ? { bot: baseline.id } : null,
    )
    const fallbackData = fallbackOptions.data
    const primaryChanged = !!baseline && (connection !== baseline.modelConnectionId || model.trim() !== baseline.model)
    const fallbacks = useMemo(() => {
        if (!baseline || (!fallbackData && !fallbackEdits.modelSettings)) return
        const draft = previewDefinition(baseline, { ...fallbackEdits, modelConnectionId: connection, model })
        return projectBotFallbacks(draft, {
            ...fallbackData,
            connections: fallbackData?.connections.length ? fallbackData.connections : providers,
        }, baseline)
    }, [baseline, fallbackData, fallbackEdits, connection, model, providers])
    const fallbackListSource = fallbacks?.source ?? (baseline && fallbackSource(baseline.modelSettings))
    const fallbackProblem = fallbacks?.dirty
        ? fallbacks.problem
        : primaryChanged && listProblem(baseline.modelSettings.fallbacks, { connectionId: connection, model })
    const skills = useOptions<SkillsOn>(request, 'botSkills', original && bot ? { bot: bot.id } : null)
    const sandboxOptions = useOptions<Sandbox>(
        request,
        'sandbox',
        baseline && (section === 'sandbox' || hasGrants || Object.keys(sandboxFields).length)
            ? { bot: baseline.id }
            : null,
    )
    const locks = sandboxOptions.data?.locks ?? original?.locks
    const sandbox = useMemo(
        () => baseline && sandboxDraft(baseline, sandboxFields, sandboxOptions.data?.options, locks),
        [baseline, sandboxFields, sandboxOptions.data, locks],
    )
    const calls = baseline && callEdits(baseline, slots, editedFace ? face : undefined)
    const modelChanged =
        !!baseline &&
        (primaryChanged || !!Object.keys(tuning).length || !!Object.keys(editedLimits).length)
    const modelOptions = useOptions<ModelContext>(
        request,
        'modelOptions',
        baseline &&
            panel.view === 'edit' &&
            connection &&
            (modelChanged || section === 'model' || section === 'limits' || section === 'compaction')
            ? { connection }
            : null,
    )
    const context = { ...modelOptions.data, locks }
    // An existing bot's settings already come with the models of its connection.
    const newBotModels = useOptions<ModelInfo[]>(request, 'catalog', !bot && connection ? { connection } : null)
    const offered = bot ? modelOptions : newBotModels
    const offeredModels = bot ? modelOptions.data?.catalog : newBotModels.data
    const modelRows = useMemo(() => modelChoices(offeredModels ?? []), [offeredModels])
    const hasDesktop = sandbox?.policy !== 'none' && sandbox?.desktop
    const tuned = baseline && tuneModel(baseline, connection, model, tuning, context, hasDesktop)
    const maximum = tuned?.projection.capabilities?.maxOutputSize
    const tokens = Number(editedLimits.maxOutputTokens ?? original?.maxOutputTokens)
    const limitsProblem =
        limitEdit.problem ||
        (maximum && tokens > maximum ? 'Reduce maximum output tokens to ' + maximum + ' or less.' : '')
    const contextSize = tuned?.projection.capabilities?.contextSize
    const settings = useMemo(
        () => baseline && memoryLimitsDraft(
            baseline,
            fields,
            { locks, contextSize, maxOutputTokens: tokens || maximum || 0 },
            original?.runCeilings,
        ),
        [baseline, fields, locks, contextSize, tokens, maximum, original?.runCeilings],
    )
    const controls = settings && {
        draft: settings,
        fields,
        disabled: saving,
        edit: (patch: Fields) => setFields(current => ({ ...current, ...patch })),
    }
    const callProblem = calls?.voiceProblem || calls?.faceProblem
    const identity = editHandle(original?.handle ?? '', handle)
    const characterChanged = !sameCharacter(original?.character, character)
    const change = original
        ? {
              ...identity.patch,
              ...settings?.edits,
              ...sandbox?.action,
              ...calls?.edits,
              ...tuned?.edits,
              ...(fallbacks?.dirty && fallbackEdits),
              ...limitEdit.patch,
              ...patch(original, name, description, instructions, approval),
              ...botModelChange(original, connection, model),
              ...botPreferences(original, behavior, symbol),
              ...(characterChanged && { avatar: { character: character ?? null } }),
              ...portraitEdit(original, picture, symbol),
          }
        : {}
    const allowed = policy ? botLevels(policy) : []
    const follows = approval === 'space'
    const restricted = !follows && !allowed.some((l) => l.value === approval)
    const applied = policy?.levels.find(
        (l) => l.value === (follows || restricted ? policy.inForce : approval),
    )
    const move = panel.view === 'move'
    const valid = bot
        ? !!original &&
          !identity.invalid &&
          !limitsProblem &&
          !fallbackProblem &&
          !settings?.needs &&
          !callProblem &&
          !sandbox?.problem &&
          !(modelChanged && modelOptions.loading) &&
          (move
              ? parent !== (original.parentBotId ?? '')
              : !!name.trim() &&
                !!model.trim() &&
                !!connection &&
                (hasGrants || Object.keys(change).length > 0))
        : !!key && !!name.trim() && !!connection && !!model.trim()
          && (starter && starter !== 'blank' ? !!preview : !!instructions.trim())
    const initial = providers.length === 1 ? providers[0] : undefined
    const dirty = move
        ? parent !== (original?.parentBotId ?? bot?.parentBotId ?? '')
        : bot
          ? hasGrants || !!settings?.needs || !!sandbox?.problem || !!limitsProblem || !!callProblem || Object.keys(change).length > 0
          : !!(
                name ||
                instructions ||
                parent ||
                connection !== (initial?.id ?? '') ||
                model !== (initial?.defaultModel ?? '')
            )
    const automationGuard: Guard = React.useRef(null)
    const profileGuard: Guard = React.useRef(null)
    const { leave, discard: discardProfile } = useEditorExit(
        profileGuard,
        dirty,
        choosing || saving || !!pending,
        back,
        () => decide('discard'),
    )
    function afterAutomation(next: () => void) {
        if (automationGuard.current) automationGuard.current(next)
        else next()
    }
    React.useImperativeHandle(beforeLeave, () => (next) => afterAutomation(() => profileGuard.current?.(next)))
    function navigateSection(next?: Section) {
        if (next !== section) afterAutomation(() => select(next))
    }
    async function confirm() {
        if (decision === 'discard') {
            discardProfile()
            return
        }
        if (!bot || !decision || saving || dirty) return
        setSaving(true)
        setError('')
        try {
            if (decision === 'duplicate') {
                saved(await request<Bot>('duplicateBot', { bot: bot.id }))
                return
            }
            const result = await request<{ status: string }>(
                decision === 'pause' ? 'pauseBot' : 'resumeBot',
                { bot: bot.id },
            )
            if (result.status !== (decision === 'pause' ? 'paused' : 'active')) {
                setError('Reload the crew to check this bot’s status.')
                return
            }
            saved()
        } catch (e) {
            setError(
                decision === 'duplicate'
                    ? failure(e) + ' Reload Crew to check for a copy before trying again.'
                    : failure(e),
            )
        } finally {
            setSaving(false)
        }
    }
    async function save() {
        if (saving || choosing || broken || !valid) return
        Keyboard.dismiss()
        setSaving(true)
        setError('')
        try {
            if (!bot && starter && starter !== 'blank')
                await request('createBotFromTemplate', {
                    template: starter,
                    name: name.trim(),
                    connection,
                    model: model.trim(),
                    parent: parent || null,
                    key,
                    timeZone: deviceZone(),
                })
            else if (!bot)
                await request('makeBot', {
                    name: name.trim(),
                    key,
                    instructions,
                    connection,
                    model: model.trim(),
                    parent: parent || null,
                })
            else if (move) await request('moveBot', { bot: bot.id, parent: parent || null })
            else
                await request(hasGrants || sandbox?.action ? 'saveSandbox' : 'updateBot', {
                    ...(hasGrants && { stagedGrants: staged }),
                    bot: bot.id,
                    saved: original?.saved,
                    ...modelOptions.data,
                    previousSymbol: original?.emoji ?? '',
                    previousName: original?.name,
                    previousHandle: original?.handle,
                    previousChoice: original?.handleChosen,
                    ...change,
                })
            saved()
        } catch (e) {
            if (e instanceof SandboxGrantError && e.definitionSaved) recover(e.remaining)
            setError(failure(e))
        } finally {
            setSaving(false)
        }
    }
    useBackAction(true, () => {
        if (saving || pending) return
        if (removal) {
            setError('')
            reviewRemoval(undefined)
        } else if (decision) {
            if (!saving) {
                setError('')
                decide(undefined)
            }
        } else if (chooseParent || pickModel) {
            showParent(false)
            showModels(false)
        } else if (voice) {
            showVoice(false)
        } else if (section) {
            navigateSection()
        } else {
            leave(returnToChat)
        }
    })
    if (pending && bot) {
        async function retryGrants() {
            if (saving) return
            setSaving(true)
            try {
                await request('retrySandboxGrants', { bot: bot?.id, remaining: pending })
                saved()
            } catch (e) {
                if (e instanceof SandboxGrantError) recover(e.remaining)
                setError(failure(e))
            } finally {
                setSaving(false)
            }
        }
        return (
            <ScrollView contentContainerStyle={[s.page, c.settings?.page]}>
                <T kind="title">Bot saved</T>
                <T>Pending grants — {Object.keys(pending).length}</T>
                {!!error && <Problem text={error} />}
                <Button title="Retry pending grants" primary disabled={saving} press={retryGrants} />
                <Button title="Leave remaining grants unchanged" disabled={saving} press={() => saved()} />
            </ScrollView>
        )
    }
    if (removal && bot) {
        const target = removal.find((item) => item.id === bot.id)!
        const remove = async (beneath: BeneathChoice | null) => {
            if (dirty || saving || choosing) return
            setSaving(true)
            try {
                const result = await request<{ removed: boolean; id: string }>('removeBot', {
                    bot: target.id,
                    beneath,
                    reviewedCrew: removal,
                })
                if (!result.removed || result.id !== target.id)
                    throw new Error('Removal could not be confirmed.')
                saved()
            } catch (e) {
                setError(failure(e) + ' Cancel and reload Crew before trying again.')
            } finally {
                setSaving(false)
            }
        }
        return (
            <RemoveBot
                places={removal}
                bot={target}
                busy={saving}
                error={error}
                cancel={() => {
                    setError('')
                    reviewRemoval(undefined)
                }}
                remove={remove}
            />
        )
    }
    if (decision) {
        const discard = decision === 'discard',
            copy = decision === 'duplicate',
            stop = decision === 'pause'
        return (
            <ScrollView contentContainerStyle={[s.page, c.settings?.page]}>
                <T kind="title">
                    {discard
                        ? 'Discard changes?'
                        : (copy ? 'Duplicate ' : stop ? 'Pause ' : 'Resume ') + bot?.name + '?'}
                </T>
                <T>
                    {discard
                        ? 'The edits you made here have not been saved.'
                        : copy
                          ? 'This creates an active top-level bot with a new handle, even if the original is paused. It copies instructions, model settings, eligible tool grants and sandbox settings. Chats, schedules, direct reports and the bots chosen to share its sandbox stay with the original.'
                          : stop
                            ? 'For everyone in this space, the bot can’t start new runs or use tools until an admin resumes it. Chat history stays available.'
                            : 'This bot can start new runs and use its granted tools again for everyone in this space.'}
                </T>
                {!!error && <Problem text={error} />}
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button
                        disabled={saving}
                        ref={keep}
                        title={discard ? 'Keep editing' : 'Cancel'}
                        press={() => {
                            setError('')
                            decide(undefined)
                        }}
                    />
                    <Button
                        disabled={saving || (copy && !!error)}
                        title={
                            discard
                                ? 'Discard changes'
                                : copy
                                  ? 'Create copy'
                                  : stop
                                    ? 'Confirm pause'
                                    : 'Confirm resume'
                        }
                        primary={!discard}
                        press={confirm}
                    />
                </View>
            </ScrollView>
        )
    }
    if (chooseParent || pickModel) {
        const rows = chooseParent ? [{ id: '', name: 'Top level' }, ...options] : providers
        return (
            <View style={[s.page, s.fill]}>
                <View style={s.row}>
                    <Button
                        title="Back"
                        icon="‹"
                        press={() => {
                            showParent(false)
                            showModels(false)
                        }}
                    />
                    <T kind="name">{chooseParent ? 'Reports to' : 'Model connection'}</T>
                </View>
                <FlatList
                    data={rows as { id: string; name: string }[]}
                    keyExtractor={(r) => r.id || 'root'}
                    renderItem={({ item: r }) => (
                        <Row
                            title={r.name}
                            active={r.id === (chooseParent ? parent : connection)}
                            press={() => {
                                if (chooseParent) {
                                    setParent(r.id)
                                    showParent(false)
                                } else provider(providers.find((p) => p.id === r.id)!)
                            }}
                        />
                    )}
                />
            </View>
        )
    }

    const saveButton = (
        <Button
            primary
            title={saving ? 'Saving…' : move ? 'Move' : bot ? 'Save' : 'Create'}
            disabled={saving || choosing || broken || !valid}
            press={save}
        />
    )
    const problem = !!error && (
        <Problem text={error} retry={!key && !original ? () => retry((a) => a + 1) : undefined} />
    )
    const portraitAt = (size: number) => bot &&
        (picture && !broken ? (
            <Image
                accessible
                accessibilityLabel="Picture preview"
                source={{ uri: picture }}
                resizeMode="cover"
                onError={() => cannotRead(true)}
                style={{ width: size, height: size, borderRadius: size / 2 }}
            />
        ) : (
            <Face
                bot={{
                    ...bot,
                    fileId: picture === undefined ? original?.fileId : undefined,
                    emoji: picture === undefined ? original?.emoji : symbol.trim(),
                    character,
                }}
                full
                size={size}
            />
        ))
    const portrait = portraitAt(editor.profile)
    const naming = (
        <>
            <T kind="name">Name</T>
            <Input ref={nameField} label="Bot name" value={name} onChangeText={setName} editable={!saving} />
        </>
    )
    const writing = (
        <Input
            label="What should this bot do?"
            multiline
            style={[{ textAlignVertical: 'top' }, c.settings
                ? { height: c.settings.instructions }
                : { minHeight: 125, maxHeight: 270 }]}
            value={instructions}
            // The default detail has no selection until it is used. Native
            // text fields can take focus without a parent capture event.
            onFocus={() => {
                if (panel.view === 'edit' && !section) navigateSection('instructions')
            }}
            onChangeText={setInstructions}
            editable={!saving}
        />
    )
    const models = (
        <>
            {providers.length ? (
                <>
                    <Row
                        title="Model connection"
                        detail={providers.find((p) => p.id === connection)?.name || 'Choose a connection'}
                        press={saving ? undefined : () => showModels(true)}
                    />
                    {!!connection && (
                        <ModelPicker
                            key={connection}
                            label="Model"
                            typed
                            rows={modelRows}
                            value={model || undefined}
                            loading={offered.loading}
                            notice={offered.notice}
                            disabled={saving}
                            choose={setModel}
                            {...{ request, connection }}
                        />
                    )}
                </>
            ) : (
                <>
                    <T>Add a model connection on your server first.</T>
                    <Button title="View connections" press={connections} />
                </>
            )}
        </>
    )
    if (bot && original && !move) {
        if (section === 'tools' && !hasGrants) {
            return (
                <Tools
                    bot={bot}
                    request={request}
                    back={() => select(undefined)}
                    guard={automationGuard}
                    backTitle="Back to profile"
                />
            )
        }
        const originalIndex = characters.get(bot.id) ?? characterIndex(bot.id)
        const surface = c.quiet || character ? c.panel : c.characters?.[originalIndex]?.surface
        const current = { ...original, ...behavior }
        const look = original.sheetFileId
            ? 'Animated character'
            : picture || (picture === undefined && original.fileId)
              ? 'Picture'
              : symbol.trim()
                ? 'Symbol'
                : character ? characterName(character) : 'Original drawing'
        const manager = bots.find((b) => b.id === parent)
        const reports = manager
            ? 'Reports to ' + manager.name
            : parent
              ? 'Manager unavailable'
              : 'Top level'
        const needs: Section | undefined =
            !name.trim() || identity.invalid
                ? 'profile'
                : broken
                  ? 'look'
                  : !connection || !model.trim()
                    ? 'model'
                    : fallbackProblem
                      ? 'fallbacks'
                      : calls?.faceProblem
                        ? 'avatar'
                        : calls?.voiceProblem
                          ? 'voice'
                          : limitsProblem
                            ? 'limits'
                            : sandbox?.problem
                              ? 'sandbox'
                              : settings?.needs
        const defaults =
            (editedLimits.temperature ?? original.temperature ?? '') === '' &&
            (editedLimits.maxOutputTokens ?? original.maxOutputTokens ?? '') === ''
        const changeSwitch = (key: keyof Behavior, title: string, detail?: string) => (
            <View style={s.row}>
                <View style={s.fill}>
                    <T>{title}</T>
                    {!!detail && <T kind="sub">{detail}</T>}
                </View>
                <SettingSwitch
                    accessibilityLabel={title}
                    disabled={
                        saving ||
                        (key === 'memoryEnabled' &&
                            !!locks &&
                            !locks.memoryChangeable &&
                            !locks.memoryEnabled &&
                            !current[key])
                    }
                    value={current[key]}
                    onValueChange={(value) => modify({ ...behavior, [key]: value })}
                />
            </View>
        )
        const renderSection = (key: Section) => {
            switch (key) {
                case 'profile':
                    return (
                        <>
                            {naming}
                            {!name.trim() && <Problem text="Enter a name for this bot." />}
                            <Row
                                title="Handle"
                                face={<Icon name="Pencil" color={c.sub} size={18} />}
                                detail={handle}
                                press={() => chooseHandle(!editingHandle)}
                                active={editingHandle}
                            />
                            {(editingHandle || identity.invalid) && (
                                <>
                                    <T kind="sub">
                                        {original.followsName
                                            ? 'This handle follows the bot name. Once you save a custom handle, renaming the bot will leave the handle unchanged.'
                                            : 'Renaming this bot leaves its handle unchanged.'}
                                    </T>
                                    <Input
                                        label="Bot handle"
                                        autoCapitalize="none"
                                        autoCorrect={false}
                                        value={handle}
                                        onChangeText={setHandle}
                                        editable={!saving}
                                    />
                                    {identity.invalid && (
                                        <Problem text="Use up to 100 lowercase letters, numbers or hyphens. Start and end with a letter or number." />
                                    )}
                                    {handle !== original.handle && (
                                        <Button
                                            title="Revert handle"
                                            disabled={saving}
                                            press={() => setHandle(original.handle)}
                                        />
                                    )}
                                </>
                            )}
                            <T kind="name">Description for other bots</T>
                            <Input
                                label="When to ask this bot"
                                multiline
                                value={description}
                                onChangeText={setDescription}
                                editable={!saving}
                            />
                        </>
                    )
                case 'instructions':
                    return (
                        <>
                            <View style={s.group}>
                                <T kind="name">What should this bot do?</T>
                                {writing}
                            </View>
                            {changeSwitch(
                                'ignoresSpaceInstructions',
                                'Ignore shared space instructions',
                                current.ignoresSpaceInstructions
                                    ? 'Your personal style still applies.'
                                    : 'Space instructions follow these instructions. Your personal style comes last.',
                            )}
                            <ReplyStyle
                                portrait={portrait}
                                surface={surface}
                                instructions={instructions}
                                change={setInstructions}
                                disabled={saving}
                            />
                        </>
                    )
                case 'look':
                    return (
                        <>
                            <LookEditor
                                bot={{ ...bot, fileId: original.fileId, sheetFileId: original.sheetFileId,
                                    emoji: original.emoji, character: original.character }}
                                draft={draft}
                                preview={portraitAt}
                                originalIndex={originalIndex}
                                change={changeLook}
                                revert={characterChanged || 'symbol' in change || 'portrait' in change
                                    ? () => changeLook({ symbol: original.emoji ?? '', character: original.character })
                                    : undefined}
                                choose={choosePicture}
                                generate={() => generate(true)}
                                choosing={choosing}
                                locked={saving || choosing}
                                broken={broken}
                            />
                            {generating && (
                                <GeneratePortrait bot={bot.id} {...{ request, connections }}
                                    close={() => generate(false)}
                                    stage={uri => {
                                        changeLook({ picture: uri, symbol: '', character })
                                        generate(false)
                                    }}
                                />
                            )}
                        </>
                    )
                case 'voice':
                    if (voice) return null
                    return baseline ? (
                        <>
                            <VoiceEditor
                                request={request}
                                slots={slots}
                                change={setSlots}
                                disabled={saving}
                                viewSpace={() => showVoice(true)}
                            />
                            {!!calls?.voiceProblem && <Problem text={calls.voiceProblem} />}
                        </>
                    ) : (
                        <Button title="View space voices" press={() => showVoice(true)} />
                    )
                case 'avatar':
                    return baseline ? (
                        <AvatarEditor
                            request={request}
                            disabled={saving}
                            bot={bot.id}
                            portrait={portrait}
                            review={() => select('look')}
                            face={face}
                            change={(next) => {
                                editFace(true)
                                setFace(next)
                            }}
                            problem={calls?.faceProblem}
                        />
                    ) : (
                        <>
                            {portrait}
                            <T>{original.liveFace ? 'Video configured' : 'Voice only'}</T>
                            <Button title="Review still look" press={() => select('look')} />
                        </>
                    )
                case 'model':
                    return (
                        <>
                            {models}
                            {modelOptions.notice}
                            {tuned?.reset && <T kind="sub">Saving clears settings this model can’t use.</T>}
                            {tuned && modelOptions.data && !!model.trim() && (
                                <ModelEditor
                                    request={request}
                                    projection={tuned.projection}
                                    context={context}
                                    disabled={saving}
                                    reset={(id, value) => {
                                        setConnection(id)
                                        setModel(value)
                                    }}
                                    change={(edit) => tune((current) => ({ ...current, ...edit }))}
                                    retry={modelOptions.refresh}
                                    connect={connections}
                                />
                            )}
                            {!!connection && !model.trim() && (
                                <Problem text="Choose a model or enter its ID." />
                            )}
                        </>
                    )
                case 'fallbacks':
                    return (
                        <>
                            {fallbackOptions.notice}
                            {baseline && fallbacks && fallbackData && (
                                <FallbackEditor
                                    projection={fallbacks}
                                    primaryChanged={primaryChanged}
                                    connectionName={providers.find(item => item.id === connection)?.name}
                                    catalog={fallbackData.spaceModels}
                                    disabled={saving}
                                    refresh={fallbackOptions.refresh}
                                    change={edit => {
                                        setFallbackEdits(edit
                                            ? applyBotFallbackEdit(baseline, fallbackEdits, edit, fallbacks.spaceFallbacks)
                                            : {})
                                    }}
                                />
                            )}
                        </>
                    )
                case 'limits':
                    return (
                        <View style={s.group}>
                            <T kind="sub">For this bot only. Clear a value to use the model default.</T>
                            <T kind="name">Temperature</T>
                            <Input
                                label="Temperature"
                                placeholder="Model default"
                                keyboardType="decimal-pad"
                                autoCorrect={false}
                                value={editedLimits.temperature ?? String(original.temperature ?? '')}
                                onChangeText={(temperature) =>
                                    limits((current) => ({
                                        ...current,
                                        temperature,
                                    }))
                                }
                                editable={!saving}
                            />
                            <T kind="name">Maximum output tokens</T>
                            <Input
                                label="Maximum output tokens"
                                placeholder="Model default"
                                keyboardType="number-pad"
                                value={
                                    editedLimits.maxOutputTokens ?? String(original.maxOutputTokens ?? '')
                                }
                                onChangeText={(maxOutputTokens) =>
                                    limits((current) => ({
                                        ...current,
                                        maxOutputTokens,
                                    }))
                                }
                                editable={!saving}
                            />
                            {modelOptions.notice}
                            {!!limitsProblem ? (
                                <Problem text={limitsProblem} />
                            ) : (
                                !!maximum && <T kind="sub">{tuned?.projection.maxOutputTokens.hint}</T>
                            )}
                        </View>
                    )
                case 'compaction':
                    return controls && (
                        <>
                            {modelOptions.notice}
                            <Compaction {...controls} />
                        </>
                    )
                case 'runs':
                    return controls && <RunLimits {...controls} />
                case 'behavior':
                    return (
                        <>
                            {changeSwitch(
                                'memoryEnabled',
                                'Personal memory',
                                locks && !locks.memoryEnabled && !locks.memoryChangeable
                                    ? settings?.memory.enabled.notice ?? 'This space keeps memory off.'
                                    : locks && current.memoryEnabled === locks.memoryEnabled
                                      ? 'Matches the space default.'
                                      : 'Each person has their own notes.',
                            )}
                            {controls && (current.memoryEnabled || settings?.problems.behavior) && (
                                <NoteLimits {...controls} />
                            )}
                            {controls && baseline && (
                                <MemoryServiceSwitch {...controls} bot={baseline} memoryOn={current.memoryEnabled} />
                            )}
                            <MemorySearch request={request} models={connections} />
                            {controls && <SearchLimits {...controls} />}
                            {baseline && (
                                <Row title="Knowledge" detail="The pages this bot keeps" face={<Icon name="File" color={c.sub} />}
                                    press={() => knowledge(baseline.id)} />
                            )}
                            {settings?.problems.behavior && <Problem text={settings.problems.behavior} />}
                            {changeSwitch('acceptsBotRequests', 'Accept requests from other bots')}
                            {changeSwitch('initiativeAllowed', 'Allow initiative')}
                            {controls && current.initiativeAllowed && (
                                <SkillReviewSettings {...controls} request={request} manageSkills={manageSkills} />
                            )}
                            {changeSwitch('suggestRules', 'Suggest rules')}
                        </>
                    )
                case 'approvals':
                    return (
                        <>
                            <T kind="name">Ask for approval</T>
                            <View style={wrap}>
                                <Button
                                    title="Follow space"
                                    disabled={saving}
                                    press={() => setApproval('space')}
                                    active={follows}
                                />
                                {allowed.map((l) => (
                                    <Button
                                        key={l.value}
                                        title={
                                            l.value === 'writes'
                                                ? 'Writes'
                                                : l.value === 'risky'
                                                  ? 'Risky actions'
                                                  : 'Never'
                                        }
                                        disabled={saving}
                                        press={() => setApproval(l.value)}
                                        active={approval === l.value}
                                    />
                                ))}
                            </View>
                            {restricted && (
                                <T kind="sub">The saved choice is restricted by this space or server.</T>
                            )}
                            {applied && <T kind="sub">{applied.title}</T>}
                            {policy?.locked && (
                                <T kind="sub">This space limits how little a bot can ask.</T>
                            )}
                            {!!policy?.floor && <T kind="sub">{policy.floor}</T>}
                        </>
                    )
                case 'rules':
                case 'routines':
                    return (
                        <BotAutomation
                            key={key}
                            section={key}
                            initialRoutine={key === 'routines' && panel.view === 'edit' ? panel.routine : undefined}
                            guard={automationGuard}
                            role={role}
                            origin={origin}
                            paused={original.status === 'paused'}
                            name={original.name}
                            request={request}
                            bot={bot.id}
                            dirty={dirty}
                            busy={saving}
                            lock={setSaving}
                        />
                    )
                case 'tools':
                    return (
                        <>
                            <T>Save or clear the pending sandbox grants before changing tool access.</T>
                            <Button title="Review pending grants" press={() => select('sandbox')} />
                        </>
                    )
                case 'skills':
                    return <BotSkills request={request} bot={bot} skills={skills} manage={manageSkills} />
                case 'sandbox':
                    return baseline && sandbox && sandboxOptions.data ? (
                        <SandboxAccess
                            data={sandboxOptions.data}
                            saved={baseline}
                            bots={bots}
                            locks={locks}
                            draft={sandbox}
                            fields={sandboxFields}
                            change={(edit) => {
                                setError('')
                                editSandbox((fields) => ({ ...fields, ...edit }))
                            }}
                            disabled={saving}
                            staged={staged}
                            stage={stage}
                        />
                    ) : sandboxOptions.notice
                case 'team':
                    return (
                        <>
                            <T kind="name">{reports}</T>
                            {!baseline && <T>Sandbox policy — {original.sandboxPolicy}</T>}
                            {controls && <BuildLimits {...controls} />}
                            <T kind="name">Availability</T>
                            {['active', 'paused'].includes(original.status) && (
                                <>
                                    <View style={wrap}>
                                        <Button
                                            title={
                                                original.status === 'paused' ? 'Resume bot' : 'Pause bot'
                                            }
                                            disabled={dirty || saving || choosing}
                                            press={() => {
                                                Keyboard.dismiss()
                                                setError('')
                                                decide(original.status === 'paused' ? 'resume' : 'pause')
                                            }}
                                        />
                                        <Button
                                            title="Duplicate bot"
                                            disabled={dirty || saving || choosing}
                                            press={() => {
                                                Keyboard.dismiss()
                                                setError('')
                                                decide('duplicate')
                                            }}
                                        />
                                    </View>
                                    <ExportBot bot={bot} request={request} disabled={dirty || saving || choosing} />
                                    {baseline && (
                                        <Button
                                            title="Remove bot"
                                            disabled={
                                                dirty ||
                                                saving ||
                                                choosing ||
                                                !bots.some((item) => item.id === bot.id)
                                            }
                                            press={() => {
                                                setError('')
                                                reviewRemoval(
                                                    bots.map(({ id, name, parentBotId }) => ({
                                                        id,
                                                        name,
                                                        parentBotId: parentBotId ?? null,
                                                    })),
                                                )
                                            }}
                                        >
                                            <T kind="name" color={c.error}>
                                                Remove bot
                                            </T>
                                        </Button>
                                    )}
                                    {dirty && (
                                        <T kind="sub">
                                            Save or discard edits before changing availability, exporting, copying or
                                            removing this bot.
                                        </T>
                                    )}
                                </>
                            )}
                        </>
                    )
            }
        }
        return (
            <>
                {voice && (
                    <PreferencesEditor
                        panel="voiceOptions"
                        manage
                        space={space}
                        request={request}
                        close={() => showVoice(false)}
                        connections={connections}
                    />
                )}
                <BotProfile
                    backButton={editorBack}
                    name={name.trim() || bot.name}
                    handle={handle || original.handle}
                    portrait={portrait}
                    surface={surface}
                    hasDefinition={!!baseline}
                    summaries={{
                        profile: description.trim() || 'Add a purpose',
                        instructions: instructions.trim() || 'Describe how to reply',
                        look: broken ? 'Choose a different picture' : look,
                        voice:
                            slots.speak || slots.live
                                ? [
                                      slots.live && 'Calls — ' + (slots.live.voice || slots.live.model),
                                      slots.speak &&
                                          'Read aloud — ' + (slots.speak.voice || slots.speak.model),
                                  ]
                                      .filter(Boolean)
                                      .join(', ')
                                : 'Space defaults',
                        avatar: baseline
                            ? face.provider === 'none'
                                ? 'Voice only'
                                : face.provider === 'simli'
                                  ? 'Simli'
                                  : 'Talking Avatar'
                            : original.liveFace
                              ? 'Video configured'
                              : 'Voice only',
                        model: model || 'Choose a model',
                        fallbacks: fallbackProblem || (fallbackListSource === 'space'
                            ? 'Follows the space'
                            : fallbackListSource === 'bot' ? 'Custom order' : 'Primary model only'),
                        limits: limitsProblem || (defaults ? 'Model defaults' : 'Custom model settings'),
                        compaction: settings?.memory.compaction.options.find(option =>
                            option.value === (fields.compaction ?? settings.memory.compaction.value),
                        )?.label ?? 'Choose how to shorten conversations',
                        runs: settings && runKeys.some(key => !settings.limits[key].inherited)
                            ? 'Custom run limits'
                            : 'Follows the space',
                        behavior: current.memoryEnabled ? 'Personal memory on' : 'Personal memory off',
                        approvals: (follows ? 'Space default — ' : '') + (applied?.title || approval),
                        tools: 'Review access and grants',
                        skills: skills.data ? skillsOn(skills.data.skills.length) : 'Choose which skills this bot has',
                        rules: 'This bot and inherited rules',
                        routines: 'Schedules and incoming calls',
                        sandbox: sandbox?.policy === 'named'
                            ? 'Selected bots — ' + sandbox.shared.length
                            : policies[sandbox?.policy ?? original.sandboxPolicy],
                        team: original.status === 'paused' ? 'Paused' : reports,
                    }}
                    selected={section}
                    select={navigateSection}
                    backTitle={backTitle}
                    back={() => afterAutomation(() => leave(returnToChat))}
                    locked={saving || choosing}
                    save={
                        dirty &&
                        (needs && section !== needs ? (
                            <Button title={'Review ' + sections[needs][0]} press={() => select(needs)}>
                                <T color={c.intent}>Review</T>
                            </Button>
                        ) : (
                            saveButton
                        ))
                    }
                    notice={
                        problem ||
                        (section === 'sandbox' && !!sandbox?.problem && <Problem text={sandbox.problem} />) ||
                        (hasGrants && (
                            <T center kind="sub">
                                Pending sandbox grants — {Object.keys(staged).length}
                            </T>
                        )) ||
                        (panel.view === 'edit' && panel.imported && original.status === 'paused' && (
                            <View style={s.panel} accessibilityLiveRegion="polite">
                                <T>This bot was imported paused. Review its settings and permissions before resuming.</T>
                            </View>
                        )) ||
                        (panel.view === 'edit' && panel.copied && (
                            <T kind="name" color={c.live}>
                                Copy created. Review its settings and tool access.
                            </T>
                        ))
                    }
                >
                    {renderSection}
                </BotProfile>
            </>
        )
    }
    return (
        <View style={[s.fill, { maxWidth: c.settings?.page.maxWidth ?? layout.page, width: '100%', alignSelf: 'center' }]}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button ref={editorBack} title={backTitle} icon="‹" disabled={saving || choosing} press={() => leave(returnToChat)} />
                <View style={s.fill}>
                    <T one kind="name">
                        {move ? 'Move bot' : bot ? 'Edit bot' : 'New bot'}
                    </T>
                </View>

                {!!(key || original) && saveButton}
            </View>
            {problem}
            {busy ? (
                <View style={s.inset}>
                    <Pending>Loading bot settings…</Pending>
                </View>
            ) : key || original ? (
                <ScrollView
                    keyboardShouldPersistTaps="handled"
                    keyboardDismissMode="interactive"
                    contentContainerStyle={[s.inset, c.settings?.inset]}
                >
                    {move ? (
                        <View style={s.row}>
                            {portrait}
                            <View style={s.fill}>
                                <T kind="name">{name}</T>
                                <T kind="sub" one>
                                    @{handle}
                                </T>
                            </View>
                        </View>
                    ) : !bot && !starter ? (
                        <View style={s.group}>
                            <T kind="name">Start from</T>
                            <Row title="Start blank" detail="Write the instructions yourself." press={() => setStarter('blank')} />
                            {starters.loading && <Pending>Loading starter templates…</Pending>}
                            {starters.notice}
                            {(starters.data ?? []).map((item) => (
                                <Row
                                    key={item.id}
                                    title={item.name}
                                    detail={item.purpose}
                                    wrap
                                    press={() => {
                                        setStarter(item.id)
                                        setName(item.name)
                                        setPreview(undefined)
                                        setError('')
                                        void request<StarterPreview>('botTemplate', { template: item.id })
                                            .then((body) => {
                                                setPreview(body)
                                                setInstructions(body.instructions)
                                            })
                                            .catch((error) => {
                                                setError(failure(error))
                                                setStarter(undefined)
                                                setPreview(undefined)
                                            })
                                    }}
                                />
                            ))}
                        </View>
                    ) : (
                        <>
                            {naming}
                            {starter && starter !== 'blank' ? (
                                preview ? (
                                    <View style={s.group}>
                                        <T kind="name">Instructions</T>
                                        <T>{preview.instructions}</T>
                                        <T kind="name">Skill</T>
                                        <T one>{preview.skill.name}</T>
                                        <T>{preview.skill.description}</T>
                                        <T>{preview.skill.steps}</T>
                                        <T kind="name">Paused routine</T>
                                        <T>{preview.routine.prompt}</T>
                                        <T kind="sub">This routine stays paused until you turn it on. Nothing connects a tool server.</T>
                                        <Button
                                            title="Choose another start"
                                            press={() => {
                                                setStarter(undefined)
                                                setPreview(undefined)
                                            }}
                                        />
                                    </View>
                                ) : (
                                    <Pending>Loading this starter template…</Pending>
                                )
                            ) : (
                                <>
                                    <T kind="name">Instructions</T>
                                    {writing}
                                </>
                            )}
                            {models}
                        </>
                    )}
                    <Row
                        title="Reports to"
                        detail={bots.find((p) => p.id === parent)?.name || 'Top level'}
                        press={() => showParent(true)}
                    />
                    {move && (
                        <T>
                            Moving this bot also moves its reporting bots. Their available tools may change.
                        </T>
                    )}
                </ScrollView>
            ) : null}
        </View>
    )
}
