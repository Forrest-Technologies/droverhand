import { DiscardChanges } from './AutomationControls'
import { useEditorExit, type Guard } from './useEditorExit'
import { focusControl, Pending } from './Feedback'
import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
    AppState,
    FlatList,
    Platform,
    SafeAreaView,
    ScrollView,
    StatusBar,
    Text,
    TextInput,
    View,
    useColorScheme,
    useWindowDimensions,
} from 'react-native'
import { desktopLayout, desktopTheme, settingsLayout } from './desktop'
import { useWorkspaceZoom } from './deviceSettings'
import { rosterPins } from './rosterPins'
import { changes, inboxTitle, mergeThreadTitle, sidebarTitles } from './signals'
import {
    fileSharing,
    nextSubscription,
    type Signal,
    call,
    failure,
    type Bot,
    type Person,
    type Project,
    type Request,
    type SetupStatus,
    type Space,
    type Thread,
} from './client'
import AppearancePanel from './AppearancePanel'
import { useAppearance, useReducedMotion } from './useAppearance'
import { builtinThemes } from './palette'
import WorkspaceSetting from './WorkspaceSettings'
import FileStorageSetting from './FileStorageSetting'
import MemoryModelsSetting from './MemoryModelsSetting'
import { Theme, entryMarkSize, layout, palette, useTheme, initial, type Choice } from './theme'
import { BrandMark, Button, Face, Icon, Pictures, Characters, Input, Problem, Row, T, ringRoom, s } from './ui'
import Crew, { type CrewPanel } from './Crew'
import Runs from './Runs'
import { Menu, type MenuItem } from './KnowledgePieces'
import { officeLooks } from './character'
import { charactersFor } from './poses'
import { DialogShade } from './Modal'
import { PersonalPreferences, PreferenceEditor, SpacePreferences } from './Preferences'
import { NotificationContent, useNotificationContent } from './NotificationChoices'
import { NotificationOnboarding, watchInbox } from './Notifications'
import SpaceRoutines from './SpaceRoutines'
import Usage from './Usage'
import { ChatDisplay, ChatWidthMenu, useChatDisplay } from './ChatDisplay'
import About from './About'
import Connections from './Connections'
import Skills from './SkillScreens'
import LibraryScreen from './LibraryScreen'
import PagesScreen from './PagesScreen'
import { alertsFor, appAlerts, prepareAlert, sendAlert, whileHidden, type Notice } from './appAlerts'
import Computers from './Computers'
import { desktopSharing } from './desktopSharing'
import { SharingBar } from './ThisComputer'
import { AccountForm, AccountOptions, ChangePassword, type AccountEntry } from './AccountForms'
import FirstAccount from './FirstAccount'
import { Connect, ServerChoice } from './ServerChoice'
import FirstBot from './FirstBot'
import ProjectView from './ProjectView'
import ProjectsDesk from './ProjectsDesk'
import { useConversationSearch } from './useConversationSearch'
import type { ProjectHit } from './search'
import KnowledgeScreen, { type KnowledgePlace } from './KnowledgeScreen'
import { PageLinks } from './pageLinks'
import { pagePlace } from './lookups'
import { detachProject } from './project'
import type { ReadingPosition } from './reading'
import Chat from './Chat'
import type { AttachedDraft, UnconfirmedSend } from './ChatComposer'
import { useShareReview } from './ShareReview'
import Inbox from './Inbox'
import Jump from './Jump'
import { groupSize, type Place } from './jumpSearch'
import type { FindRequest } from './conversationFind'
import { holdFocus, revealFocus, watchFindKeys } from './findPlatform'
import { createFindShortcuts } from './findShortcuts'
import SideChats from './SideChats'
import { syncSystemBars, useBackAction } from './bridge'
import { linux } from './hostPlatform'
import { addresses } from './browserHistory'
import { NavigationContext, ScreenNavigation } from './ScreenNavigation'
import {
    chatPath, connections, crewPath, knowledgePath, pagesPath, projectPath, linkedChat, readScreen, recordsPath, settingsPath, dock, workspaceNavigation,
    type ConnectionTab, type RecordsTab, type Screen, type Setting, type Tab,
} from './screenRoutes'

const closedSetup: SetupStatus = { open: false, requiresCode: false }
const alreadySetUp = 'This server is already set up. Sign in to continue.'
const initialStep = Platform.OS === 'web' ? 'browser' : 'connect'

