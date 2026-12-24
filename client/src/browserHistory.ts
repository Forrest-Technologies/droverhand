import { chatPath, readScreen } from './screenRoutes.ts'

type Browser = {
    location: { pathname: string; origin: string }
    history: {
        state: { step?: number } | null
        replaceState(state: { step: number }, title: string, path: string): void
        pushState(state: { step: number }, title: string, path: string): void
        go(delta: number): void
    }
    document: { title: string }
    addEventListener(type: 'popstate', handler: () => void): void
    removeEventListener(type: 'popstate', handler: () => void): void
}

export function browserHistory(browser: Browser) {
    const { history, location, document } = browser
    let step = history.state?.step ?? 0
    let approved: number | undefined
    function link(thread: string) {
        const path = chatPath(thread)
        return path === '/chats' ? undefined : location.origin + path
    }
    function current() {
        return readScreen(location.pathname) ? location.pathname : '/not-found'
    }
    function write(path: string, replace = false) {
        // A deferred editor discard may also close its panel in this render.
        // The approved traversal owns the next address.
        if (approved !== undefined) return
        const screen = readScreen(path)
        if (!screen) path = '/not-found'
        const title = path === '/sign-in' ? 'Sign in' : screen?.tab ?? 'Page unavailable'
        document.title = title + ' – DroverHand'
        if (replace) history.replaceState({ step }, '', path)
        else if (path !== location.pathname) history.pushState({ step: ++step }, '', path)
    }
    /** For a screen that shows one thing by its own name. The next address gives the title back. */
    function name(title: string) {
        document.title = title + ' – DroverHand'
    }
    write(current(), true)
    function listen(guard: (accept: () => void) => void, arrive: (path: string) => void) {
        let restoring = false
        function pop() {
            const next = history.state?.step ?? 0
            if (restoring && next === step) {
                restoring = false
                if (approved !== undefined) history.go(approved - step)
                return
            }
            function enter() {
                approved = undefined
                step = next
                const path = current()
                write(path, true)
                arrive(path)
            }
            if (approved === next) return enter()
            // A busy or dirty editor can decline or defer the move. Restore the original entry
            // without pushing over Forward, and replay the move only after explicit discard.
            let immediate = true
            let accepted = false
            guard(() => {
                accepted = true
                if (immediate) enter()
                else {
                    approved = next
                    if (!restoring) history.go(next - step)
                }
            })
            immediate = false
            if (!accepted && next !== step) {
                restoring = true
                history.go(step - next)
            }
        }
        browser.addEventListener('popstate', pop)
        return () => browser.removeEventListener('popstate', pop)
    }
    return { current, write, listen, link, name }
}

export let addresses: ReturnType<typeof browserHistory> | undefined

export function startHistory(browser: Browser) {
    addresses = browserHistory(browser)
}
