// Desktop control in the Windows and Mac apps: what the helper in client/desktop reports, and the
// commands the person gives it. Other apps bind no host, so they show none of it.

export type DesktopPhase =
    | 'closed' | 'loading' | 'unavailable' | 'unpaired' | 'pairing' | 'ready'
    | 'starting' | 'sharing' | 'stopping' | 'removing'

export type DesktopAsking = { id: string; bot: string; app: string; canRemember: boolean }

export type DesktopScreenState = {
    control: boolean
    paused: boolean
    inUse: boolean
    bot: string | null
    app: string | null
    escStops: boolean
    problem: string | null
    asking: DesktopAsking | null
}

export type DesktopPerson = { computer: string; name: string; account: string; space: string; origin: string }

/** What a Mac needs before it can offer its screen. */
export type DesktopSetup = {
    state: 'checking' | 'open' | 'tooOld' | 'unsigned' | 'noSession'
    accessibility: boolean
    recording: boolean
}

/** What stands in the way of the screen on Windows and Linux, and what this app can put right. */
export type DesktopBlock = { reason: string; fix: 'accessibility' | null }

export type DesktopPermission = 'accessibility' | 'recording'
export type SetupStep = 'pair' | DesktopPermission | 'share' | 'done'

export type DesktopState = {
    phase: DesktopPhase
    notice: string
    person: DesktopPerson | null
    folders: string[]
    screen: DesktopScreenState | null
    /** Null on a system that needs no such setup. */
    setup: DesktopSetup | null
    /** An older helper sends neither of these. */
    block?: DesktopBlock | null
    /** The server cannot be reached while this computer is shared. */
    offline?: boolean
}

export type DesktopAnswer = 'deny' | 'once' | 'session'
export type DesktopShare = { folders: string[]; screen: boolean; control: boolean }

export type DesktopHostPorts = {
    /** Starts the helper unless it runs. */
    open(): Promise<void>
    send(command: string): Promise<void>
    pickFolder(): Promise<string | null>
    /** Receives each state line, an empty line when the helper ends, and `busy` when another one runs. */
    listen(receive: (line: string) => void): void
    /** Shows a question even over a dialog of this app, which covers the sharing bar. */
    notify(title: string, body: string): void
}

const closed: DesktopState = { phase: 'closed', notice: '', person: null, folders: [], screen: null, setup: null }
const stopped = 'Desktop control stopped, so nothing is shared.'
const ended = 'Desktop control stopped. Try again.'
const busy = 'Another desktop control program is open. Close it, then try again.'
const unavailable = 'Desktop control is unavailable. Reinstall DroverHand.'

function readState(line: string): DesktopState | undefined {
    try {
        const value = JSON.parse(line) as DesktopState
        return typeof value?.phase === 'string' && Array.isArray(value.folders) ? value : undefined
    } catch {
        return undefined
    }
}

export class DesktopSharing {
    readonly pickFolder: () => Promise<string | null>
    private readonly ports: DesktopHostPorts
    private readonly listeners = new Set<() => void>()
    private value = closed

    constructor(ports: DesktopHostPorts) {
        this.ports = ports
        this.pickFolder = () => ports.pickFolder()
        ports.listen((line) => this.receive(line))
    }

    get = () => this.value

    subscribe = (listener: () => void) => {
        this.listeners.add(listener)
        return () => {
            this.listeners.delete(listener)
        }
    }

    async open() {
        if (this.value.phase === 'unavailable') return this.command({ do: 'load' })
        if (this.value.phase !== 'closed') return
        this.set({ ...closed, phase: 'loading' })
        try {
            await this.ports.open()
        } catch (error) {
            this.set({ ...closed, notice: error instanceof Error && error.message ? error.message : unavailable })
        }
    }

    pair(origin: string, code: string) {
        return this.command({ do: 'pair', origin, code })
    }

    unpair() {
        return this.command({ do: 'unpair' })
    }

    /** Reads again what the screen of this computer needs. */
    check() {
        return this.command({ do: 'check' })
    }

    /** Asks macOS for one permission and opens its page in System Settings, or turns on the accessibility service of Linux. */
    allow(permission: DesktopPermission) {
        return this.command({ do: 'allow', permission })
    }

