export type Pose =
    | 'Rest'
    | 'Thinking'
    | 'Writing'
    | 'Waiting'
    | 'Tool'
    | 'Failed'
    | 'Talking'
    | 'Listening'
export type Frame = {
    frame: number
    milliseconds: number
    x?: number
    y?: number
    turn?: number
    zoom?: number
}
export type Sheet = { frameWidth: number; frameHeight: number; states: Record<string, Frame[]> }

export function sequence(sheet: Sheet, pose: Pose, columns: number, rows: number) {
    const requested = pose === 'Listening' ? 'Rest' : pose
    const keys = [
        requested,
        ...(pose === 'Talking' ? ['Writing'] : []),
        'Rest',
        ...Object.keys(sheet.states),
    ]
    for (const key of keys) {
        const frames = sheet.states[key]
        if (
            frames?.length &&
            frames.every(
                (v) =>
                    Number.isInteger(v.frame) &&
                    v.frame >= 0 &&
                    v.frame < columns * rows &&
                    Number.isFinite(v.milliseconds),
            )
        ) {
            return {
                frames,
                loop: key === requested && key !== 'Rest' && key !== 'Failed' && frames.length > 1,
            }
        }
    }
    return null
}

export function sample(frames: Frame[], elapsed: number, loop: boolean) {
    const durations = frames.map((f) => Math.max(40, f.milliseconds))
    const total = durations.reduce((a, b) => a + b, 0)
    let offset = loop ? elapsed % total : Math.min(total, elapsed)
    let i = 0
    while (i < frames.length - 1 && offset >= durations[i]) {
        offset -= durations[i]
        i++
    }
    const a = frames[i],
        b = frames[i + 1] ?? (loop ? frames[0] : a)
    const mix = (1 - Math.cos((Math.PI * offset) / durations[i])) / 2
    const lerp = (first = 0, last = 0) => first + (last - first) * mix
    return {
        frame: mix < 0.5 ? a.frame : b.frame,
        x: lerp(a.x, b.x),
        y: lerp(a.y, b.y),
        turn: lerp(a.turn, b.turn),
        zoom: lerp(a.zoom || 1, b.zoom || 1),
    }
}

export function characterIndex(id?: string) {
    if (!id) return 0
    const hash = Number.parseInt(id.slice(0, 6), 16)
    return Number.isFinite(hash) ? hash % 3 : 0
}

// The first bytes of time-ordered IDs often match. Distribute the available drawings
// in a stable order so sorting, searching and moving a bot never shuffle its appearance.
export function charactersFor(crew: readonly { id: string }[], drawings = 3) {
    if (!Number.isInteger(drawings) || drawings < 1) throw new RangeError('A crew needs at least one drawing.')
    const result = new Map<string, number>()
    const counts = Array<number>(drawings).fill(0)
    for (const id of [...new Set(crew.map((bot) => bot.id))].sort()) {
        const preferred = characterIndex(id) % drawings
        const least = Math.min(...counts)
        let key = preferred
        while (counts[key] !== least) key = (key + 1) % counts.length
        result.set(id, key)
        counts[key]++
    }
    return result
}
