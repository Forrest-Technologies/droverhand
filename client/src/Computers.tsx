import { Inspector } from './ScreenNavigation'
import { Pending } from './Feedback'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
    SafeAreaView,
    ScrollView,
    StyleSheet,
    View,
} from 'react-native'
import { failure, type Bot, type Request } from './client'
import { ApiError } from './http'
import type { ConnectorComputer, ConnectorPairing } from './connectors'
import {
    applePhoneSentence,
    botAccessText,
    botChoiceChanged,
    botChoiceConfirmation,
    botOptions,
    companionRelease,
    computerDetail,
    computerStatusText,
    connectorBotArgs,
    expiredCodeSentence,
    filterBotOptions,
    initialBotChoice,
    pairingCommand,
    pairingExpired,
    pairingExpiryLabel,
    permissionLabels,
    phonePairingText,
    removeConfirmation,
    screenText,
    toggleBotChoice,
    type BotChoice,
} from './computerScreen'
import { openExternal } from './bridge'
import Copy from './Copy'
import { desktopSharing } from './desktopSharing'
import { ThisComputer } from './ThisComputer'
import { Button, Input, Problem, SettingSwitch, T, s } from './ui'
import { useTheme } from './theme'

const styles = StyleSheet.create({
    card: {
        padding: 16,
        gap: 8,
        borderRadius: 14,
        borderWidth: StyleSheet.hairlineWidth,
    },
    badge: {
        paddingHorizontal: 8,
        paddingVertical: 4,
        borderRadius: 8,
        alignSelf: 'flex-start',
    },
    command: {
        padding: 12,
        borderRadius: 14,
        borderWidth: StyleSheet.hairlineWidth,
    },
})

type Props = {
    request: Request
    space: string
    /** The signed-in server origin used to build the connector command. */
    origin: string
}

function Badge({ label, allowed }: { label: string; allowed: boolean }) {
    const c = useTheme()
    return (
        <View style={[styles.badge, { backgroundColor: c.over }]}>
            <T kind="sub" color={allowed ? c.live : c.sub}>
                {label}
            </T>
        </View>
    )
}