    start(share: DesktopShare) {
        return this.command({ do: 'start', ...share, control: share.screen && share.control })
    }

    stop() {
        return this.command({ do: 'stop' })
    }

    pause(paused: boolean) {
        return this.command({ do: paused ? 'pause' : 'resume' })
    }

    answer(id: string, choice: DesktopAnswer) {
        return this.command({ do: 'answer', id, choice })
    }

    private async command(command: object) {
        if (this.value.phase === 'closed') return
        try {
            await this.ports.send(JSON.stringify(command))
        } catch {
            // The helper reports its own end with an empty line.
        }
    }

    private receive(line: string) {
        if (!line) {
            const { phase } = this.value
            if (phase === 'closed') return
            this.set({ ...closed, notice: phase === 'sharing' ? stopped : phase === 'loading' ? unavailable : ended })
            return
        }
        if (line === 'busy') return this.set({ ...closed, notice: busy })
        const next = readState(line)
        if (!next) return
        const asking = next.screen?.asking
        const isNew = !!asking && asking.id !== this.value.screen?.asking?.id
        this.set(next)
        if (isNew) this.ports.notify(`${asking.bot} is waiting for you`, `Allow it to use ${asking.app}?`)
    }

    private set(value: DesktopState) {
        this.value = value
        for (const listener of this.listeners) listener()
    }
}

let bound: DesktopSharing | undefined

export function bindDesktopSharing(ports: DesktopHostPorts) {
    bound = new DesktopSharing(ports)
}

export function desktopSharing(): DesktopSharing | undefined {
    return bound
}

const blocks: Partial<Record<DesktopSetup['state'], string>> = {
    tooOld: 'Sharing this screen needs macOS 14.4 or later. You can still share folders.',
    unsigned: 'This build of DroverHand is not signed, so macOS does not keep its permissions. Install a signed build to share the screen. You can still share folders.',
    noSession: 'This Mac is locked or another person is using it. Sign in to its desktop, then continue.',
}

/** Why this Mac cannot offer its screen, whatever the person allows. */
export function setupBlock({ setup }: DesktopState): string {
    return (setup && blocks[setup.state]) ?? ''
}

/** Whether the setup can go on. A session that is locked or away can come back. */
export function canSetUp({ setup }: DesktopState): boolean {
    return setup?.state === 'open' || setup?.state === 'noSession'
}

/** The first step of the setup that is still open. */
export function setupStep({ person, screen, phase, setup }: DesktopState): SetupStep {
    if (!person) return 'pair'
    if (screen && phase === 'sharing') return 'done'
    if (!setup?.accessibility) return 'accessibility'
    return setup.recording ? 'share' : 'recording'
}

/** The screen cannot be shared yet, and the setup says what is missing. */
export function needsSetup({ setup }: DesktopState): boolean {
    return !!setup && setup.state !== 'checking' && !(setup.accessibility && setup.recording)
}

/** The screen can be offered as soon as the person chooses it. */
export function canShareScreen(state: DesktopState): boolean {
    return !needsSetup(state) && !state.block
}

/** What the session is doing now, in one sentence. */
export function desktopActivity(state: DesktopState): string {
    const screen = state.screen
    if (state.phase === 'stopping') return 'Stopping. Bots are losing access to this computer.'
    if (state.offline) return 'The server cannot be reached. DroverHand keeps trying.'
    if (!screen) return 'Bots can use the folders you shared from this computer.'
    if (screen.problem) return screen.problem
    if (screen.paused) return 'Screen access is paused.'
    const activity = screen.inUse
        ? `${screen.bot ?? 'A bot'} is using ${screen.app ?? 'this screen'}.`
        : 'Bots can ask to use this screen.'
    return screen.escStops ? `${activity} Press Esc to pause.` : activity
}

/** Says where the pairing belongs, so a pairing with another server or space is never a surprise. */
export function desktopPlace(person: DesktopPerson, origin: string): string {
    const plain = (address: string) => address.trim().replace(/\/+$/, '').toLowerCase()
    const place = `${person.account} in ${person.space}`
    return plain(person.origin) === plain(origin) ? place : `${place} on ${person.origin}`
}
