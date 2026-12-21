// Browser events belong to the page. The one-use prompt can arrive before sign-in.
type Choice = { outcome: 'accepted' | 'dismissed' }
type Prompt = {
    preventDefault(): void
    prompt(): Promise<Choice | void>
    userChoice?: Promise<Choice>
}
type Listener = () => void
type Worker = {
    state: string
    postMessage(message: { type: 'SKIP_WAITING' }): void
    addEventListener(type: 'statechange', listener: Listener): void
    removeEventListener(type: 'statechange', listener: Listener): void
}
type Registration = {
    waiting: Worker | null
    installing: Worker | null
    active: Worker | null
    update(): Promise<unknown>
    addEventListener(type: 'updatefound', listener: Listener): void
    removeEventListener(type: 'updatefound', listener: Listener): void
}
export type BrowserPage = {
    isSecureContext: boolean
    navigator: {
        standalone?: boolean
        userAgent: string
        maxTouchPoints: number
        serviceWorker?: { getRegistration(path: string): Promise<Registration | undefined> }
    }
    matchMedia(query: string): { matches: boolean; addEventListener?(type: 'change', listener: Listener): void }
    addEventListener(type: 'beforeinstallprompt', listener: (event: Prompt) => void): void
    addEventListener(type: 'appinstalled', listener: Listener): void
}

type Install = 'manual' | 'available' | 'asking' | 'accepted' | 'dismissed' | 'failed' | 'installed'
type Update = 'hidden' | 'idle' | 'checking' | 'checked' | 'failed' | 'waiting' | 'applying' | 'applied' | 'retry'

export function installHelp(page: BrowserPage) {
    if (!page.isSecureContext) return 'Open DroverHand over HTTPS to install it.'
    const { userAgent, maxTouchPoints } = page.navigator
    if (/iPhone|iPad|iPod/.test(userAgent) || (/Macintosh/.test(userAgent) && maxTouchPoints > 1))
        return 'Open Share and choose Add to Home Screen. Turn on Open as Web App if shown, then tap Add.'
    if (/Android/.test(userAgent))
        return 'In your browser menu, look for Install app or Add to Home screen.'
    return 'Look for an install option in the address bar or browser menu. If it’s missing, you can keep using this tab.'
}

export function browserInstall(page: BrowserPage) {
    const display = page.matchMedia('(display-mode: standalone), (display-mode: window-controls-overlay)')
    const listeners = new Set<Listener>()
    let prompt: Prompt | undefined
    let state: { install: Install; update: Update } = {
        install: display.matches || page.navigator.standalone ? 'installed' : 'manual',
        update: 'hidden',
    }
    function publish(change: Partial<typeof state>) {
        state = { ...state, ...change }
        listeners.forEach(listener => listener())
    }
    function installed() {
        prompt = undefined
        publish({ install: 'installed' })
    }
    page.addEventListener('appinstalled', installed)
    display.addEventListener?.('change', () => { if (display.matches) installed() })
    page.addEventListener('beforeinstallprompt', event => {
        if (typeof event.prompt !== 'function') return
        event.preventDefault()
        if (state.install === 'installed') return
        prompt = event
        publish({ install: 'available' })
    })
    async function install() {
        const event = prompt
        if (!event || state.install !== 'available') return
        publish({ install: 'asking' })
        try {
            const choice = await event.prompt() ?? await event.userChoice
            if (prompt === event) publish({ install: choice?.outcome ?? 'failed' })
        } catch {
            if (prompt === event) publish({ install: 'failed' })
        } finally {
            if (prompt === event) prompt = undefined
        }
    }

    let registration: Registration | undefined
    let candidate: Worker | null = null
    let timeout: ReturnType<typeof setTimeout> | undefined
    function watch() {
        const next = registration?.waiting ?? (registration?.active ? registration.installing : null)
        if (candidate === next && state.update === 'applying') return
        if (candidate !== next) {
            clearTimeout(timeout)
            candidate?.removeEventListener('statechange', changed)
            candidate = next
            candidate?.addEventListener('statechange', changed)
        }
        if (registration?.waiting && candidate?.state === 'installed') publish({ update: 'waiting' })
        else if (candidate) publish({ update: 'checking' })
        else publish({ update: registration?.active ? 'idle' : 'hidden' })
    }
    function changed() {
        if (candidate?.state === 'activated' || candidate?.state === 'redundant') {
            clearTimeout(timeout)
            const applied = candidate.state === 'activated'
            if (!applied && registration?.waiting && candidate !== registration.waiting) return watch()
            candidate.removeEventListener('statechange', changed)
            candidate = null
            publish({ update: applied ? 'applied' : 'failed' })
        } else if (candidate?.state === 'installed') watch()
    }
    async function check(download = false) {
        if (['applying', 'checking', 'applied'].includes(state.update)) return
        publish({ update: 'checking' })
        try {
            const workers = page.navigator.serviceWorker
            if (!workers) return publish({ update: 'hidden' })
            registration?.removeEventListener('updatefound', watch)
            registration = await workers.getRegistration('/')
            registration?.addEventListener('updatefound', watch)
            if (download && registration?.active && !registration.waiting && !registration.installing) {
                await registration.update()
                // updatefound and statechange can run before the check settles.
                if (state.update !== 'checking') return
                if (!registration.installing && !registration.waiting) return publish({ update: 'checked' })
            }
            watch()
        } catch {
            if (state.update === 'checking') publish({ update: 'failed' })
        }
    }

    // Consent applies only to the version offered. Never navigate, even after
    // activation: a tab can still hold in-memory drafts, transfers or a call.
    function apply() {
        if (state.update !== 'waiting' && state.update !== 'retry') return
        if (!candidate || candidate !== registration?.waiting || candidate.state !== 'installed') return watch()
        publish({ update: 'applying' })
        try {
            timeout = setTimeout(() => {
                if (state.update === 'applying') publish({ update: 'retry' })
            }, 15000)
            candidate.postMessage({ type: 'SKIP_WAITING' })
        } catch {
            clearTimeout(timeout)
            publish({ update: 'retry' })
        }
    }
    return {
        subscribe(listener: Listener) {
            listeners.add(listener)
            return () => { listeners.delete(listener) }
        },
        snapshot: () => state,
        install, check, apply,
    }
}