export default function App({ sessionChanged = false }: { sessionChanged?: boolean } = {}) {
    const scheme = useColorScheme()
    const reducedMotion = useReducedMotion()
    const [catalog, setCatalog] = useState<Choice[]>([])
    useEffect(() => {
        call<Choice[]>('themes')
            .then(themes => setCatalog(themes.length ? themes : builtinThemes()))
            .catch(() => setCatalog(builtinThemes()))
    }, [])
    const c = useMemo(() => palette(initial, catalog, scheme === 'light', { reducedMotion }),
        [catalog, scheme, reducedMotion])
    const [person, setPerson] = useState<Person>()
    const [address, setAddress] = useState('')
    const [serverStep, setServerStep] = useState<'browser' | 'connect' | 'checked'>(initialStep)
    const [busy, setBusy] = useState(true),
        [error, setError] = useState('')
    const [offline, setOffline] = useState(false)
    const [space, setSpace] = useState<Space>()
    const [passwordReset, setPasswordReset] = useState(false)
    const [setup, setSetup] = useState<SetupStatus>()
    const changeServer = serverStep === 'browser' ? undefined : () => {
        setError('')
        setSetup(undefined)
        setServerStep('connect')
    }
    async function checkSetup(server: string, manual: boolean) {
        setBusy(true)
        setError('')
        setAddress(server)
        setSetup(undefined)
        try {
            const status = await call<SetupStatus>('setupStatus', { server })
            setSetup(status)
            if (manual && !status.open) setError(alreadySetUp)
        } catch {
            setError('Couldn’t check this server. Sign in or check setup again.')
        } finally {
            setBusy(false)
        }
    }
    function enter(account: Person, reset = false) {
        setPasswordReset(reset)
        setPerson(account)
        setSpace(account.spaces[0])
        setError('')
        setOffline(false)
    }
    useEffect(() => {
        call<string | null>('address')
            .then(async (value) => {
                if (!value) return
                setAddress(value)
                if (sessionChanged) {
                    setError('Your session changed in another tab. Sign in again to continue.')
                    return
                }
                const previous = await call<Person | null>('resume', { address: value })
                if (previous) enter(previous)
                else if (serverStep === 'browser') await checkSetup(value, false)
            })
            .catch((e) => {
                setError(failure(e))
                setOffline(true)
            })
            .finally(() => setBusy(false))
    }, [])
    // An app that started with Windows can be ahead of the network, and nobody sees it fail.
    const waiting = offline && !busy && !person && serverStep === 'connect' && !!appAlerts()?.on()
    const entered = React.useEffectEvent(enter)
    useEffect(() => {
        if (!waiting) return
        // Without a session, only a person can sign in again.
        return whileHidden(AppState, async () => {
            const server = address || await call<string | null>('address')
            return { server, previous: server ? await call<Person | null>('resume', { address: server }) : null }
        }, ({ server, previous }) => {
            if (server) setAddress(server)
            if (previous) return entered(previous)
            // The server answered, so the connection is no longer the problem.
            setOffline(false)
            setError('')
        })
    }, [waiting, address])
    useEffect(() => {
        if (busy || (person && space)) return
        return fileSharing()?.watch(false, review => {
            if (review && 'problem' in review) setError(review.problem)
        })
    }, [busy, person, space])
    async function logout(message = '') {
        await call('logout')
        addresses?.write('/sign-in', true)
        setError(message)
        setSetup(closedSetup)
        setServerStep(initialStep)
        setSpace(undefined)
        setPerson(undefined)
    }
    useEffect(() => {
        if (!person || !space) syncSystemBars(c.light)
    }, [c.light, person, space])
    if (!busy && person && space) return (
        <ThemedWorkspace
            key={JSON.stringify([address, person.userId, person.account, space.id])}
            firstRun={!!setup?.open && space === person.spaces[0]}
            {...{ space, person, setSpace, logout, address, catalog, scheme, reducedMotion, passwordReset, setPasswordReset }}
        />
    )
    return (
        <Theme.Provider value={c}>
            <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                <StatusBar barStyle={c.light ? 'dark-content' : 'light-content'} />
                {busy ? (
                    <View style={[s.fill, s.center]}>
                        <View accessible accessibilityRole="image" accessibilityLabel="Opening DroverHand…">
                            <BrandMark size={entryMarkSize} />
                        </View>
                        <Pending slow="Still waiting for the server to open DroverHand." />
                    </View>
                ) : !person && serverStep === 'connect' ? (
                    <Connect initial={address} error={error} setError={setError} connected={server => {
                        setServerStep('checked')
                        void checkSetup(server, false)
                    }} />
                ) : !person && setup?.open ? (
                    <FirstAccount
                        server={address}
                        requiresCode={setup.requiresCode}
                        changeServer={changeServer}
                        enter={enter}
                        signIn={(closed) => {
                            setSetup(closed ? closedSetup : undefined)
                            if (closed) setError(alreadySetUp)
                        }}
                    />
                ) : !person ? (
                    <Login
                        {...{ enter, address, error, setError, changeServer }}
                        checkSetup={setup ? undefined : () => checkSetup(address, true)}
                    />
                ) : (
                    <View style={s.page}>
                        <T kind="title">No spaces available</T>
                        <T>Ask a space administrator to invite you.</T>
                        <Button
                            title="Sign out"
                            press={() => logout().catch((e) => setError(failure(e)))}
                        />
                        {!!error && <Problem text={error} />}
                    </View>
                )}
            </SafeAreaView>
        </Theme.Provider>
    )
}
function Login({
    checkSetup,
    address,
    changeServer,
    enter,
    error,
    setError,
}: {
    checkSetup?: () => void
    address: string
    changeServer?: () => void
    enter: (p: Person, reset?: boolean) => void
    error: string
    setError: (s: string) => void
}) {
    const c = useTheme()
    const [height, setHeight] = useState(0)
    const compact = height > 0 && height < 646
    const short = height > 0 && height <= 435
    const form = React.useRef<React.ComponentRef<typeof ScrollView>>(null)
    const passwordInput = React.useRef<React.ComponentRef<typeof TextInput>>(null)
    const [email, setEmail] = useState(''),
        [password, setPassword] = useState(''),
        [busy, setBusy] = useState(false)
    const [entry, setEntry] = useState<AccountEntry>()
    const [notice, setNotice] = useState('')
    if (entry) return (
        <AccountForm {...entry} changeServer={changeServer} initialEmail={email} enter={enter} back={(resetEmail) => {
            if (resetEmail) {
                setEmail(resetEmail)
                setNotice('Password changed. Sign in with your new password.')
            }
            setEntry(undefined)
        }} />
    )
    const options = (
        <AccountOptions server={address} disabled={busy} open={next => {
            setPassword('')
            setError('')
            setNotice('')
            setEntry(next)
        }} />
    )
    const ok = !!address.trim() && !!email.trim() && !!password && !busy
    // The keyboard can resize the viewport before the account options move or wrap.
    function revealSubmit() {
        if (passwordInput.current?.isFocused()) form.current?.scrollToEnd({ animated: false })
    }
    async function login() {
        if (!ok) return
        setNotice('')
        setError('')
        setBusy(true)
        try {
            const response = await call<Person & { problem?: string }>('login', {
                address,
                email,
                password,
            })
            if (response.problem) setError(response.problem)
            else enter(response)
        } catch (e) {
            setError(failure(e))
        } finally {
            setPassword('')
            setBusy(false)
        }
    }
    return (
        <View style={s.fill} onLayout={(event) => setHeight(event.nativeEvent.layout.height)}>
            <ScrollView
                ref={form}
                onLayout={revealSubmit}
                onContentSizeChange={revealSubmit}
                contentContainerStyle={{
                    flexGrow: 1,
                    justifyContent: 'center',
                    paddingHorizontal: 22,
                    paddingVertical: compact ? 12 : 22,
                }}
                keyboardShouldPersistTaps="handled"
                keyboardDismissMode="interactive"
            >
                <View
                    style={{ maxWidth: layout.entry, width: '100%', alignSelf: 'center', gap: compact ? 10 : 15 }}
                >
                    {!short && (
                        <View
                            style={[
                                s.center,
                                {
                                    flexDirection: 'row',
                                    paddingVertical: compact ? 0 : 8,
                                    gap: 10,
                                },
                            ]}
                        >
                            <BrandMark size={compact ? layout.identity : entryMarkSize} />
                            <T kind={compact ? 'name' : 'title'}>{changeServer ? 'Sign in' : 'DroverHand'}</T>
                        </View>
                    )}
                    {changeServer ? (
                        <ServerChoice server={address} changeServer={changeServer} disabled={busy} />
                    ) : (
                        <T kind="sub" one center>{address}</T>
                    )}
                    {checkSetup && (
                        <Button
                            title="Check server setup"
                            disabled={busy || !address.trim()}
                            press={checkSetup}
                        />
                    )}
                    {short && options}
                    {!!notice && <View accessibilityLiveRegion="polite"><T color={c.success}>{notice}</T></View>}
                    <View style={{ gap: 6 }}>
                        <T kind="name">Email</T>
                        <Input
                            label="Email address"
                            returnKeyType="next"
                            submitBehavior="submit"
                            onSubmitEditing={() => passwordInput.current?.focus()}
                            keyboardType="email-address"
                            textContentType="username"
                            autoCapitalize="none"
                            autoCorrect={false}
                            value={email}
                            onChangeText={setEmail}
                            editable={!busy}
                        />
                    </View>
                    <View style={{ gap: 6 }}>
                        <T kind="name">Password</T>
                        <Input
                            label="Password"
                            ref={passwordInput}
                            onFocus={revealSubmit}
                            textContentType="password"
                            secureTextEntry
                            returnKeyType="go"
                            value={password}
                            onChangeText={setPassword}
                            onSubmitEditing={login}
                            editable={!busy}
                        />
                    </View>
                    {!!error && <Problem text={error} />}
                    {busy && <Pending />}
                    <Button
                        primary
                        title={busy ? 'Signing in…' : 'Sign in'}
                        disabled={!ok}
                        press={login}
                    />
                    {!short && options}
                    <T kind="sub" center color={c.sub}>
                        Only sign in to a server you trust.
                    </T>
                </View>
            </ScrollView>
        </View>
    )
}

function NewName({ guard, busy, dirty, chat, cancel, children }: {
    guard: Guard
    busy: boolean
    dirty: boolean
    chat: boolean
    cancel: () => void
    children: React.ReactNode
}) {
    const [asking, ask] = useState(false)
    const { discard } = useEditorExit(guard, dirty, busy, cancel, () => ask(true))
    useBackAction(asking, () => ask(false))
    if (!asking) return children
    return <DiscardChanges stay={() => ask(false)} discard={discard}>
        {chat ? 'This chat has not been created.' : 'This project has not been created.'}
    </DiscardChanges>
}

type WorkspaceProps = {
    firstRun: boolean
    person: Person
    space: Space
    setSpace: (v: Space) => void
    logout: (message?: string) => Promise<void>
    passwordReset: boolean
    setPasswordReset: (value: boolean) => void
    address: string
}
function ThemedWorkspace({ catalog, scheme, reducedMotion, ...props }: WorkspaceProps & {
    catalog: Choice[]
    reducedMotion: boolean
    scheme: ReturnType<typeof useColorScheme>
}) {
    const { person, space } = props
    const scoped = useCallback<Request>(
        (action, args, onEvent) => call(action, { ...args, space: space.id, account: person.account }, onEvent),
        [person.account, space.id],
    )
    const styles = useAppearance(scoped, catalog)
    const { refresh } = styles
    const content = useNotificationContent(props.address, person.userId)
    const [pins] = useState(rosterPins)
    const [startedRun, setStartedRun] = useState(false)
    const request = useCallback<Request>(<T,>(...args: Parameters<Request>) => {
        const [action] = args
        if (action === 'bots') return pins.read(scoped<Bot[]>(...args)) as Promise<T>
        const response = scoped<T>(...args)
        if (action === 'send' && Platform.OS !== 'windows') {
            void response.then(result => {
                if (result && typeof result === 'object' && 'run' in result && result.run) setStartedRun(true)
            }, () => {})
        }
        if (action === 'importExtension' || action === 'removeExtension') {
            void response.then(() => refresh(action === 'removeExtension'), () => {})
        }
        return response
    }, [scoped, refresh, pins])
    const c = palette(styles.appearance, styles.catalog, scheme === 'light', {
        ...styles.reading, reducedMotion,
    })
    useEffect(() => { syncSystemBars(c.light) }, [c.light])
    return (
        <Theme.Provider value={c}>
            <NotificationContent.Provider value={content}>
                <SafeAreaView style={[s.fill, { backgroundColor: c.base }]}>
                    <StatusBar barStyle={c.light ? 'dark-content' : 'light-content'} />
                    <NotificationOnboarding request={scoped} startedRun={startedRun} />
                    <Workspace {...props} {...{ styles, request, pins }} />
                    <DialogShade />
                </SafeAreaView>
            </NotificationContent.Provider>
        </Theme.Provider>
    )
}