export default function Computers({ request, space, origin }: Props) {
    const c = useTheme()
    const desktop = desktopSharing()
    const pending = useRef(false)
    const [computers, setComputers] = useState<ConnectorComputer[]>()
    const [loading, setLoading] = useState(true)
    const [loadProblem, setLoadProblem] = useState('')
    const [attempt, setAttempt] = useState(0)
    const [busy, setBusy] = useState('')
    const [problem, setProblem] = useState('')
    const [notice, setNotice] = useState('')
    const [now, setNow] = useState(() => Date.now())

    const [adding, setAdding] = useState(false)
    const [pairing, setPairing] = useState<ConnectorPairing>()

    const [confirmingRemove, setConfirmingRemove] = useState<string>()

    const [choosingId, setChoosingId] = useState<string>()
    const [choice, setChoice] = useState<BotChoice>()
    const [botQuery, setBotQuery] = useState('')
    const [confirmingChoice, setConfirmingChoice] = useState(false)
    const [crew, setCrew] = useState<Bot[]>()
    const [crewLoading, setCrewLoading] = useState(false)
    const [crewProblem, setCrewProblem] = useState('')
    const [crewAttempt, setCrewAttempt] = useState(0)

    useEffect(() => {
        let active = true
        setLoading(true)
        setLoadProblem('')
        request<ConnectorComputer[]>('connectors').then(
            (rows) => {
                if (active) setComputers(rows)
            },
            (error) => {
                if (active) setLoadProblem(failure(error))
            },
        ).finally(() => {
            if (active) setLoading(false)
        })
        return () => {
            active = false
        }
    }, [request, attempt])

    useEffect(() => {
        const timer = setInterval(() => setNow(Date.now()), adding ? 1_000 : 60_000)
        return () => clearInterval(timer)
    }, [adding])

    useEffect(() => {
        if (!choosingId) return
        let active = true
        setCrew(undefined)
        setCrewProblem('')
        setCrewLoading(true)
        request<Bot[]>('bots').then(
            (rows) => {
                if (active) setCrew(rows)
            },
            (error) => {
                if (active) setCrewProblem(failure(error))
            },
        ).finally(() => {
            if (active) setCrewLoading(false)
        })
        return () => {
            active = false
        }
    }, [choosingId, crewAttempt, request])

    // A code belongs to the space it was requested in; leaving that space drops it and any open sheet.
    useEffect(() => {
        setComputers(undefined)
        setAdding(false)
        setPairing(undefined)
        setChoosingId(undefined)
        setChoice(undefined)
        setConfirmingChoice(false)
        setConfirmingRemove(undefined)
        setBotQuery('')
    }, [request])

    const expired = !!pairing && pairingExpired(pairing.expiresAt, now)
    useEffect(() => {
        if (!pairing || !expired || !pairing.code) return
        // Drop the one-time code as soon as it runs out; the sentence stays visible.
        setPairing({ ...pairing, code: '' })
    }, [pairing, expired])

    const refresh = useCallback(() => setAttempt((value) => value + 1), [])

    function reload() {
        if (pending.current) return
        setConfirmingRemove(undefined)
        setProblem('')
        setNotice('')
        setAttempt((value) => value + 1)
    }

    async function run(label: string, action: () => Promise<void>) {
        if (pending.current) return
        pending.current = true
        setProblem('')
        setNotice('')
        setBusy(label)
        try {
            await action()
        } catch (error) {
            setProblem(failure(error))
        } finally {
            pending.current = false
            setBusy('')
        }
    }

    function createCode(label: string) {
        setNow(Date.now())
        void run(label, async () => {
            const created = await request<ConnectorPairing>('createConnectorPairing')
            setPairing(created)
            setNow(Date.now())
        })
    }

    function openPairing() {
        if (pending.current) return
        setAdding(true)
        setPairing(undefined)
        setProblem('')
        setNotice('')
        createCode('Creating a pairing code…')
    }

    function closePairing() {
        if (pending.current) return
        setAdding(false)
        setPairing(undefined)
        setProblem('')
        reload()
    }

    function askRemove(computer: ConnectorComputer) {
        if (pending.current) return
        setProblem('')
        setNotice('')
        setConfirmingRemove(computer.id)
    }

    function removeComputer(computer: ConnectorComputer) {
        void run(`Removing ${computer.name}…`, async () => {
            await request('removeConnector', { connectorId: computer.id, confirmed: true })
            setComputers((rows) => rows?.filter((row) => row.id !== computer.id))
            setConfirmingRemove(undefined)
            setNotice(`Removed ${computer.name}.`)
            // The server no longer accepts this computer's pairing, so its copy here goes too.
            if (desktop?.get().person?.computer === computer.id) void desktop.unpair()
            setAttempt((value) => value + 1)
        })
    }

    const choosing = choosingId ? computers?.find((computer) => computer.id === choosingId) : undefined
    const options = useMemo(
        () => (choosing && crew ? botOptions(choosing, crew) : []),
        [choosing, crew],
    )
    const matches = useMemo(() => filterBotOptions(options, botQuery), [options, botQuery])
    const changed = !!choosing && !!choice && botChoiceChanged(choosing, choice)

    function openChooser(computer: ConnectorComputer) {
        if (pending.current) return
        setChoosingId(computer.id)
        setChoice(initialBotChoice(computer))
        setBotQuery('')
        setConfirmingChoice(false)
        setProblem('')
        setNotice('')
        setCrewAttempt((value) => value + 1)
    }

    function closeChooser() {
        if (pending.current) return
        setChoosingId(undefined)
        setChoice(undefined)
        setConfirmingChoice(false)
        setBotQuery('')
        setProblem('')
    }

    async function commitChoice(computer: ConnectorComputer, next: BotChoice) {
        if (pending.current) return
        pending.current = true
        setProblem('')
        setNotice('')
        setBusy(`Saving bot access for ${computer.name}…`)
        try {
            const saved = await request<ConnectorComputer>(
                'setConnectorBots',
                connectorBotArgs(computer.id, next),
            )
            setComputers((rows) => rows?.map((row) => (row.id === saved.id ? saved : row)))
            setChoosingId(undefined)
            setChoice(undefined)
            setConfirmingChoice(false)
            setNotice(`Saved which bots can use ${saved.name}.`)
        } catch (error) {
            setProblem(failure(error))
            if (error instanceof ApiError && error.status === 404) {
                setChoosingId(undefined)
                setChoice(undefined)
                setConfirmingChoice(false)
                setAttempt((value) => value + 1)
            } else if (error instanceof ApiError && error.status === 400) {
                setConfirmingChoice(false)
                setCrewAttempt((value) => value + 1)
            }
        } finally {
            pending.current = false
            setBusy('')
        }
    }

    const command = pairing && !expired && pairing.code ? pairingCommand(origin, pairing.code) : ''
    const phoneText = pairing && !expired && pairing.code ? phonePairingText(origin, pairing.code) : ''

    return (
        <View style={s.fill}>
            <View style={[s.bar, { borderColor: c.line }]}>
                <View style={s.fill}>
                    <T kind="title" one>
                        Computers
                    </T>
                    <T kind="sub" one>
                        {space}
                    </T>
                </View>
                <Button
                    title="Reload your computers"
                    icon="↻"
                    disabled={loading || !!busy}
                    press={reload}
                />
            </View>
            <View style={[s.fill, s.workspace]}>
                <ScrollView contentContainerStyle={s.inset} keyboardShouldPersistTaps="handled">
                    {!!busy && (
                        <View style={[s.row, { flexWrap: 'wrap' }]} accessibilityLiveRegion="polite">
                            <Pending>{busy}</Pending>
                        </View>
                    )}
                    {!!notice && (
                        <View accessibilityLiveRegion="polite">
                            <T color={c.live}>{notice}</T>
                        </View>
                    )}
                    {!!problem && <Problem text={problem} />}
                    {desktop && (
                        <ThisComputer desktop={desktop} request={request} origin={origin}
                            listed={computers?.map((computer) => computer.id)} changed={refresh} />
                    )}
                    <Button
                        title="Add a computer" mark="Plus" style={s.listAction}
                        primary={!desktop}
                        disabled={!!busy || loading}
                        press={openPairing}
                    />
                    {loading && computers && <Pending>Refreshing your computers…</Pending>}
                    {loading && !computers ? (
                        <View accessibilityLiveRegion="polite">
                            <Pending>Loading your computers…</Pending>
                        </View>
                    ) : computers ? (
                        <>
                            {!!loadProblem && <Problem text={loadProblem} retry={reload} />}
                            {!computers.length && !loadProblem && !desktop && (
                                <T>No computers yet. Pair an Android phone, computer or browser to get started.</T>
                            )}
                            <View style={s.columns}>
                                {computers.map((computer) => {
                                    const removing = confirmingRemove === computer.id
                                    const status = computerStatusText(computer, now)
                                    return (
                                        <View
                                            key={computer.id}
                                            style={[
                                                s.column, styles.card,
                                                { backgroundColor: c.panel, borderColor: c.line },
                                            ]}
                                        >
                                            {removing ? (
                                                <>
                                                    <T kind="name">{computer.name}</T>
                                                    <T>{removeConfirmation(computer.name)}</T>
                                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                        <Button
                                                            title="Cancel removal"
                                                            disabled={!!busy || loading}
                                                            press={() => setConfirmingRemove(undefined)}
                                                        >
                                                            <T>Cancel</T>
                                                        </Button>
                                                        <Button
                                                            title={`Confirm removing ${computer.name}`}
                                                            label="Confirm removal" primary destructive mark="Trash"
                                                            disabled={!!busy || loading}
                                                            press={() => removeComputer(computer)}
                                                        />
                                                    </View>
                                                </>
                                            ) : (
                                                <>
                                                    <View>
                                                        <T kind="name" lines={2}>
                                                            {computer.name}
                                                        </T>
                                                        <T kind="sub" one>
                                                            {computerDetail(computer)}
                                                        </T>
                                                        <T kind="sub" color={computer.connected ? c.live : c.sub}>
                                                            {status}
                                                        </T>
                                                    </View>
                                                    <T kind="sub">{botAccessText(computer)}</T>
                                                    <View style={{ gap: 4 }}>
                                                        <T kind="sub" color={c.ink}>
                                                            Folders
                                                        </T>
                                                        {computer.folders.length ? (
                                                            computer.folders.map((folder) => (
                                                                <T
                                                                    key={`${folder.name}:${folder.path}`}
                                                                    kind="mono"
                                                                    one
                                                                    select
                                                                >
                                                                    {folder.path}
                                                                </T>
                                                            ))
                                                        ) : (
                                                            <T kind="sub">No folders offered.</T>
                                                        )}
                                                    </View>
                                                    <View style={{ gap: 4 }}>
                                                        <T kind="sub" color={c.ink}>
                                                            Agents
                                                        </T>
                                                        <T kind="sub">
                                                            {computer.agents.length
                                                                ? computer.agents.join(', ')
                                                                : 'No agents offered.'}
                                                        </T>
                                                    </View>
                                                    <View style={{ gap: 4 }}>
                                                        <T kind="sub" color={c.ink}>
                                                            Screen
                                                        </T>
                                                        <T kind="sub">{screenText(computer.screen)}</T>
                                                        {!!computer.screen && (
                                                            <T kind="sub">
                                                                A bot can use it once its tools are turned on in
                                                                Crew.
                                                            </T>
                                                        )}
                                                    </View>
                                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                        {permissionLabels(computer).map((permission) => (
                                                            <Badge
                                                                key={permission.key}
                                                                label={permission.label}
                                                                allowed={permission.allowed}
                                                            />
                                                        ))}
                                                    </View>
                                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                                        <Button
                                                            title={`Choose the bots that can use ${computer.name}`}
                                                            disabled={!!busy || loading}
                                                            press={() => openChooser(computer)}
                                                        >
                                                            <T>Choose bots</T>
                                                        </Button>
                                                        <Button
                                                            title={`Remove ${computer.name}`}
                                                            disabled={!!busy || loading}
                                                            press={() => askRemove(computer)}
                                                        >
                                                            <T color={c.error}>Remove</T>
                                                        </Button>
                                                    </View>
                                                </>
                                            )}
                                        </View>
                                    )
                                })}
                            </View>
                        </>
                    ) : !!loadProblem ? (
                        <Problem text={loadProblem} retry={reload} />
                    ) : null}
                </ScrollView>
            </View>

            {adding && (
                <Inspector
                    visible
                    accessibilityLabel="Add a computer"
                    supportedOrientations={['portrait', 'landscape']}
                    onRequestClose={closePairing}
                >
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <View style={s.fill}>
                                <T kind="name" one>
                                    Add a computer
                                </T>
                                <T kind="sub" one>
                                    {space}
                                </T>
                            </View>
                            <Button
                                title="Close add computer"
                                disabled={!!busy}
                                press={closePairing}
                            >
                                <T>Close</T>
                            </Button>
                        </View>
                        <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
                            {!!busy && (
                                <View accessibilityLiveRegion="polite" style={[s.row, { flexWrap: 'wrap' }]}>
                                    <Pending>{busy}</Pending>
                                </View>
                            )}
                            {!!problem && (
                                <Problem
                                    text={problem}
                                    retry={
                                        problem && !pairing
                                            ? () => createCode('Creating a pairing code…')
                                            : undefined
                                    }
                                />
                            )}
                            {pairing && !expired && pairing.code ? (
                                <>
                                    <T>On an Android phone, install DroverHand Companion. In a Chromium browser, install the extension. One page has both.</T>
                                    <Button
                                        title="Get the companion or extension" style={s.listAction}
                                        press={() => openExternal(companionRelease).catch(() =>
                                            setProblem(`Couldn’t open the page. Go to ${companionRelease} in your browser.`))}
                                    >
                                        <T kind="name" color={c.intent}>Get the companion or extension</T>
                                    </Button>
                                    <T>Then enter this server and one-time code there. In the companion, “Paste from clipboard” fills in both.</T>
                                    <T kind="mono" select>{origin}</T>
                                    <T kind="mono" select>{pairing.code}</T>
                                    {!!phoneText && <Copy text={phoneText} label="Copy address and code" />}
                                    <Copy text={pairing.code} label="Copy pairing code" />
                                    <T kind="sub">{pairingExpiryLabel(pairing.expiresAt, now)}</T>
                                    {!!command && (
                                        <>
                                            <T>On a desktop with the connector installed, run this command.</T>
                                            <View style={[styles.command, { backgroundColor: c.panel, borderColor: c.line }]}>
                                                <T kind="mono" select>{command}</T>
                                            </View>
                                            <Copy text={command} label="Copy the command" />
                                        </>
                                    )}
                                    <T kind="sub">{applePhoneSentence}</T>
                                    <T>Only pair devices you trust. What a bot reads can be sent to the server and the bot’s model.</T>
                                </>
                            ) : expired ? (
                                <View accessibilityLiveRegion="polite" style={s.group}>
                                    <T>{expiredCodeSentence}</T>
                                    <Button
                                        title="Get a new code"
                                        primary
                                        disabled={!!busy}
                                        press={() => createCode('Getting a new code…')}
                                    />
                                </View>
                            ) : null}
                        </ScrollView>
                    </SafeAreaView>
                </Inspector>
            )}

            {!!choosingId && (
                <Inspector
                    visible
                    accessibilityLabel="Choose bots"
                    supportedOrientations={['portrait', 'landscape']}
                    onRequestClose={confirmingChoice ? () => {
                        if (pending.current) return
                        setConfirmingChoice(false)
                        setProblem('')
                    } : closeChooser}
                >
                    <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                        <View style={[s.bar, { borderColor: c.line }]}>
                            <Button
                                title={confirmingChoice ? 'Back to bot choices' : 'Back to computers'}
                                icon="‹"
                                disabled={!!busy}
                                press={() => {
                                    if (confirmingChoice) {
                                        setConfirmingChoice(false)
                                        setProblem('')
                                    } else closeChooser()
                                }}
                            />
                            <View style={s.fill}>
                                <T kind="name" one>
                                    {confirmingChoice ? 'Confirm bot access' : 'Choose bots'}
                                </T>
                                <T kind="sub" one>
                                    {choosing?.name ?? space}
                                </T>
                            </View>
                            {!confirmingChoice && (
                                <Button
                                    title="Review bot access"
                                    primary
                                    disabled={!changed || !!busy || crewLoading || !choice}
                                    press={() => {
                                        setProblem('')
                                        setConfirmingChoice(true)
                                    }}
                                >
                                    <T kind="name" color={c.on}>Review</T>
                                </Button>
                            )}
                        </View>
                        <ScrollView contentContainerStyle={s.page} keyboardShouldPersistTaps="handled">
                            {!!busy && (
                                <View accessibilityLiveRegion="polite" style={[s.row, { flexWrap: 'wrap' }]}>
                                    <Pending>{busy}</Pending>
                                </View>
                            )}
                            {!!problem && <Problem text={problem} />}
                            {!choosing || !choice || choosing.id !== choosingId ? (
                                <T>This computer is no longer available. Go back to your computers.</T>
                            ) : confirmingChoice ? (
                                <>
                                    <T>
                                        {botChoiceConfirmation(choosing.name, choice, options)}
                                    </T>
                                    <View style={[s.row, { flexWrap: 'wrap' }]}>
                                        <Button
                                            title="Cancel bot access change"
                                            disabled={!!busy}
                                            press={() => {
                                                setConfirmingChoice(false)
                                                setProblem('')
                                            }}
                                        >
                                            <T>Cancel</T>
                                        </Button>
                                        <Button
                                            title={`Confirm bot access for ${choosing.name}`}
                                            disabled={!!busy}
                                            press={() => void commitChoice(choosing, choice)}
                                        >
                                            <T color={c.error}>Confirm bot access</T>
                                        </Button>
                                    </View>
                                </>
                            ) : (
                                <>
                                    <View style={s.group}>
                                        <T kind="name">Bot access</T>
                                        <View style={s.row}>
                                            <View style={s.fill}>
                                                <T>Only chosen bots can use this computer</T>
                                            </View>
                                            <SettingSwitch
                                                accessibilityLabel="Only chosen bots can use this computer"
                                                value={choice.onlyChosenBots}
                                                disabled={!!busy}
                                                onValueChange={(value) =>
                                                    setChoice({ ...choice, onlyChosenBots: value })
                                                }
                                            />
                                        </View>
                                        <T kind="sub">
                                            {choice.onlyChosenBots
                                                ? 'Only the bots you choose can use this computer, as their tools allow. Other bots lose access.'
                                                : 'Every bot can use this computer, as its tools allow. Your chosen list is kept for when this is on.'}
                                        </T>
                                    </View>
                                    <View style={s.group}>
                                        <T kind="name">Chosen bots</T>
                                        {crewLoading ? (
                                            <View accessibilityLiveRegion="polite">
                                                <Pending>Loading bots…</Pending>
                                            </View>
                                        ) : crewProblem ? (
                                            <Problem
                                                text={crewProblem}
                                                retry={() => setCrewAttempt((value) => value + 1)}
                                            />
                                        ) : !options.length ? (
                                            <T>No bots in this space yet.</T>
                                        ) : (
                                            <>
                                                {!choice.botIds.length && <T kind="sub">No bots chosen.</T>}
                                                <Input
                                                    label="Search bots"
                                                    value={botQuery}
                                                    onChangeText={setBotQuery}
                                                    autoCorrect={false}
                                                    autoCapitalize="none"
                                                />
                                                {!!botQuery && (
                                                    <Button
                                                        title="Clear bot search"
                                                        disabled={!!busy}
                                                        press={() => setBotQuery('')}
                                                    >
                                                        <T>Clear search</T>
                                                    </Button>
                                                )}
                                                {!matches.length ? (
                                                    <T>
                                                        No bots match that search. Clear the search to
                                                        choose another bot.
                                                    </T>
                                                ) : (
                                                    matches.map((option) => {
                                                        const chosen = choice.botIds.includes(option.id)
                                                        return (
                                                            <Button
                                                                key={option.id}
                                                                title={`${option.name}, ${
                                                                    chosen ? 'chosen' : 'not chosen'
                                                                }`}
                                                                active={chosen}
                                                                disabled={!!busy}
                                                                style={[
                                                                    s.item,
                                                                    { justifyContent: 'flex-start' },
                                                                ]}
                                                                press={() =>
                                                                    setChoice(
                                                                        toggleBotChoice(choice, option.id),
                                                                    )
                                                                }
                                                            >
                                                                <View style={s.fill}>
                                                                    <T kind="name" one>
                                                                        {option.name}
                                                                    </T>
                                                                    {!!option.detail && (
                                                                        <T kind="sub" one>
                                                                            {option.detail}
                                                                        </T>
                                                                    )}
                                                                </View>
                                                                {chosen && (
                                                                    <T kind="sub" color={c.live}>
                                                                        Chosen
                                                                    </T>
                                                                )}
                                                            </Button>
                                                        )
                                                    })
                                                )}
                                            </>
                                        )}
                                    </View>
                                </>
                            )}
                        </ScrollView>
                    </SafeAreaView>
                </Inspector>
            )}
        </View>
    )
}
