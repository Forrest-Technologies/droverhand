// Which find command a key press means, and where it goes. Only these fixed words pass through here,
// never what a person looks for.
export type FindCommand = 'jump' | 'find' | 'global' | 'next' | 'previous'
export type FindPress = {
    key: string
    ctrlKey?: boolean
    metaKey?: boolean
    altKey?: boolean
    shiftKey?: boolean
    isComposing?: boolean
}
export type FindTarget = {
    /** False while something else covers the conversation. */
    ready: () => boolean
    open: () => boolean
    find: () => void
    next: () => void
    previous: () => void
}

/** Stepping keys belong to the browser until a find bar is open. */
export function findCommand(press: FindPress, open: boolean): FindCommand | undefined {
    if (press.altKey || press.isComposing) return
    const key = press.key.toLowerCase()
    const held = press.ctrlKey || press.metaKey
    if (held && key === 'k' && !press.shiftKey) return 'jump'
    if (held && key === 'f') return press.shiftKey ? 'global' : 'find'
    if (open && (key === 'f3' && !held || held && key === 'g')) return press.shiftKey ? 'previous' : 'next'
}

export type FindShortcuts = ReturnType<typeof createFindShortcuts>

export function createFindShortcuts() {
    let conversation: FindTarget | undefined
    let jump: (() => void) | undefined
    let search: (() => void) | undefined
    const here = () => conversation?.ready() ? conversation : undefined
    return {
        get open() { return !!here()?.open() },
        /** The open conversation takes the find commands until the returned function is called. */
        conversation(target: FindTarget) {
            conversation = target
            return () => {
                if (conversation === target) conversation = undefined
            }
        },
        jump(open: () => void) {
            jump = open
            return () => {
                if (jump === open) jump = undefined
            }
        },
        search(open: () => void) {
            search = open
            return () => {
                if (search === open) search = undefined
            }
        },
        /** False when nothing here takes the command, so the browser keeps its key. */
        run(command: string) {
            const target = here()
            if (command === 'jump' && jump) jump()
            else if (command === 'find' && target) target.find()
            else if (command === 'global' || command === 'find' && !conversation) {
                if (!search) return false
                search()
            } else if ((command === 'next' || command === 'previous') && target?.open()) target[command]()
            else return false
            return true
        },
    }
}
