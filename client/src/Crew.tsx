import { botLevels, type Policy } from './approvals'
import React, { useEffect, useMemo, useState } from 'react'
import {
    ActivityIndicator,
    FlatList,
    Image,
    Keyboard,
    ScrollView,
    View,
    useWindowDimensions,
} from 'react-native'
import { SettingSwitch, Button, Characters, Face, Input, Row, T, Problem, s, Icon } from './ui'
import { useEditorExit, type Guard } from './useEditorExit'
import { useBackAction } from './bridge'
import { characterIndex } from './poses'
import { useTheme } from './theme'
import { type Bot, type Request, type Connection, failure } from './client'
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

type Props = {
    beforeLeave: Guard
    manage: boolean
    configuring?: Bot
    space: string
    bots: Bot[]
    request: Request
    open: (bot: Bot) => void
    reload: () => void
    loading: boolean
    connections: () => void
}
type Panel =
    | { view: 'create' }
    | { view: 'edit' | 'move' | 'tools'; bot: Bot; behavior?: boolean; copied?: boolean }
const wrap = [s.row, { gap: 6, flexWrap: 'wrap' as const }]
export default function Crew({
    beforeLeave,
    manage,
    configuring,
    space,
    bots,
    request,
    open,
    reload,
    loading,
    connections,
}: Props) {
    const [panel, setPanel] = useState<Panel | undefined>(
        manage && configuring ? { view: 'edit', bot: configuring, behavior: true } : undefined,
    )
    const c = useTheme(),
        { width } = useWindowDimensions()
    const characters = React.useContext(Characters)
    const wide = width >= 1080
    const data = useMemo(() => crewRows(bots, wide), [bots, wide])
    const back = () => setPanel(undefined)
    useBackAction(manage && panel?.view === 'tools', back)
    if (manage && panel?.view === 'tools') return <Tools bot={panel.bot} {...{ request, back }} />
    if (manage && panel && panel.view !== 'tools')
        return (
            <Profile
                key={panel.view === 'create' ? 'new' : panel.bot.id}
                {...{ beforeLeave, panel, request, bots, back, connections }}
                saved={(copy) => {
                    if (copy) setPanel({ view: 'edit', bot: copy, copied: true })
                    else back()
                    reload()
                }}
            />
        )
    return (
        <View style={[s.fill, { width: '100%', maxWidth: 900, alignSelf: 'center' }]}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <View style={s.fill}>
                    <T kind="title">Crew</T>
                    <T kind="sub" one>
                        {space}
                    </T>
                </View>
                <Button title="Reload crew" icon="↻" press={reload} disabled={loading} />
                {manage && <Button title="New bot" primary press={() => setPanel({ view: 'create' })} />}
            </View>
            <FlatList
                contentContainerStyle={s.inset}
                data={data}
                keyExtractor={(row) => row[0].bot.id}
                renderItem={({ item: row }) => {
                    const paired = row.length === 2
                    return (
                        <View style={{ flexDirection: 'row', gap: 16 }}>
                            {row.map(({ bot: b, depth, count }) => {
                                const parent = bots.find((p) => p.id === b.parentBotId)
                                const colors =
                                    c.characters?.[characters.get(b.id) ?? characterIndex(b.id)]
                                const compact = width < 390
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
                                                    backgroundColor: colors?.surface ?? c.panel,
                                                    flex: 1,

                                                    gap: 12,
                                                    borderWidth: 1,
                                                    borderColor: c.line,
                                                },
                                            ]}
                                        >
                                            <View
                                                style={[
                                                    s.row,
                                                    {
                                                        gap: compact ? 12 : 17,
                                                        flexDirection: paired ? 'column' : 'row',
                                                    },
                                                ]}
                                            >
                                                <Face
                                                    full
                                                    bot={b}
                                                    size={paired ? 115 : wide ? 122 : compact ? 78 : 94}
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
                                                        marginTop: 'auto',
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
                                                {manage && (
                                                    <>
                                                        <Button
                                                            title={'Edit ' + b.name}
                                                            style={{
                                                                flexDirection: 'row',
                                                                gap: 6,
                                                                paddingHorizontal: 9,
                                                            }}
                                                            press={() =>
                                                                setPanel({ view: 'edit', bot: b })
                                                            }
                                                        >
                                                            <Icon
                                                                name="Controls"
                                                                color={c.sub}
                                                                size={18}
                                                            />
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
                                                    </>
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
    beforeLeave,
    panel,
    request,
    bots,
    back,
    saved,
    connections,
}: {
    beforeLeave: Guard
    panel: Panel
    request: Request
    bots: Bot[]
    back: () => void
    saved: (copy?: Bot) => void
    connections: () => void
}) {
    const c = useTheme()
    const bot = panel.view === 'create' ? undefined : panel.bot
    const [policy, setPolicy] = useState<Policy>()
    const [handle, setHandle] = useState(''),
        [editingHandle, chooseHandle] = useState(false)
    const [original, setOriginal] = useState<Definition>()
    const [decision, decide] = useState<'pause' | 'resume' | 'discard' | 'duplicate'>()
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
    const [providers, setProviders] = useState<Connection[]>([]),
        [key, setKey] = useState('')
    const [picture, preview] = useState<string | null>()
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
                preview(result.uri)
                cannotRead(false)
                setSymbol('')
            }
        } catch (e) {
            setError(failure(e))
        } finally {
            selecting(false)
        }
    }
    function chooseSymbol(value: string) {
        preview(null)
        cannotRead(false)
        setSymbol(value)
    }
    const [symbol, setSymbol] = useState(''),
        [customize, toggle] = useState(false)
    const [tuning, tune] = useState(false),
        [editedLimits, limits] = useState<LimitEdit>({})
    const [behavior, modify] = useState<Partial<Behavior>>({}),
        [advanced, expand] = useState(panel.view === 'edit' && !!panel.behavior)
    const [catalog, pickCatalog] = useState(false)
    const [chooseParent, showParent] = useState(false),
        [pickModel, showModels] = useState(false)
    const options = managers(bots, bot?.id)
    const [saving, setSaving] = useState(false)
    function provider(item: Connection) {
        if (connection !== item.id) {
            setConnection(item.id)
            setModel(
                original?.modelConnectionId === item.id ? original.model : (item.defaultModel ?? ''),
            )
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
                    request<Definition>('definition', { bot: bot.id }),
                    panel.view === 'move' ? Promise.resolve([]) : request<Connection[]>('connections'),
                    panel.view === 'move' ? undefined : request<Policy>('approvals'),
                ])
                if (!active) return
                setPolicy(rules)
                setProviders(list)
                setConnection(details.modelConnectionId)
                setModel(details.model)
                setOriginal(details)
                setHandle(details.handle)
                limits({})
                preview(undefined)
                cannotRead(false)
                setSymbol(details.emoji ?? '')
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
    const identity = editHandle(original?.handle ?? '', handle)
    const change = original
        ? {
              ...identity.patch,
              ...limitEdit.patch,
              ...patch(original, name, description, instructions, approval),
              ...botModelChange(original, connection, model),
              ...botPreferences(original, behavior, symbol),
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
          !limitEdit.problem &&
          (move
              ? parent !== (original.parentBotId ?? '')
              : !!name.trim() && !!model.trim() && !!connection && Object.keys(change).length > 0)
        : !!key && !!name.trim() && !!connection && !!model.trim() && !!instructions.trim()
    const initial = providers.length === 1 ? providers[0] : undefined
    const dirty = move
        ? parent !== (original?.parentBotId ?? bot?.parentBotId ?? '')
        : bot
          ? !!limitEdit.problem || Object.keys(change).length > 0
          : !!(
                name ||
                instructions ||
                parent ||
                connection !== (initial?.id ?? '') ||
                model !== (initial?.defaultModel ?? '')
            )
    const { leave, discard: discardProfile } = useEditorExit(
        beforeLeave,
        dirty,
        choosing || saving,
        back,
        () => decide('discard'),
    )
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
            if (!bot)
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
                await request('updateBot', {
                    bot: bot.id,
                    previousSymbol: original?.emoji ?? '',
                    previousName: original?.name,
                    previousHandle: original?.handle,
                    previousChoice: original?.handleChosen,
                    ...change,
                })
            saved()
        } catch (e) {
            setError(failure(e))
        } finally {
            setSaving(false)
        }
    }
    useBackAction(true, () => {
        if (decision) {
            if (!saving) {
                setError('')
                decide(undefined)
            }
        } else if (catalog) {
            pickCatalog(false)
        } else if (chooseParent || pickModel) {
            showParent(false)
            showModels(false)
        } else {
            leave()
        }
    })
    if (decision) {
        const discard = decision === 'discard',
            copy = decision === 'duplicate',
            stop = decision === 'pause'
        return (
            <ScrollView contentContainerStyle={s.page}>
                <T kind="title">
                    {discard
                        ? 'Discard changes?'
                        : (copy ? 'Duplicate ' : stop ? 'Pause ' : 'Resume ') + bot?.name + '?'}
                </T>
                <T>
                    {discard
                        ? 'The edits you made here have not been saved.'
                        : copy
                          ? 'This creates an active top-level bot with a new handle, even if the original is paused. It copies instructions, model settings, eligible tool grants and sandbox sharing. Chats, schedules and direct reports stay with the original.'
                          : stop
                            ? 'For everyone in this space, the bot can’t start new runs or use tools until an admin resumes it. Chat history stays available.'
                            : 'This bot can start new runs and use its granted tools again for everyone in this space.'}
                </T>
                {!!error && <Problem text={error} />}
                <View style={[s.row, { flexWrap: 'wrap' }]}>
                    <Button
                        disabled={saving}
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
    if (catalog)
        return (
            <ModelPicker
                {...{ connection, model, request }}
                close={() => pickCatalog(false)}
                choose={(v) => {
                    setModel(v)
                    pickCatalog(false)
                }}
            />
        )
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
    return (
        <View style={[s.fill, { maxWidth: 780, width: '100%', alignSelf: 'center' }]}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <Button
                    title="Back to crew"
                    icon="‹"
                    disabled={saving || choosing}
                    press={() => leave()}
                />
                <View style={s.fill}>
                    <T one kind="name">
                        {move ? 'Move bot' : bot ? 'Edit bot' : 'New bot'}
                    </T>
                </View>
                <Button
                    primary
                    title={saving ? 'Saving…' : move ? 'Move' : bot ? 'Save' : 'Create'}
                    disabled={saving || choosing || broken || !valid}
                    press={save}
                />
            </View>
            {!!error && (
                <Problem
                    text={error}
                    retry={!key && !original ? () => retry((a) => a + 1) : undefined}
                />
            )}
            {busy ? (
                <ActivityIndicator color={c.intent} />
            ) : (
                <ScrollView
                    keyboardShouldPersistTaps="handled"
                    keyboardDismissMode="interactive"
                    contentContainerStyle={s.inset}
                >
                    {panel.view === 'edit' && panel.copied && (
                        <T kind="name" color={c.live}>
                            Copy created. Review its settings and tool access.
                        </T>
                    )}
                    {bot && (
                        <View style={s.row}>
                            {picture && !broken ? (
                                <Image
                                    accessibilityLabel="Picture preview"
                                    source={{ uri: picture }}
                                    resizeMode="cover"
                                    onError={() => cannotRead(true)}
                                    style={{ width: 76, height: 76, borderRadius: 38 }}
                                />
                            ) : (
                                <Face
                                    bot={{
                                        ...bot,
                                        fileId: picture === undefined ? original?.fileId : undefined,
                                        emoji: symbol.trim(),
                                    }}
                                    full
                                    size={76}
                                />
                            )}
                            <View style={s.fill}>
                                <T kind="name">{name || bot.name}</T>
                                {!move && original && ['active', 'paused'].includes(original.status) ? (
                                    <T kind="sub">
                                        {original.status === 'paused' ? 'Paused' : 'Active'}
                                    </T>
                                ) : (
                                    <T kind="sub" one>
                                        {bot.handle}
                                    </T>
                                )}
                            </View>
                            {!move && original && !original.liveFace && !original.sheetFileId && (
                                <Button
                                    title={customize ? 'Hide look' : 'Change look'}
                                    disabled={saving}
                                    press={() => toggle(!customize)}
                                />
                            )}
                        </View>
                    )}
                    {bot && !move && original && ['active', 'paused'].includes(original.status) && (
                        <>
                            <View style={wrap}>
                                <Button
                                    title={original.status === 'paused' ? 'Resume bot' : 'Pause bot'}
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
                            {dirty && (
                                <T kind="sub">
                                    Save or discard edits before pausing, resuming or copying.
                                </T>
                            )}
                        </>
                    )}
                    {customize && (
                        <View style={[s.panel, { backgroundColor: c.panel }]}>
                            <T kind="name">Picture for this bot</T>
                            <T kind="sub">
                                Save to share this look with the space. Pictures are cropped to a square.
                            </T>
                            <Button
                                title={choosing ? 'Choosing…' : 'Choose picture'}
                                disabled={saving || choosing}
                                press={choosePicture}
                            />
                            {broken && (
                                <T color={c.error}>
                                    Couldn’t read that picture. Choose a different file.
                                </T>
                            )}
                            {picture !== undefined && (
                                <Button
                                    title="Revert look"
                                    disabled={saving}
                                    press={() => {
                                        preview(undefined)
                                        cannotRead(false)
                                        setSymbol(original?.emoji ?? '')
                                        setError('')
                                    }}
                                />
                            )}
                            <T kind="name">Bot symbol</T>
                            <View style={wrap}>
                                {['🌿', '🛠️', '🪐', '🧭', '🦊', '🔭'].map((v) => (
                                    <Button
                                        key={v}
                                        title={v}
                                        disabled={saving || choosing}
                                        active={symbol === v}
                                        press={() => chooseSymbol(v)}
                                    />
                                ))}
                            </View>
                            <Input
                                label="Custom symbol"
                                maxLength={16}
                                autoCorrect={false}
                                autoCapitalize="none"
                                value={symbol}
                                editable={!saving && !choosing}
                                onChangeText={chooseSymbol}
                            />
                            <Button
                                title="Use drawn character"
                                active={!symbol && !picture && (!original?.fileId || picture === null)}
                                disabled={saving || choosing}
                                press={() => chooseSymbol('')}
                            />
                        </View>
                    )}
                    {!move && (
                        <>
                            <T kind="name">Name</T>
                            <Input
                                label="Bot name"
                                value={name}
                                onChangeText={setName}
                                editable={!saving}
                            />
                            {original && (
                                <>
                                    <Row
                                        title="Handle"
                                        detail={original.handle}
                                        press={() => chooseHandle(!editingHandle)}
                                        active={editingHandle}
                                    />
                                    {editingHandle && (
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
                                </>
                            )}
                            <T kind="name">Instructions</T>
                            <Input
                                label="What should this bot do?"
                                multiline
                                style={{ minHeight: 125, maxHeight: 270, textAlignVertical: 'top' }}
                                value={instructions}
                                onChangeText={setInstructions}
                                editable={!saving}
                            />
                            {bot ? (
                                <>
                                    <T kind="name">Description for other bots</T>
                                    <Input
                                        label="When to ask this bot"
                                        multiline
                                        value={description}
                                        onChangeText={setDescription}
                                        editable={!saving}
                                    />
                                    {policy && (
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
                                                <T kind="sub">
                                                    The saved choice is restricted by this space or
                                                    server.
                                                </T>
                                            )}
                                            {applied && <T kind="sub">{applied.title}</T>}
                                            {policy.locked && (
                                                <T kind="sub">
                                                    This space limits how little a bot can ask.
                                                </T>
                                            )}
                                            {!!policy.floor && <T kind="sub">{policy.floor}</T>}
                                        </>
                                    )}
                                    {original && (
                                        <>
                                            <Row
                                                title="Bot behavior"
                                                detail={
                                                    advanced
                                                        ? 'Hide options'
                                                        : 'Memory, requests and instructions'
                                                }
                                                press={() => expand(!advanced)}
                                            />
                                            {advanced && (
                                                <View style={[s.panel, { backgroundColor: c.panel }]}>
                                                    <View style={s.row}>
                                                        <View style={s.fill}>
                                                            <T>Personal memory</T>
                                                            <T kind="sub">
                                                                Applies to everyone using this bot. Each
                                                                person has their own notes.
                                                            </T>
                                                        </View>
                                                        <SettingSwitch
                                                            accessibilityLabel="Personal memory"
                                                            disabled={saving}
                                                            value={
                                                                behavior.memoryEnabled ??
                                                                original.memoryEnabled
                                                            }
                                                            onValueChange={(memoryEnabled) =>
                                                                modify({ ...behavior, memoryEnabled })
                                                            }
                                                        />
                                                    </View>
                                                    {(
                                                        [
                                                            [
                                                                'acceptsBotRequests',
                                                                'Accept requests from other bots',
                                                            ],
                                                            ['initiativeAllowed', 'Allow initiative'],
                                                            ['suggestRules', 'Suggest rules'],
                                                            [
                                                                'ignoresSpaceInstructions',
                                                                'Ignore shared space instructions',
                                                            ],
                                                        ] as const
                                                    ).map(([key, title]) => (
                                                        <View
                                                            key={key}
                                                            style={[s.row, { minHeight: 48 }]}
                                                        >
                                                            <View style={s.fill}>
                                                                <T>{title}</T>
                                                            </View>
                                                            <SettingSwitch
                                                                accessibilityLabel={title}
                                                                disabled={saving}
                                                                value={behavior[key] ?? original[key]}
                                                                onValueChange={(value) =>
                                                                    modify({ ...behavior, [key]: value })
                                                                }
                                                            />
                                                        </View>
                                                    ))}
                                                    <T kind="name">Sandbox policy</T>
                                                    <T>{original.sandboxPolicy}</T>
                                                </View>
                                            )}
                                        </>
                                    )}
                                </>
                            ) : null}
                            {providers.length ? (
                                <>
                                    <Row
                                        title="Model connection"
                                        detail={
                                            providers.find((p) => p.id === connection)?.name ||
                                            'Choose a connection'
                                        }
                                        press={saving ? undefined : () => showModels(true)}
                                    />
                                    {connection && (
                                        <>
                                            <View style={[s.row, { justifyContent: 'space-between' }]}>
                                                <T kind="name">Model</T>
                                                <Button
                                                    title="Choose model"
                                                    disabled={saving}
                                                    press={() => pickCatalog(true)}
                                                />
                                            </View>
                                            <Input
                                                label="Model identifier"
                                                autoCorrect={false}
                                                autoCapitalize="none"
                                                value={model}
                                                onChangeText={setModel}
                                                editable={!saving}
                                            />
                                            {original && (
                                                <>
                                                    <Row
                                                        title="Model settings"
                                                        detail={
                                                            tuning
                                                                ? 'Hide settings'
                                                                : limitEdit.problem ||
                                                                  'Temperature and answer length'
                                                        }
                                                        active={tuning}
                                                        press={() => tune(!tuning)}
                                                    />
                                                    {tuning && (
                                                        <View style={s.group}>
                                                            <T kind="sub">
                                                                For this bot only. Clear a value to use
                                                                the model default.
                                                            </T>
                                                            <T kind="name">Temperature</T>
                                                            <Input
                                                                label="Temperature"
                                                                keyboardType="decimal-pad"
                                                                autoCorrect={false}
                                                                value={
                                                                    editedLimits.temperature ??
                                                                    String(original.temperature ?? '')
                                                                }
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
                                                                keyboardType="number-pad"
                                                                value={
                                                                    editedLimits.maxOutputTokens ??
                                                                    String(
                                                                        original.maxOutputTokens ?? '',
                                                                    )
                                                                }
                                                                onChangeText={(maxOutputTokens) =>
                                                                    limits((current) => ({
                                                                        ...current,
                                                                        maxOutputTokens,
                                                                    }))
                                                                }
                                                                editable={!saving}
                                                            />
                                                            {!!limitEdit.problem && (
                                                                <Problem text={limitEdit.problem} />
                                                            )}
                                                        </View>
                                                    )}
                                                </>
                                            )}
                                        </>
                                    )}
                                </>
                            ) : (
                                <>
                                    <T>Add a model connection on your server first.</T>
                                    <Button title="View connections" press={connections} />
                                </>
                            )}
                        </>
                    )}
                    {(!bot || move) && (
                        <Row
                            title="Reports to"
                            detail={bots.find((p) => p.id === parent)?.name || 'Top level'}
                            press={() => showParent(true)}
                        />
                    )}
                    {move && (
                        <T>
                            Moving this bot also moves its reporting bots. Their available tools may
                            change.
                        </T>
                    )}
                </ScrollView>
            )}
        </View>
    )
}