function Workspace({ firstRun, passwordReset, setPasswordReset, person, space, setSpace, logout, address, styles, request, pins }: WorkspaceProps & {
    pins: ReturnType<typeof rosterPins>
    request: Request
    styles: ReturnType<typeof useAppearance>
}) {
    const c = useTheme(),
        { width, height, fontScale } = useWindowDimensions(),
        wide = width >= layout.phone
    const catalyst = Platform.OS === 'ios' && !!Platform.isMacCatalyst
    const zoom = useWorkspaceZoom()
    const display = useChatDisplay(request)
    const [hidden, collapse] = useState(false)
    const thisComputer = desktopSharing()
    const alerts = appAlerts()
    const { level } = React.useContext(NotificationContent)
    const unalerted = React.useRef<Signal[]>([])
    // Signing out removes this screen, so nothing may stay shared behind it.
    useEffect(() => () => void thisComputer?.stop(), [thisComputer])
    // On Windows, closing the window can leave the app running, and nothing says what is shared then.
    // Elsewhere a minimized window is in the background too, and there sharing goes on.
    useEffect(() => {
        if (Platform.OS !== 'windows') return
        const observer = AppState.addEventListener('change', (next) => {
            if (next === 'background') void thisComputer?.stop()
        })
        return () => observer.remove()
    }, [thisComputer])
    const desktop = Platform.OS === 'web' || Platform.OS === 'windows' || linux || catalyst
        ? desktopLayout(width, catalyst, zoom, display.value.sidebar, c.quiet) : undefined
    const compact = desktop?.wide && hidden
    // Below nine rows, share the first row with Jump to leave room for
    // a whole destination and the native scroll bar between More and Settings.
    const lowRail = !compact && height < 9 * layout.target
    const pane = React.useRef<React.ComponentRef<typeof View>>(null)
    const selectedPlace = React.useRef<React.ComponentRef<typeof View>>(null)
    const landOnPlace = React.useRef(false)
    const workspace = desktop ? { ...desktopTheme(c, desktop), desktop } : c
    const canManage = space.role === 'owner' || space.role === 'admin'
    const [preview, setPreview] = useState<{ id: string; text: string }>()
    const [starter, setStarter] = useState<{ thread: string; computer: boolean }>()
    const [guide, setGuide] = useState(firstRun && canManage)
    const places = useMemo(() => new Map<string, ReadingPosition>(), [request])
    const pictures = useMemo(() => {
        const cache = new Map<string, Promise<string | null>>()
        return (file: string) => {
            if (!cache.has(file)) {
                if (cache.size >= 24) cache.delete(cache.keys().next().value!)
                cache.set(
                    file,
                    request<string | null>('picture', { file }).catch(() => {
                        cache.delete(file)
                        return null
                    }),
                )
            }
            return cache.get(file)!
        }
    }, [request])
    const [warn, setWarn] = useState(person.sessionOnly)
    const [tab, setTab] = useState<Tab>('Chats'),
        [bots, replaceBots] = useState<Bot[]>([]),
        [savingPin, setSavingPin] = useState(false),
        [thread, setThread] = useState<Thread>()
    const setBots = useCallback((rows: Bot[]) => replaceBots(pins.apply(rows)), [pins])
    const [initialSend, setInitialSend] = useState<UnconfirmedSend | AttachedDraft>()
    const [recent, setRecent] = useState<Thread[]>([]),
        [focus, setFocus] = useState<string>(),
        [wanted, want] = useState<FindRequest>(),
        [error, setError] = useState(''),
        [loading, setLoading] = useState(!guide)
    const nav = workspaceNavigation(tab, wide, display.value.moreOpen)
    // Keep the composer shortcut and a list row visible. In a low window leave one
    // row for More's choices after the brand, Jump, More, Settings and their insets.
    const inboxHeight = lowRail
        ? Math.max(layout.phoneHeader, Math.min(2 * layout.target + layout.small, height - 4 * layout.target - layout.space))
        : 2 * layout.target + layout.gap
    const placesList = React.useRef<React.ComponentRef<typeof ScrollView>>(null)
    const placeRows = React.useRef(new Map<Tab, { y: number; height: number }>())
    const viewport = React.useRef({ y: 0, height: 0 })
    function revealPlace() {
        if (revealFocus(placesList.current)) return
        const row = nav.current && placeRows.current.get(nav.current)
        const { y, height } = viewport.current
        if (!row || !height) return
        if (row.y < y || row.y + row.height > y + height)
            placesList.current?.scrollTo({ y: row.y, animated: false })
    }
    React.useLayoutEffect(() => {
        if (!nav.expanded || compact || !wide) viewport.current.y = 0
        else revealPlace()
    }, [nav.current, nav.expanded, compact, wide])
    const [projects, setProjects] = useState<Project[]>([])
    const [desk, setDesk] = useState(false)
    const [project, setProject] = useState<Project>()
    const [projectDest, setProjectDest] = useState<{ card?: number; repos?: boolean; eventId?: string; threadId?: string }>()
    // A new object for each request to show a file, so that the same file can be asked for again.
    const [projectFile, setProjectFile] = useState<{ id: string }>()
    const search = useConversationSearch(request)
    const [removedProject, setRemovedProject] = useState('')
    const [book, setBook] = useState<KnowledgePlace>({})
    const [kept, setKept] = useState<string>()
    const [short, setShort] = useState(false)
    const [name, setName] = useState(''),
        [creating, setCreating] = useState(false)
    const showDock = !wide && !thread && !creating && !(short && project && tab === 'Projects')
    const navigationMode = wide ? compact ? 'compact' : 'rail' : showDock ? 'dock' : 'hidden'
    const previous = React.useRef({ navigationMode, tab })
    React.useLayoutEffect(() => {
        // A new destination or layout can unmount the focused button, including
        // when a chat finishes loading and hides the phone dock.
        const resized = previous.current.navigationMode !== navigationMode
        const moved = previous.current.tab !== tab
        previous.current = { navigationMode, tab }
        if (landOnPlace.current || ((resized || moved) && !holdFocus()())) {
            // A link can open a detail on key down. Its key up must not press a tab.
            focusControl(!landOnPlace.current && moved ? pane.current : selectedPlace.current ?? pane.current)
        }
        landOnPlace.current = false
    })
    const [crewPanel, setCrewPanel] = useState<CrewPanel>()
    const [panel, setPanel] = useState<Setting>()
    const [section, setSection] = useState<ConnectionTab>('Models')
    const [skill, setSkill] = useState<string>()
    const [skillChat, setSkillChat] = useState<string>()
    const [records, setRecords] = useState<RecordsTab>('Chats')
    const [shortcutChat, setShortcutChat] = useState<string>()
    const [destination, setDestination] = useState<{ path: string; replace: boolean }>()
    const [unavailable, setUnavailable] = useState('')
    const dismiss = React.useRef<(() => void) | null>(null)
    const closing = React.useRef<(() => void) | null>(null)

    function visit(path: string, replace = false) {
        if (addresses) setDestination({ path, replace })
    }
    React.useLayoutEffect(() => {
        if (destination) addresses?.write(destination.path, destination.replace)
    }, [destination])

    function settings(next?: Setting) {
        if (!next && closing.current) return closing.current()
        setPanel(next)
        visit(settingsPath(next))
    }
    function connection(next: ConnectionTab) {
        setSection(next)
        visit(connections[next])
    }
    function read(next: KnowledgePlace, replace = false) {
        setBook(next)
        visit(knowledgePath(next), replace)
    }
    function configure(next?: CrewPanel, replace = false) {
        if (!next && closing.current) return closing.current()
        setShortcutChat(undefined)
        setCrewPanel(next)
        if (!next || next.view === 'move') visit('/crew', replace)
        else if (next.view === 'create') visit('/crew/new', replace)
        else visit(crewPath(next.bot.id, next.view), replace)
    }
    const [revision, setRevision] = useState(0)
    const [picker, setPicker] = useState<Bot>()
    const serial = React.useRef(0)
    const [change, setChange] = useState(() => changes([]))
    const readNumber = React.useRef(0)
    const latestInbox = React.useRef<{ number: number; list: Thread[] } | undefined>(undefined)
    const [operation, describe] = useState('')
    function work<T>(task: () => Promise<T>, accept: (result: T) => void, linked = false, label = '') {
        describe(label)
        const mine = ++serial.current
        setError('')
        setLoading(true)
        task()
            .then((value) => {
                if (serial.current === mine) accept(value)
            })
            .catch((e) => {
                if (serial.current !== mine) return
                if (linked) setUnavailable('Couldn’t open this link in the current space.')
                else setError(failure(e))
            })
            .finally(() => {
                if (serial.current === mine) setLoading(false)
            })
    }
    function load(next: Tab, incoming?: Screen, path?: string) {
        const replace = !!path
        setShortcutChat(undefined)
        setUnavailable('')
        setCrewPanel(undefined)
        setPanel(undefined)
        setSection('Models')
        setSkill(undefined)
        setSkillChat(next === 'Skills' && tab === 'Chats' ? thread?.id : undefined)
        setRemovedProject('')
        setTab(next)
        setError('')
        setThread(undefined)
        setPicker(undefined)
        setProject(undefined)
        setProjectFile(undefined)
        setProjectDest(undefined)
        setCreating(false)
        setName('')
        setFocus(undefined)
        ++serial.current
        setLoading(false)
        visit(next === 'Skills' ? '/skills' : path ?? '/' + next.toLowerCase(), replace)
        setBook(incoming?.tab === 'Knowledge' ? { base: incoming.base, page: incoming.page } : {})
        setKept(incoming?.tab === 'Pages' ? incoming.page : undefined)
        if (incoming?.tab === 'Settings') {
            if ((incoming.panel === 'rules' || incoming.panel === 'storage') && !canManage) setUnavailable('These settings aren’t available in this space.')
            else setPanel(incoming.panel)
            visit(settingsPath(incoming.panel), true)
        }
        if (incoming?.tab === 'Connections') {
            const target = incoming.section ?? 'Models'
            setSection(target)
            visit(connections[target], true)
        }
        if (next === 'Crew') {
            const target = incoming?.tab === 'Crew' ? incoming : undefined
            work<Bot[]>(() => request('bots'), crew => {
                setBots(crew)
                if (!target?.view) return
                const view = target.view
                const bot = crew.find(b => b.id === target.bot)
                if (!canManage && view !== 'console' && view !== 'initiative' && view !== 'skills')
                    setUnavailable('These bot settings aren’t available in this space.')
                else if (view === 'create') configure({ view }, true)
                else if (bot) configure({ bot, view }, true)
                else setUnavailable('This bot isn’t available in this space.')
            }, !!target?.view)
        }
        if (next === 'Chats') {
            request('projectSettings').then(() => setDesk(true)).catch(() => setDesk(false))
            const target: Screen = incoming?.tab === 'Chats' ? incoming : { tab: 'Chats' }
            const started = readNumber.current
            work(() => linkedChat(target, request), result => {
                setBots(result.crew)
                // A signal can finish refreshing the inbox while the roster or
                // bookmark is still loading. Keep the newer titles in both views.
                const fresh = latestInbox.current
                const newer = fresh && fresh.number > started ? fresh.list : undefined
                const list = newer ? sidebarTitles(result.list, newer) : result.list
                setRecent(list)
                if (result.unavailable) return setUnavailable('This chat isn’t available in this space.')
                const { bot } = result
                const thread = newer ? inboxTitle(result.thread, newer) : result.thread
                const tapped = list.find(item => item.notificationTarget)
                if (target.create && !target.records) startChat(true)
                else if (target.records && bot) {
                    side(bot, target.records, true)
                    if (target.create && bot.status !== 'paused') setCreating(true)
                } else if (thread) show(thread, undefined, true)
                else if (tapped) show(tapped, undefined, true)
                else if (wide && list.length) {
                    const latest = list.reduce((prev, v) =>
                        Date.parse(v.lastActivityAt) > Date.parse(prev.lastActivityAt) ? v : prev,
                    )
                    show(latest, undefined, true)
                } else visit('/chats', true)
            }, !!(target.bot || target.thread))
        }
        if (next === 'Projects') work<Project[]>(() => request('projects'), rows => {
            setProjects(rows)
            request('projectSettings').then(() => setDesk(true)).catch(() => setDesk(false))
            if (incoming?.tab !== 'Projects' || !incoming.project) return
            const found = rows.find(p => p.id === incoming.project)
            if (found) {
                setProject(found)
                if (incoming.file) setProjectFile({ id: incoming.file })
            }
            else setUnavailable('This project isn’t available in this space.')
        }, incoming?.tab === 'Projects' && !!incoming.project)
    }

    function arrive(path: string) {
        const screen = readScreen(path)
        setGuide(false)
        if (!screen) {
            ++serial.current
            setLoading(false)
            setTab('Chats')
            setThread(undefined)
            setPicker(undefined)
            setCreating(false)
            setError('')
            setUnavailable('This address doesn’t open a screen.')
            visit('/not-found', true)
            return
        }
        load(screen.tab, screen, path)
    }
    const onArrival = React.useEffectEvent((path: string) => {
        // Back can unmount a discard prompt even within the same destination.
        landOnPlace.current = true
        arrive(path)
    })
    const guard = React.useEffectEvent((accept: () => void) => {
        if (!dismiss.current) return navigate(accept)
        closing.current = accept
        try {
            dismiss.current()
        } finally {
            closing.current = null
        }
    })
    useEffect(() => {
        let mounted = true
        if (!guide) {
            if (addresses) {
                const path = addresses.current()
                const initial = readScreen(path)?.tab
                // A bookmark can enter the workspace without ever visiting Chats.
                if (initial && initial !== 'Chats') {
                    if (initial !== 'Crew') request<Bot[]>('bots').then(rows => {
                        if (mounted && serial.current === revision) setBots(rows)
                    }).catch(() => {})
                    if (wide) request<Thread[]>('inbox').then(rows => {
                        if (mounted && serial.current === revision && readNumber.current === 0) setRecent(rows)
                    }).catch(() => {})
                }
                arrive(path)
            } else load('Chats')
        }
        const revision = serial.current
        const stop = addresses?.listen(guard, onArrival)
        return () => {
            mounted = false
            stop?.()
            ++serial.current
        }
    }, [])
    const publish = React.useEffectEvent((item: Notice, number: number, revision: number) => {
        if (number !== readNumber.current || revision !== serial.current || item.level !== level) return
        const target = recent.find(t => t.id === item.thread)
        const portrait = target && level !== 'private' ? characters.get(target.botId) : undefined
        if (alerts) sendAlert(alerts, item, portrait)
    })
    async function present(news: ReturnType<typeof alertsFor>, list: Thread[], number: number, revision: number) {
        const item = await prepareAlert(request, news, bots, list, level)
        if (item) publish(item, number, revision)
    }
    const openAlert = React.useEffectEvent((id: string) => {
        const chat = recent.find((item) => item.id === id)
        // Without a chat, several sent one. The list shows them first.
        if (chat || !id) guard(() => chat ? show(chat) : load('Chats'))
    })
    useEffect(() => alerts?.listen((id) => openAlert(id)), [alerts])
    const receive = React.useEffectEvent((batch: Signal[]) => {
        const delta = changes(batch, thread?.id)
        if (delta.history || delta.reactions.length) setChange(delta)
        if (!delta.inbox) return
        if (alerts) unalerted.current.push(...batch)
        const number = ++readNumber.current
        const revision = serial.current
        request<Thread[]>('inbox')
            .then((list) => {
                if (number !== readNumber.current) return
                latestInbox.current = { number, list }
                setThread(open => inboxTitle(open, list))
                if (revision !== serial.current) {
                    setRecent(rows => sidebarTitles(rows, list))
                    return
                }
                setRecent(list)
                const news = alerts ? alertsFor(unalerted.current, recent, list, thread?.id) : []
                unalerted.current = []
                const tapped = list.find(item => item.notificationTarget)
                if (tapped) return navigate(() => show(tapped))
                if (!news.length || !alerts?.on()) return
                void present(news, list, number, revision).catch(() => {})
            })
            .catch(() => {
                if (number === readNumber.current && revision === serial.current)
                    setError('Chat activity may be out of date. Refresh Chats to check.')
            })
    })
    const watching = !guide && (tab === 'Chats' || wide || watchInbox)
    useEffect(() => {
        if (!watching) return
        let subscription: number | undefined
        let timer: ReturnType<typeof setTimeout> | undefined
        let batch: Signal[] = []
        function stop() {
            ++readNumber.current
            if (timer !== undefined) clearTimeout(timer)
            timer = undefined
            batch = []
            if (subscription !== undefined) {
                request('unwatch', { subscription }).catch(() => {})
                subscription = undefined
            }
        }
        function start(resuming = false) {
            if (subscription !== undefined) return
            const id = nextSubscription()
            subscription = id
            request('signals', { subscription: id }, (signal) => {
                if (subscription !== id || !('kind' in signal)) return
                if (batch.length >= 64) batch = [{ kind: 'reconnected' }]
                else batch.push(signal)
                if (timer === undefined)
                    timer = setTimeout(() => {
                        const pending = batch
                        batch = []
                        timer = undefined
                        if (subscription === id) receive(pending)
                    }, 180)
            }).catch((e) => {
                if (subscription === id) setError(failure(e))
            })
            if (resuming) receive([{ kind: 'reconnected' }])
        }
        // An app that shows its own notifications has to hear of them with its window closed.
        if (alerts || AppState.currentState !== 'background') start()
        const observer = AppState.addEventListener('change', (next) => {
            if (next === 'background' && !alerts) stop()
            else if (next === 'active') start(true)
        })
        return () => {
            observer.remove()
            stop()
        }
    }, [request, watching, alerts])
    const bot = bots.find((b) => b.id === thread?.botId)
    /** With `words`, find opens on them at the focused message. They stay in memory, never in the address. */
    function show(t: Thread, focus?: string, replace = false, words?: string) {
        ++serial.current
        setLoading(false)
        setUnavailable('')
        setShortcutChat(undefined)
        setInitialSend(undefined)
        visit(t.id ? chatPath(t.id) : '/chats/new', replace)
        setCreating(false)
        setName('')
        setFocus(focus)
        want(focus && words ? { text: words, message: focus } : undefined)
        setThread(t)
        setTab('Chats')
        setPicker(undefined)
        setProject(undefined)
        setError('')
    }
    function startChat(replace = false) {
        show({ id: '', botId: '', isMain: false, isShared: false, isYours: true, lastActivityAt: '' }, undefined, replace)
    }
    function open(b: Bot) {
        if (b.status === 'paused') {
            const started = readNumber.current
            work<Thread[]>(
                () => request('inbox'),
                (rows) => {
                    const fresh = latestInbox.current
                    const list = fresh && fresh.number > started ? sidebarTitles(rows, fresh.list) : rows
                    setRecent(list)
                    const main = list.find((t) => t.botId === b.id && t.isMain)
                    if (main) show(main)
                    else side(b)
                },
            )
            return
        }
        work<Thread>(() => request('open', { bot: b.id }), show, false, 'Opening chat…')
    }
    function side(b: Bot, mode: RecordsTab = 'Chats', replace = false) {
        visit(recordsPath(b.id, mode), replace)
        setRecords(mode)
        setUnavailable('')
        setThread(undefined)
        setPicker(b)
        setName('')
        setCreating(false)
        setTab('Chats')
        ++serial.current
        setLoading(false)
        setError('')
        setRevision((v) => v + 1)
    }
    async function changePin(bot: Bot) {
        if (savingPin) return
        setSavingPin(true)
        setError('')
        try {
            const pinnedAt = await request<string | undefined>('setBotPin', { bot: bot.id, pinned: !bot.pinnedAt })
            pins.save(bot.id, pinnedAt)
            replaceBots(crew => crew.map(item => item.id === bot.id ? { ...item, pinnedAt } : item))
        } catch {
            setError(bot.pinnedAt ? 'Couldn’t unpin the bot. Try again.' : 'Couldn’t pin the bot. Try again.')
        } finally {
            setSavingPin(false)
        }
    }
    function botMenu(bot: Bot, chat: string, extra?: MenuItem[]) {
        function records(tab: RecordsTab) {
            side(bot, tab)
            setShortcutChat(chat)
        }
        function crew(view: 'edit' | 'console' | 'skills' | 'initiative') {
            load('Crew')
            configure({ bot, view })
            setShortcutChat(chat)
        }
        const items: MenuItem[] = [
            { title: 'Bot chats', mark: 'Chats', press: () => records('Chats') },
            { title: bot.pinnedAt ? 'Unpin bot' : 'Pin bot', mark: bot.pinnedAt ? 'Close' : 'Plus',
                disabled: savingPin, press: () => changePin(bot) },
            { title: 'Bot skills', mark: 'Controls', press: () => crew('skills') },
            { title: 'Computer', mark: 'Computers', press: () => crew('console') },
            { title: 'Initiative', mark: 'Controls', press: () => crew('initiative') },
        ]
        if (canManage) items.push({ title: 'Edit bot', mark: 'Pencil', press: () => crew('edit') })
        items.push(
            { title: 'Files', mark: 'File', press: () => records('Files') },
            { title: 'Memory', mark: 'Personal', press: () => records('Memory') },
        )
        if (extra?.length) items.push(...extra)
        return <Menu title={'Bot menu for ' + bot.name} mark="Menu" items={items} />
    }
    const returnToChat = shortcutChat ? () => load('Chats', { tab: 'Chats', thread: shortcutChat }) : undefined
    function explore(p: Project, file?: string | { card?: number; repos?: boolean; threadId?: string; eventId?: string }) {
        const dest = file && typeof file === 'object' ? file : undefined
        const opening = typeof file === 'string' ? file : undefined
        visit(projectPath(p.id, opening))
        setProject(p)
        setProjectFile(opening ? { id: opening } : undefined)
        setProjectDest(dest)
        setCreating(false)
        setName('')
    }
    function closeName() {
        if (loading) return
        setCreating(false)
        setName('')
        setError('')
    }
    function create() {
        if (!creating || !name.trim() || loading) return
        if (picker) work<Thread>(() => request('create', { bot: picker.id, name: name.trim() }), show)
        else
            work<Project>(
                () => request('createProject', { name: name.trim() }),
                (p) => {
                    setProjects([p, ...projects])
                    setCreating(false)
                    setName('')
                },
            )
    }
    const characters = useMemo(() => charactersFor(bots, c.quiet ? officeLooks.length : undefined), [bots, c.quiet])
    const beforeLeave = React.useRef<((leave: () => void) => void) | null>(null)
    function openSkills(item?: string) {
        navigate(() => {
            load('Skills')
            setSkill(item)
        })
    }
    function navigate(leave: () => void) {
        if (beforeLeave.current) beforeLeave.current(leave)
        else leave()
    }
    function openKnowledge(place: KnowledgePlace) {
        navigate(() => {
            load('Knowledge')
            read(place)
        })
    }
    function openProject({ projectId, name }: ProjectHit, file?: string) {
        navigate(() => {
            load('Projects')
            // The project reads the rest of itself.
            explore({ id: projectId, name, description: '', instructions: '' }, file)
        })
    }
    function openMessage({ thread, id }: { thread: string; id?: string }) {
        navigate(() => work<Thread>(() => request('thread', { thread }), found => show(found, id)))
    }
    const followPage = useCallback((target: string) => {
        const place = pagePlace(target)
        return place && { press: () => openPage.current(place) }
    }, [])
    const openPage = React.useRef(openKnowledge)
    React.useLayoutEffect(() => { openPage.current = openKnowledge })
    const [shortcuts] = useState(createFindShortcuts)
    const [seeking, seek] = useState(false)
    const findChats = React.useEffectEvent(() => {
        if (wide) {
            collapse(false)
            seek(true)
        } else navigate(() => {
            load('Chats')
            seek(true)
        })
    })
    useEffect(() => watchFindKeys(shortcuts), [shortcuts])
    useEffect(() => guide ? undefined : shortcuts.search(() => findChats()), [shortcuts, guide])
    const [jump, setJump] = useState(false)
    const [waiting, setWaiting] = useState(false)
    const history = React.useRef<string[]>([])
    const here = tab === 'Settings' && panel ? 'setting:' + panel
        : tab === 'Connections' ? 'connection:' + section
        : tab === 'Chats' && thread ? thread.isMain ? 'bot:' + thread.botId : 'chat:' + thread.id
        : tab
    useEffect(() => {
        if (!guide && !unavailable && !loading)
            history.current = [here, ...history.current.filter(key => key !== here)].slice(0, groupSize)
    }, [here, guide, unavailable, loading])
    useEffect(() => guide ? undefined : shortcuts.jump(() => setJump(true)), [shortcuts, guide])
    function go(place: Place, crew: Bot[]) {
        setJump(false)
        navigate(() => {
            landOnPlace.current = place.kind !== 'setup'
            switch (place.kind) {
                case 'setup':
                    setGuide(true)
                    break
                case 'bot':
                    setBots(crew)
                    open(place.bot)
                    break
                case 'chat':
                    setBots(crew)
                    show(place.thread)
                    break
                case 'screen':
                    load(place.tab)
                    break
                case 'connection':
                    load('Connections')
                    connection(place.section)
                    break
                case 'setting':
                    load('Settings')
                    settings(place.panel)
                    break
            }
        })
    }
    function searchMessages(query: string) {
        setJump(false)
        navigate(() => {
            if (wide) collapse(false)
            else load('Chats')
            search.search.close()
            search.search.searchFor(query)
            seek(true)
        })
    }
    const backToChat = tab === 'Skills' && skillChat
        ? () => navigate(() => load('Chats', { tab: 'Chats', thread: skillChat }))
        : undefined
    const canStepBack =
        creating ||
        (tab === 'Projects' && !!project) ||
        (tab === 'Chats' && !!thread && !wide) ||
        !!picker ||
        tab !== 'Chats'
    useBackAction(canStepBack, () => {
        if (creating) closeName()
        else if (tab === 'Projects' && project) navigate(() => load('Projects'))
        else if (tab === 'Chats' && thread && !wide) navigate(() => load('Chats'))
        else if (picker && returnToChat) returnToChat()
        else if (picker) load(tab)
        else if (backToChat) backToChat()
        else if (tab !== 'Chats') navigate(() => load('Chats'))
    })
    const shared = useShareReview(request, space.name, (target, recipients) => {
        if (beforeLeave.current || creating) return false
        ++serial.current
        setLoading(false)
        setGuide(false)
        setBots(recipients)
        show(target)
        return true
    })
    if (guide)
        return (
            <>
                {shared.dialog}
                {thisComputer && <SharingBar desktop={thisComputer} />}
                <FirstBot
                    request={request}
                    space={space.name}
                    later={() => {
                        setGuide(false)
                        load('Chats')
                    }}
                    started={(crew, thread, computer) => {
                        setStarter({ thread: thread.id, computer })
                        setGuide(false)
                        setBots(crew)
                        show(thread)
                        updated(thread)
                    }}
                />
            </>
        )
    const rows = () => (
        <Inbox
            spaceId={space.id}
            start={() => navigate(() => startChat())}
            preview={preview?.id === thread?.id && tab === 'Chats' ? preview?.text : undefined}
            role={space.role}
            {...{ bots, request, loading, wide, savingPin, changePin }}
            open={(bot) => navigate(() => open(bot))}
            show={(thread, focus, words) => navigate(() => show(thread, focus, false, words))}
            {...{ seeking, search, openProject }}
            sought={() => seek(false)}
            threads={recent}
            current={tab === 'Chats' ? thread : undefined}
        />
    )
    const inboxVersion = () => readNumber.current
    function updated(t: Thread, started?: number) {
        const latest = latestInbox.current
        setThread(open => open?.id === t.id ? mergeThreadTitle(t, started, latest, open) : open)
        setRecent(rows => {
            const index = rows.findIndex(row => row.id === t.id)
            if (index < 0) return [mergeThreadTitle(t, started, latest), ...rows]
            const next = rows.slice()
            next[index] = mergeThreadTitle(t, started, latest, rows[index])
            return next
        })
    }
    function visitTab(t: Tab) {
        // A guard may defer this action until its own buttons go away.
        let deferred = false
        navigate(() => {
            const expand = compact && t === 'Chats'
            landOnPlace.current = !!expand || deferred
            if (expand) collapse(false)
            load(t)
        })
        deferred = true
    }
    type NavItem = Tab | 'Jump' | 'More'
    function mark(t: NavItem) {
        return t === 'Files' || t === 'Pages' || t === 'Knowledge' ? 'File' : t === 'Skills' ? 'Pencil' : t === 'Jump' ? 'Search' : t
    }
    function navButton(t: NavItem) {
        const active = t === 'More' ? !!nav.current : nav.at === t
        const color = active ? c.ink : c.sub
        const style = wide
            ? { ...s.row, justifyContent: compact ? 'center' as const : 'flex-start' as const,
                gap: layout.inset, paddingHorizontal: compact ? 0 : layout.gap }
            : { flex: t === 'Settings' ? 1.4 : 1, paddingHorizontal: 0, minHeight: layout.phoneHeader }
        const label = <>
            <Icon name={mark(t)} color={color} size={desktop?.icon ?? layout.icon} />
            {!compact && <Text style={{ color, fontWeight: active ? '600' : '400',
                fontSize: wide ? desktop?.text.body.fontSize ?? layout.label : layout.inset }}>{t}</Text>}
        </>
        if (t === 'More') return (
            <NavigationContext.Provider key={t} value={{ panel, choose: settings, dismiss }}>
                <Menu trigger={active ? selectedPlace : undefined} title={t} active={active} style={style} button={label}
                    items={nav.places.map(place => ({ title: place, mark: mark(place),
                        active: place === nav.current, press: () => visitTab(place) }))} />
            </NavigationContext.Provider>
        )
        return <Button key={t} ref={active ? selectedPlace : undefined} title={t} active={t === 'Jump' ? undefined : active} style={style}
            press={() => t === 'Jump' ? setJump(true) : visitTab(t)}>{label}</Button>
    }
    const configuring = tab === 'Settings' || tab === 'Connections' || tab === 'Skills' ||
        (tab === 'Crew' && crewPanel && crewPanel.view !== 'console')
    const settingsSize = configuring ? settingsLayout(width, height, catalyst, zoom, fontScale) : undefined
    const title = picker?.name ?? tab
    const head = (
        <View style={[s.bar, { borderColor: c.line }]}>
            {!picker && tab === 'Chats' && <BrandMark />}
            {picker && <Button icon="‹" title={returnToChat ? 'Back to chat' : 'Go back'} press={returnToChat ?? (() => load(tab))} />}
            <View style={s.fill}>
                <T one kind={picker ? 'name' : 'title'}>
                    {title}
                </T>
                <T one kind="sub">
                    {space.name}
                </T>
            </View>
            {!picker && tab === 'Projects' && canManage && !desk && (
                <Button title="New" disabled={loading} press={() => setCreating(true)} />
            )}
            {tab !== 'Settings' && (
                <Button icon="↻" title="Refresh" press={() => (picker ? side(picker, records) : load(tab))} />
            )}
        </View>
    )
    const form = (
        <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={s.page}>
            <View style={s.row}>
                <View style={s.fill}>
                    <T kind="name">{picker ? 'New side chat' : 'New project'}</T>
                    <T kind="sub" one>
                        {picker?.name ?? space.name}
                    </T>
                </View>
                <Button disabled={loading} title="Cancel" press={closeName} />
            </View>
            <View style={[s.row, { flexWrap: 'wrap' }]}>
                <Input
                    autoFocus
                    returnKeyType="go"
                    style={{ flexGrow: 1, flexBasis: 156 }}
                    label={picker ? 'Chat title' : 'Project name'}
                    value={name}
                    editable={!loading}
                    onChangeText={setName}
                    onSubmitEditing={create}
                    onKeyPress={(event) => {
                        const key = event.nativeEvent as { key: string; isComposing?: boolean }
                        if (key.key === 'Escape' && !key.isComposing) closeName()
                    }}
                />
                <Button title="Create" primary disabled={loading || !name.trim()} press={create} />
            </View>
        </ScrollView>
    )
    const detail = picker ? (
        <SideChats
            openSource={({ threadId, messageId }) => openMessage({ thread: threadId, id: messageId })}
            tab={records}
            setTab={mode => {
                setRecords(mode)
                visit(recordsPath(picker.id, mode))
            }}
            hasMain={recent.some((t) => t.botId === picker.id && t.isMain)}
            configure={
                canManage
                    ? () => {
                          load('Crew')
                          configure({ view: 'edit', bot: picker, behavior: true })
                      }
                    : undefined
            }
            create={() => setCreating(true)}
            key={revision}
            bot={picker}
            person={person.displayName}
            scope={person.account + space.id}
            request={request}
            show={show}
            open={() => open(picker)}
            deleted={(id) => {
                places.delete(id)
                setRecent((rows) => rows.filter((t) => t.id !== id))
            }}
        />
    ) : tab === 'Projects' ? (
        desk ? (
            <ProjectsDesk request={request} projects={projects} manage={canManage} removed={removedProject}
                explore={explore} openThread={show} create={() => setCreating(true)} boards={setDesk} />
        ) : (
        <FlatList
            data={projects}
            contentContainerStyle={s.page}
            ListHeaderComponent={
                removedProject ? (
                    <View accessibilityLiveRegion="polite">
                        <T>Removed “{removedProject}”. Conversations were kept.</T>
                    </View>
                ) : undefined
            }
            keyExtractor={(p) => p.id}
            renderItem={({ item: p }) => (
                <Row title={p.name} detail={p.description} icon="▱" press={() => explore(p)} />
            )}
            ListEmptyComponent={
                !loading && !error ? <T>Create a project to group related chats.</T> : undefined
            }
        />
        )
    ) : tab === 'Crew' ? (
        <Crew
            openSource={({ threadId, messageId }) => openMessage({ thread: threadId, id: messageId })}
            beforeLeave={beforeLeave}
            manage={canManage}
            role={space.role}
            origin={address}
            panel={crewPanel}
            returnToChat={returnToChat}
            setPanel={configure}
            space={space.name}
            {...{ bots, request, open, loading }}
            reload={() => work<Bot[]>(() => request('bots'), setBots)}
            git={() => navigate(() => {
                load('Connections')
                connection('Git')
            })}
            connections={() => navigate(() => load('Connections'))}
            skills={openSkills}
            knowledge={bot => openKnowledge({ bot })}
        />
    ) : tab === 'Settings' ? (
        <ScrollView keyboardShouldPersistTaps="always" contentContainerStyle={[s.page, s.workspace, s.columns, settingsSize?.columns]}>
            <View style={[s.column, settingsSize?.column, s.group]}>
                <T kind="title">You</T>
                <T kind="name" one>{person.displayName}</T>
                <ChangePassword request={request} account={person.account} logout={logout} />
                {person.sessionOnly && (
                    <T kind="sub">
                        Keychain is unavailable in this build. Sign in again after quitting. Unsent drafts
                        last until sign-out or quit.
                    </T>
                )}
                <PersonalPreferences request={request} space={space.name}
                    locate={({ threadId }) => openMessage({ thread: threadId })}
                    crew={bots.length ? () => load('Crew') : undefined} />
                <ChatDisplay {...display} sidebar={desktop?.wide} />
                <About />
                <AppearancePanel {...styles} />
                <Button title="Sign out" destructive style={s.listAction} disabled={loading}
                    press={() => work(logout, () => {}, false, 'Signing out…')} />
            </View>
            <View style={[s.column, settingsSize?.column]}>
                <View style={s.group}>
                    <T kind="title">This space</T>
                    <View style={s.row}>
                        <View style={s.fill}><T kind="name" one>{space.name}</T></View>
                        <T kind="sub">{space.role}</T>
                    </View>
                    {person.spaces.length > 1 && (
                        <View style={s.group}>
                            <T kind="name">Switch space</T>
                            {person.spaces.filter(v => v.id !== space.id).map(v => (
                                <Row key={v.id} title={v.name} detail={v.role} press={() => {
                                    addresses?.write('/chats', true)
                                    setSpace(v)
                                }} />
                            ))}
                        </View>
                    )}
                    <SpacePreferences request={request} manage={canManage} space={space.name} />
                    <WorkspaceSetting panel="Fallback models" request={request} manage={canManage} space={space.name} />
                    <FileStorageSetting request={request} manage={canManage} space={space.name} />
                    <Usage request={request} manage={canManage} bots={bots} show={show} />
                    <SpaceRoutines
                        request={request}
                        manage={canManage}
                        space={space.name}
                        bots={bots}
                        open={(bot, routine) => {
                            load('Crew')
                            if (bot) configure({ view: 'edit', bot, routine, behavior: !routine })
                        }}
                    />
                    {!wide && (
                        <Row title="Knowledge" detail="The pages your bots keep" face={<Icon name="File" color={c.sub} />}
                            press={() => load('Knowledge')} />
                    )}
                </View>
                <View style={[s.group, { marginTop: layout.section }]}>
                    <T kind="title">This server</T>
                    <T one kind="mono">{address}</T>
                    <WorkspaceSetting panel="Status" request={request} manage={canManage} space={space.name} />
                    <MemoryModelsSetting request={request} manage={canManage} space={space.name} />
                </View>
            </View>
            <PreferenceEditor request={request} manage={canManage} space={space.name}
                connections={() => load('Connections')} />
        </ScrollView>
    ) : canManage && !loading && !error && !bots.length && !recent.length ? (
        <View style={[s.fill, s.center, s.inset]}>
            {!wide && <Button title="New chat" mark="Plus" press={() => startChat()} />}
            <Button primary title="Set up your first bot" press={() => setGuide(true)} />
        </View>
    ) : !wide ? (
        <View style={[s.fill, { padding: layout.inset }]}>{rows()}</View>
    ) : (
        <View style={[s.fill, s.center, s.inset]}>
            <T kind="title">Choose a chat</T>
        </View>
    )
    return (
        <Characters.Provider value={characters}>
            <Pictures.Provider value={pictures}>
                {shared.dialog}
                {waiting && <Runs spaceId={space.id} role={space.role} request={request} bots={bots}
                    startWaiting close={() => setWaiting(false)} show={thread => navigate(() => show(thread))} />}
                {jump && <Jump request={request} manage={canManage} recent={history.current}
                    close={() => setJump(false)} choose={go} messages={searchMessages} />}
                <View
                    onLayout={(e) => setShort(e.nativeEvent.layout.height < 460)}
                    style={[s.fill, wide && { flexDirection: 'row' }]}
                >
                    {wide && (
                        <Theme.Provider value={workspace}>
                            <View style={[s.rail, { backgroundColor: c.panel, borderColor: c.line },
                                lowRail && { paddingVertical: layout.tiny, gap: 0 },
                                desktop?.wide && { width: compact ? desktop.collapsed : desktop.rail }]}>
                                <View style={lowRail ? s.row : { gap: layout.small }}>
                                    <View style={[s.row, s.center, lowRail && s.fill, { paddingLeft: compact ? 0 : layout.gap,
                                        minHeight: layout.header - layout.space }]}>
                                        {!compact && <Button title="Chats" ref={tab === 'Chats' ? selectedPlace : undefined}
                                            press={() => visitTab('Chats')}
                                            style={[s.row, s.fill, { paddingHorizontal: 0 }]}>
                                            <BrandMark />
                                            <View style={s.fill}><T one kind="chatName">DroverHand</T></View>
                                        </Button>}
                                        {desktop?.wide && (
                                            <Button title={compact ? 'Show sidebar' : 'Collapse sidebar'}
                                                icon={compact ? '›' : '‹'} expanded={!compact} press={() => collapse(!compact)} />
                                        )}
                                    </View>
                                    <Button title="Jump" press={() => setJump(true)}
                                        style={[s.row, { paddingHorizontal: compact ? 0 : layout.gap, justifyContent: compact ? 'center' : 'flex-start' }]}>
                                        {lowRail ? <T>Jump</T> : compact ? <Icon name="Search" color={c.sub} /> : <>
                                            <View style={s.fill}><T>Jump</T></View>
                                            {Platform.OS === 'web' && <T kind="sub">Ctrl+K or ⌘K</T>}
                                        </>}
                                    </Button>
                                </View>
                                {compact && navButton('Chats')}
                                <View style={[s.fill, { minHeight: inboxHeight },
                                    compact && { display: 'none' }]}>{rows()}</View>
                                {compact ? navButton('More') : <>
                                    <Button title="More" expanded={nav.expanded} disabled={!!nav.current}
                                        press={() => display.select('moreOpen', !nav.expanded)}
                                        style={[s.row, { paddingHorizontal: layout.gap, borderTopWidth: layout.line,
                                            borderColor: c.line, gap: layout.inset }]}>
                                        <Icon name="More" color={c.sub} />
                                        <View style={s.fill}><T>More</T></View>
                                        <View style={{ transform: [{ rotate: nav.expanded ? '90deg' : '0deg' }] }}>
                                            <Icon name="Next" color={c.sub} size={layout.smallIcon} />
                                        </View>
                                    </Button>
                                    {nav.expanded && (
                                        <ScrollView ref={placesList}
                                            onLayout={event => {
                                                viewport.current.height = event.nativeEvent.layout.height
                                                revealPlace()
                                            }}
                                            onScroll={event => { viewport.current.y = event.nativeEvent.contentOffset.y }}
                                            scrollEventThrottle={32}
                                            style={{ flexGrow: 0, maxHeight: '42%', ...ringRoom?.list }}
                                            contentContainerStyle={ringRoom?.content} keyboardShouldPersistTaps="handled">
                                            {nav.places.map(place => (
                                                <View key={place} onLayout={event => {
                                                    placeRows.current.set(place, event.nativeEvent.layout)
                                                    if (place === nav.current) revealPlace()
                                                }}>{navButton(place)}</View>
                                            ))}
                                        </ScrollView>
                                    )}
                                </>}
                                <View style={[s.row, { borderTopWidth: layout.line, borderColor: c.line,
                                    paddingTop: layout.small }]}>
                                    {navButton('Settings')}
                                    {!compact && <View style={s.fill}><T kind="sub" one>{space.name}</T></View>}
                                </View>
                            </View>
                        </Theme.Provider>
                    )}
                    <View ref={pane} style={s.fill} tabIndex={-1} accessibilityLabel={tab}>
                        {thisComputer && <SharingBar desktop={thisComputer} />}
                        {loading && (
                            <View accessibilityLabel="Loading" style={s.center}>
                                <Pending>{operation || (creating ? 'Creating…' : 'Loading ' + tab.toLowerCase() + '…')}</Pending>
                            </View>
                        )}
                        {!!error && <Problem text={error} />}
                        {passwordReset && (
                            <View style={s.row} accessibilityLiveRegion="polite">
                                <View style={s.fill}><T center color={c.success}>Password changed.</T></View>
                                <Button title="Dismiss password confirmation" icon="×" press={() => setPasswordReset(false)} />
                            </View>
                        )}
                        {warn && !creating && (
                            <View
                                style={[
                                    s.row,
                                    {
                                        paddingHorizontal: 12,
                                        paddingVertical: 6,
                                        backgroundColor: c.panel,
                                    },
                                ]}
                            >
                                <View style={s.fill}>
                                    <T kind="sub">
                                        This build keeps sign-in and drafts only until you sign out or
                                        quit.
                                    </T>
                                </View>
                                <Button title="Dismiss" icon="×" press={() => setWarn(false)} />
                            </View>
                        )}
                        <ScreenNavigation navigation={{ panel, choose: settings, dismiss }} settings={settingsSize}>
                            {unavailable ? (
                                <View style={[s.fill, s.center, s.inset]}>
                                    <Problem text={unavailable} retry={destination && destination.path !== '/not-found'
                                        ? () => arrive(destination.path) : undefined} />
                                    <Button title={'Open ' + tab.toLowerCase()} press={() => load(tab)} />
                                </View>
                            ) : creating ? (
                                <NewName guard={beforeLeave} busy={loading} dirty={!!name} chat={!!picker} cancel={closeName}>
                                    {form}
                                </NewName>
                            ) : tab === 'Computers' ? (
                                <Computers request={request} space={space.name} origin={address} />
                            ) : tab === 'Connections' ? (
                                <Connections key={section} {...{ beforeLeave, section, request }} choose={connection}
                                    openSkill={openSkills} space={space.name} manage={canManage} />
                            ) : tab === 'Skills' ? (
                                <Skills {...{ beforeLeave, skill, request, backToChat }} space={space.name} manage={canManage} />
                            ) : tab === 'Files' ? (
                                <LibraryScreen request={request} bots={bots} show={(thread, focus) => navigate(() => show(thread, focus))} />
                            ) : tab === 'Pages' ? (
                                <PagesScreen
                                    request={request}
                                    origin={address}
                                    page={kept}
                                    open={id => navigate(() => {
                                        setKept(id)
                                        visit(pagesPath(id))
                                    })}
                                    openChat={thread => navigate(() => show(thread))}
                                />
                            ) : tab === 'Knowledge' ? (
                                <KnowledgeScreen
                                    request={request}
                                    manage={canManage}
                                    origin={address}
                                    place={book}
                                    go={read}
                                    beforeLeave={beforeLeave}
                                    openMessage={openMessage}
                                    createBot={canManage ? () => navigate(() => {
                                        load('Crew')
                                        configure({ view: 'create' })
                                    }) : undefined}
                                />
                            ) : project && tab === 'Projects' ? (
                                <ProjectView
                                    key={project.id + space.role}
                                    removed={(name) => {
                                        setProjects((rows) => rows.filter((p) => p.id !== project.id))
                                        setRecent((rows) => detachProject(rows, project.id))
                                        load('Projects')
                                        setRemovedProject(name)
                                    }}
                                    short={short}
                                    beforeLeave={beforeLeave}
                                    crewPage={() => load('Crew')}
                                    openKnowledge={base => openKnowledge({ base })}
                                    project={project}
                                    opening={projectFile}
                                    openingCard={projectDest?.card}
                                    openingRepos={projectDest?.repos}
                                    openingEvent={projectDest?.eventId}
                                    openingThread={projectDest?.threadId}
                                    manage={canManage}
                                    userId={person.userId}
                                    request={request}
                                    back={() => load('Projects')}
                                    show={(thread, crew) => {
                                        setBots(crew)
                                        show(thread)
                                        updated(thread)
                                    }}
                                />
                            ) : thread && tab === 'Chats' ? (
                                <Theme.Provider value={workspace}><PageLinks.Provider value={followPage}>
                                    <Chat
                                        previewText={setPreview}
                                        connect={canManage ? () => load('Connections') : undefined}
                                        initialSend={initialSend}
                                        started={(made, initial) => {
                                            const named = mergeThreadTitle(
                                                made,
                                                undefined,
                                                latestInbox.current,
                                                recent.find(row => row.id === made.id),
                                            )
                                            show(named, undefined, true)
                                            setInitialSend(initial)
                                            updated(named)
                                        }}
                                        starter={starter?.thread === thread.id ? starter : undefined}
                                        delivery={shared.delivery}
                                        reloadBots={() => work<Bot[]>(() => request('bots'), setBots)}
                                        prefs={display.value}
                                        widthMenu={<ChatWidthMenu {...display} />}
                                        change={change}
                                        forked={(made) => {
                                            show(made)
                                            updated(made)
                                        }}
                                        places={places}
                                        scope={person.account + space.id}
                                        key={thread.id + (focus || '')}
                                        {...{ thread, bot, bots, setBots, request, focus, updated, inboxVersion, shortcuts, wanted }}
                                        took={() => want(undefined)}
                                        manage={canManage}
                                        boardsAllowed={desk}
                                        memory={bot && (canManage ? { title: 'Memory settings for ' + bot.name, open: () => {
                                            load('Crew')
                                            configure({ view: 'edit', bot, behavior: true })
                                        } } : { title: 'What ' + bot.name + ' remembers', open: () => side(bot, 'Memory') })}
                                        chooseImageReader={bot && canManage ? () => {
                                            load('Crew')
                                            configure({ view: 'edit', bot, model: true })
                                        } : undefined}
                                        back={() => load('Chats')}
                                        botMenu={bot && ((extra?: MenuItem[]) => botMenu(bot, thread.id, extra))}
                                        openSkill={openSkills}
                                        openBot={open}
                                        openWaiting={() => setWaiting(true)}
                                        spaceId={space.id}
                                        openPage={openKnowledge}
                                        openKeptPage={id => navigate(() => {
                                            load('Pages', { tab: 'Pages', page: id }, pagesPath(id))
                                        })}
                                        openMessage={openMessage}
                                    />
                                </PageLinks.Provider></Theme.Provider>
                            ) : (
                                <>
                                    {tab !== 'Crew' && head}
                                    {detail}
                                </>
                            )}
                        </ScreenNavigation>
                    </View>
                    {showDock && (
                        <View style={[s.row, { gap: layout.tiny, padding: layout.small, backgroundColor: c.panel }]}>
                            {dock.map(navButton)}
                        </View>
                    )}
                </View>
            </Pictures.Provider>
        </Characters.Provider>
    )
}
