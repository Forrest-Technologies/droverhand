// Brings the current match into view without motion. Rows far away are not drawn yet and drawn rows
// change height, so it looks again until the match stays where it belongs.
export type MatchView = {
    /** The middle of the match, from the top of everything that scrolls. */
    y: number
    offset: number
    view: number
    body: number
}
export type LandingHost = {
    frame: (run: () => void) => void
    measure: (done: (at?: MatchView) => void) => void
    /** Scrolls near the message while its text is not drawn. Returns the height of all that is drawn so far. */
    approach: () => number
    scroll: (offset: number) => void
    /** True once the person scrolls: their hand wins. */
    interrupted: () => boolean
    /** The end, with where the list came to rest, or nothing when the match was never drawn. */
    landed: (offset?: number) => void
}

const looks = 120
const stillLooks = 4
const looksPerApproach = 3
const screensPerTry = 4

/** Where to scroll so a match stands in the middle third, or nothing when it does or can come no closer. */
export function landingOffset({ y, offset, view, body }: MatchView) {
    const seen = y - offset
    if (seen >= view / 3 && seen <= view * 2 / 3) return
    const to = Math.min(Math.max(0, y - view / 2), Math.max(0, body - view))
    return Math.abs(to - offset) > 1 ? to : undefined
}

/** For a row that goes back to the top of the list. */
export function rowOffset({ y, offset, view, body }: MatchView) {
    const to = Math.min(y, Math.max(0, body - view))
    return Math.abs(to - offset) > 1 ? to : undefined
}

/**
 * How many screens below the place the list gives for a row to look for it, or above when negative. The list isn't
 * told when rows above grow, so it can take that place for one it has drawn, and would then never draw the row.
 * So each try looks further below and above.
 */
export function aim(tries: number) {
    const away = Math.ceil(tries / 2) * screensPerTry
    return tries % 2 || !away ? away : -away
}

export function land(host: LandingHost, goal = landingOffset) {
    let active = true
    let still = 0
    let drawn = 0
    function look(count: number) {
        host.frame(() => {
            if (active && !host.interrupted()) host.measure(at => {
                if (active) settle(count, at)
            })
        })
    }
    function settle(count: number, at?: MatchView) {
        const to = at && goal(at)
        if (!at && count % looksPerApproach === 0) {
            const reach = host.approach()
            // The list draws every row on the way to a far one. It is getting closer while the list grows.
            if (reach > drawn) {
                drawn = reach
                count = 0
            }
        }
        if (to !== undefined) host.scroll(to)
        still = at && to === undefined ? still + 1 : 0
        if (still === stillLooks || count === looks) host.landed(to ?? at?.offset)
        else look(count + 1)
    }
    look(0)
    return () => { active = false }
}
